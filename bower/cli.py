"""JSON-first study CLI; EDSL owns stakeholder interview execution."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from importlib.metadata import metadata
from pathlib import Path

from . import __version__, brief, context
from . import workflow as w
from .design import guide_markdown
from .reporting import export_data, report_data, report_markdown
from .store import KINDS, BowerError, Store


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise BowerError("usage_error", message)


def parser() -> Parser:
    p = Parser(prog="bower", description="Hypothesis-driven stakeholder interviews and evidence tracking.")
    p.add_argument("--version", action="version", version=f"bower {__version__}")
    p.add_argument(
        "--project", type=Path, help="Project directory; defaults to searching the current directory and parents."
    )
    subs = p.add_subparsers(dest="command", required=True)
    init = subs.add_parser("init", help="Initialize a local engagement.")
    init.add_argument("path", type=Path)
    init.add_argument("--company", required=True)
    init.add_argument(
        "--question", default="", help="Optional starting question; refined in the commissioning conversation."
    )
    for name in ("status", "agent-start", "guide", "next", "coverage"):
        subs.add_parser(name)

    def group(name, help_text):
        return subs.add_parser(name, help=help_text).add_subparsers(dest="action", required=True)

    def record_command(group, action, help_text=None):
        sub = group.add_parser(action, help=help_text)
        sub.add_argument("id")
        return sub

    def read_commands(group):
        group.add_parser("list")
        record_command(group, "show")

    def information_options(s, *, update=False):
        content = s.add_mutually_exclusive_group(required=not update)
        content.add_argument("--text")
        content.add_argument("--file", type=Path, help="Read UTF-8 background text into the store.")
        s.add_argument("--source", required=not update)
        s.add_argument("--kind", choices=("fact", "assumption"), default=None if update else "fact")

    firm = group("company", "Record firm details and sourced company background.")
    firm.add_parser("show")
    s = firm.add_parser("set")
    for field in context.COMPANY_FIELDS:
        s.add_argument("--" + field.replace("_", "-"))
    s.add_argument("--attributes", help="JSON object; supplied keys merge with existing attributes.")
    s.add_argument("--source", required=True, help="Source of these profile details.")
    for action in ("add-info", "update-info"):
        s = firm.add_parser(action)
        s.add_argument("info_id")
        information_options(s, update=action == "update-info")

    preparation = group("context", "Review firm details and known people before designing the study.")
    s = preparation.add_parser("show")
    s.add_argument("--stakeholder", help="Limit the people section to one stakeholder.")
    s.add_argument("--format", choices=("json", "markdown"), default="markdown")
    s.add_argument("--output", type=Path)

    commissioning = group("brief", "Interview the commissioner and establish the study mandate first.")
    for action in ("start", "run"):
        s = commissioning.add_parser(action)
        s.add_argument("--name")
        s.add_argument("--role")
        s.add_argument("--stakeholder", help="Use an existing person as commissioner, instead of name and role.")
    commissioning.add_parser("next")
    commissioning.add_parser("finish")
    s = commissioning.add_parser("answer")
    s.add_argument("question_id", choices=[q["id"] for q in brief.QUESTIONS])
    answer = s.add_mutually_exclusive_group(required=True)
    answer.add_argument("--text")
    answer.add_argument("--file", type=Path)
    s.add_argument("--replace", action="store_true")
    s = commissioning.add_parser("show")
    s.add_argument("--format", choices=("json", "markdown"), default="markdown")
    s.add_argument("--output", type=Path)
    s = commissioning.add_parser("reopen")
    s.add_argument("--reason", required=True)

    stakeholders = group("stakeholder", "Record people, roles, and private preparation context.")
    read_commands(stakeholders)
    s = stakeholders.add_parser("import", help="Add a JSON roster atomically; existing people are never overwritten.")
    s.add_argument("--file", type=Path, required=True)
    s.add_argument("--source", required=True)
    for action in ("add", "update"):
        s = record_command(stakeholders, action)
        for field in ("name", "role", "department", "tenure", "email", "incentives", "sensitivities", "notes"):
            s.add_argument(
                f"--{field}",
                required=action == "add" and field in ("name", "role"),
                default="" if action == "add" else None,
            )
        s.add_argument("--attributes", help="JSON object of additional stakeholder data.")
        s.add_argument("--source", help="Source of the profile details.")

    for action in ("add-info", "update-info"):
        s = record_command(
            stakeholders, action, "Record known background or a sourced working assumption about this person."
        )
        s.add_argument("info_id")
        information_options(s, update=action == "update-info")

    persona = group("persona", "Build versioned synthetic EDSL agents from stakeholder information.")
    read_commands(persona)
    s = record_command(persona, "build")
    s.add_argument("--output", type=Path, required=True, help="New directory for agents.ep and manifest.json.")
    s.add_argument("--stakeholder", required=True)
    s.add_argument(
        "--company-info",
        action="append",
        default=[],
        help="Company information ID known to this persona; repeat to select entries.",
    )

    simulation = group("simulation", "Prepare ep run handoffs and register synthetic interview results.")
    read_commands(simulation)
    s = record_command(simulation, "prepare")
    s.add_argument("--output", type=Path, required=True, help="New directory for run agents.ep and manifest.json.")
    s.add_argument("--interview", required=True)
    s.add_argument("--persona", required=True)
    s.add_argument("--model", required=True)
    s.add_argument("--service")
    s.add_argument("--n", type=int, default=1, help="Number of simulated interviews using the persona.")
    s.add_argument("--local", action="store_true", help="Pass --local to ep; provider calls may still cost money.")
    record_command(simulation, "handoff")
    s = record_command(simulation, "register-results")
    s.add_argument("--results", type=Path, required=True)

    issues = group("issue", "Build an issue tree.")
    read_commands(issues)
    s = record_command(issues, "add")
    s.add_argument("--title", required=True)
    s.add_argument("--parent")

    hypotheses = group("hypothesis", "Define, revise, and assess testable hypotheses.")
    read_commands(hypotheses)
    for action in ("add", "revise"):
        s = record_command(hypotheses, action)
        for field in ("statement", "topic", "test-question", "disconfirming-evidence"):
            s.add_argument(f"--{field}", required=action == "add")
        if action == "add":
            s.add_argument("--issue", required=True)
        else:
            s.add_argument("--reason", required=True)
    s = record_command(hypotheses, "assess")
    s.add_argument("--status", choices=("open", "supported", "rejected", "inconclusive"), required=True)
    s.add_argument("--rationale", required=True)
    s.add_argument("--evidence", action="append", default=[], help="Evidence ID; repeat for multiple sources.")

    interviews = group("interview", "Plan, customize, conduct, and debrief interviews.")
    read_commands(interviews)
    s = record_command(interviews, "plan")
    s.add_argument("--stakeholder", required=True)
    s.add_argument("--hypothesis", action="append", required=True, help="Hypothesis ID; repeat up to three times.")
    s.add_argument("--purpose", required=True)
    s.add_argument("--minutes", type=int, default=30)
    s.add_argument("--lead", default="")
    s.add_argument("--note-taker", default="")
    s.add_argument("--scheduled-at", default="")
    s = record_command(interviews, "schedule")
    s.add_argument("--scheduled-at", required=True)
    s.add_argument("--lead")
    s.add_argument("--note-taker")
    s = record_command(interviews, "guide")
    s.add_argument("--format", choices=("json", "markdown"), default="markdown")
    s.add_argument("--output", type=Path)
    s = record_command(interviews, "question", "Customize a question before the interview starts.")
    s.add_argument("question_id")
    s.add_argument("--text", required=True)
    s.add_argument("--probe", action="append", help="Replaces optional probes when supplied; repeat as needed.")
    s = record_command(interviews, "build", "Register an EDSL survey for human delivery or simulation.")
    s.add_argument("--output", type=Path, required=True, help="New directory for survey.ep and delivery artifacts.")
    s.add_argument("--mode", choices=("human", "simulation"), default="human")
    record_command(interviews, "handoff", "Show the external ep humanize delivery and retrieval commands.")
    s = record_command(interviews, "register", "Record the human survey UUID returned by ep.")
    s.add_argument("--human-survey", required=True)
    s = record_command(interviews, "register-results", "Validate and retain returned native EDSL Results.")
    s.add_argument("--results", required=True, type=Path)
    s = record_command(interviews, "note")
    s.add_argument("--text", required=True)
    s = record_command(interviews, "finish")
    s.add_argument("--summary", required=True)
    s.add_argument("--surprises", default="")
    s.add_argument("--tensions", default="")

    evidence = group("evidence", "Link claims and business data to hypotheses.")
    read_commands(evidence)
    s = record_command(evidence, "add")
    s.add_argument("--hypothesis", required=True)
    s.add_argument("--stance", choices=("supports", "challenges", "context"), required=True)
    s.add_argument("--kind", choices=("interview", "data", "document", "simulation"), required=True)
    s.add_argument("--summary", required=True, help="Analyst-written claim or theme; avoid names for sharing.")
    s.add_argument("--source", required=True, help="Source reference, e.g. file, table, period, or interview notes.")
    s.add_argument("--interview")
    s.add_argument("--question")
    s.add_argument("--simulation")
    s.add_argument("--iteration", type=int, help="Zero-based simulated response iteration.")
    s = record_command(evidence, "check")
    s.add_argument("--against", required=True, help="Data/document evidence ID for this hypothesis.")
    s.add_argument("--result", choices=("corroborated", "contradicted", "inconclusive"), required=True)
    s.add_argument("--rationale", required=True)

    followups = group("followup", "Track data requests, validation, and thank-you tasks.")
    read_commands(followups)
    s = record_command(followups, "add")
    s.add_argument("--interview", required=True)
    s.add_argument("--action", required=True, dest="task")
    s.add_argument("--owner", required=True)
    s.add_argument("--due", default="")
    s = record_command(followups, "complete")
    s.add_argument("--outcome", required=True)

    s = subs.add_parser("history", help="Inspect earlier versions of a record.")
    s.add_argument("kind", choices=KINDS)
    s.add_argument("id")
    s = subs.add_parser("report", help="Synthesize evidence without profile fields or raw answers.")
    s.add_argument("--format", choices=("json", "markdown"), default="markdown")
    s.add_argument("--output", type=Path)
    s = subs.add_parser("export", help="Export ALL private records and their history to JSON.")
    s.add_argument("output", type=Path)
    return p


def output_file(path: Path, content: str) -> dict:
    # Exclusive creation prevents accidental loss of source records or previous exports.
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(content)
    except FileExistsError as exc:
        raise BowerError("already_exists", f"Output already exists: {path}. Choose a new path.") from exc
    return {"output": str(path.resolve())}


def render(value: dict, fmt: str, output: Path | None, markdown) -> dict | str:
    content = markdown(value) if fmt == "markdown" else json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    if output:
        return output_file(output, content)
    return content if fmt == "markdown" else value


def dispatch(store: Store, a: argparse.Namespace):
    command, action = a.command, getattr(a, "action", None)
    if command == "company":
        if action == "show":
            return context.company(store)
        if action == "set":
            fields = {key: getattr(a, key) for key in context.COMPANY_FIELDS}
            fields["attributes"] = json.loads(a.attributes) if a.attributes is not None else None
            return context.company_set(store, a.source, **fields)
        return context.information(
            store,
            "company",
            "company",
            a.info_id,
            a.file.read_text(encoding="utf-8") if a.file else a.text,
            a.source,
            a.kind,
            update=action == "update-info",
        )
    if command == "context":
        return render(context.dossier(store, a.stakeholder), a.format, a.output, context.markdown)
    if command == "brief":
        if action == "start":
            return brief.start(store, a.name, a.role, a.stakeholder)
        if action == "next":
            return brief.next_question(store)
        if action == "answer":
            return brief.answer(
                store, a.question_id, a.file.read_text(encoding="utf-8") if a.file else a.text, a.replace
            )
        if action == "finish":
            return brief.finish(store)
        if action == "reopen":
            return brief.reopen(store, a.reason)
        if action == "show":
            return render(brief.get(store), a.format, a.output, brief.markdown)
    kinds = {
        "stakeholder": "stakeholders",
        "persona": "personas",
        "simulation": "simulations",
        "issue": "issues",
        "hypothesis": "hypotheses",
        "interview": "interviews",
        "evidence": "evidence",
        "followup": "followups",
    }
    if action in ("list", "show"):
        return store.list(kinds[command]) if action == "list" else store.get(kinds[command], a.id)
    if command == "status":
        return w.status(store)
    if command == "agent-start":
        return w.next_steps(store)
    if command == "coverage":
        return w.coverage(store)
    if command == "history":
        return store.history(a.kind, a.id)
    if command == "report":
        return render(report_data(store), a.format, a.output, report_markdown)
    if command == "export":
        return output_file(a.output, json.dumps(export_data(store), indent=2, ensure_ascii=False) + "\n")
    if command == "stakeholder":
        if action == "import":
            return context.import_people(store, a.file, a.source)
        if action in ("add-info", "update-info"):
            from . import personas

            text = a.file.read_text(encoding="utf-8") if a.file else a.text
            return personas.information(store, a.id, a.info_id, text, a.source, a.kind, update=action == "update-info")
        fields = {
            k: getattr(a, k)
            for k in ("name", "role", "department", "tenure", "email", "incentives", "sensitivities", "notes")
        }
        fields["profile_source"] = a.source
        fields["attributes"] = (
            json.loads(a.attributes) if a.attributes is not None else ({} if action == "add" else None)
        )
        return (w.stakeholder_add if action == "add" else w.stakeholder_update)(store, a.id, **fields)
    if command == "persona":
        from . import personas

        return personas.build(store, a.id, a.stakeholder, output=a.output, company_info=a.company_info)
    if command == "simulation":
        from . import simulations

        if action == "prepare":
            return simulations.prepare(
                store, a.id, a.interview, a.persona, a.model, a.service, a.n, a.local, output=a.output
            )
        if action == "handoff":
            return simulations.handoff(store, a.id)
        return simulations.register_results(store, a.id, a.results)
    if command == "issue":
        return w.issue_add(store, a.id, a.title, a.parent)
    if command == "hypothesis":
        if action == "assess":
            return w.hypothesis_assess(store, a.id, a.status, a.rationale, a.evidence)
        fields = {k: getattr(a, k) for k in ("statement", "topic", "test_question", "disconfirming_evidence")}
        if action == "revise":
            return w.hypothesis_revise(store, a.id, a.reason, **fields)
        return w.hypothesis_add(store, a.id, a.issue, **fields)
    if command == "interview":
        if action == "plan":
            return w.interview_plan(
                store, a.id, a.stakeholder, a.hypothesis, a.purpose, a.minutes, a.lead, a.note_taker, a.scheduled_at
            )
        if action == "schedule":
            return w.interview_schedule(store, a.id, a.scheduled_at, a.lead, a.note_taker)
        if action == "guide":
            return render(store.get("interviews", a.id), a.format, a.output, guide_markdown)
        if action == "question":
            return w.interview_question(store, a.id, a.question_id, a.text, a.probe)
        if action in ("build", "handoff", "register", "register-results"):
            from . import edsl_bridge

            if action == "build":
                return edsl_bridge.build(store, a.id, a.mode, output=a.output)
            if action == "handoff":
                return edsl_bridge.handoff(store, a.id)
            if action == "register":
                return edsl_bridge.register(store, a.id, a.human_survey)
            return edsl_bridge.register_results(store, a.id, a.results)
        if action == "note":
            return w.interview_note(store, a.id, a.text)
        if action == "finish":
            return w.interview_finish(store, a.id, a.summary, a.surprises, a.tensions)
    if command == "evidence":
        if action == "check":
            return w.evidence_check(store, a.id, a.against, a.result, a.rationale)
        return w.evidence_add(
            store,
            a.id,
            a.hypothesis,
            a.stance,
            a.kind,
            a.summary,
            a.source,
            a.interview,
            a.question,
            a.simulation,
            a.iteration,
        )
    if command == "followup":
        if action == "complete":
            return w.followup_complete(store, a.id, a.outcome)
        return w.followup_add(store, a.id, a.interview, a.task, a.owner, a.due)
    raise BowerError("usage_error", "Unknown command.")


def prompt(text: str) -> str:
    print(text, file=sys.stderr, flush=True)
    line = sys.stdin.readline()
    if not line:
        raise EOFError
    return line.rstrip("\n")


def run_brief(root: Path, name: str | None, role: str | None, stakeholder: str | None = None) -> dict:
    try:
        with Store(root) as store:
            existing = store.list("briefs")
        if not existing:
            if not stakeholder:
                name = name or prompt("Who is commissioning this study?")
                role = role or prompt("What is their role in the company and in this decision?")
            with Store(root) as store:
                brief.start(store, name, role, stakeholder)
        elif existing[0]["status"] == "completed":
            raise BowerError("invalid_state", "The brief is complete. Use `brief show` or `brief reopen --reason ...`.")
        print(
            "Commissioning conversation: enter real answers, or /pause to resume later. Record unknowns explicitly.",
            file=sys.stderr,
        )
        while True:
            with Store(root) as store:
                upcoming = brief.next_question(store)
            q = upcoming["question"]
            if q is None:
                break
            print(f"\n{q['text']}", file=sys.stderr)
            for probe in q["probes"]:
                print(f"  Optional: {probe}", file=sys.stderr)
            answer = prompt("Commissioner answer:").strip()
            if answer == "/pause":
                return {"status": "paused", "next_step": "bower brief run"}
            if not answer:
                continue
            with Store(root) as store:
                brief.answer(store, q["id"], answer)
        with Store(root) as store:
            result = brief.finish(store)
        return {"status": "completed", "brief": result, "next_step": "bower agent-start"}
    except (EOFError, KeyboardInterrupt):
        return {"status": "paused", "next_step": "bower brief run", "message": "Saved answers are retained."}


def main(argv: list[str] | None = None) -> int:
    try:
        a = parser().parse_args(argv)
        if a.command == "guide":
            result = {"markdown": metadata("bower")["Description"]}
        elif a.command == "next":
            try:
                with Store(a.project) if a.project else Store.find() as store:
                    result = w.next_steps(store)
            except BowerError as exc:
                if exc.code != "project_not_found":
                    raise
                result = {"next_step": "bower init PATH --company COMPANY"}
        elif a.command == "init":
            result = Store.initialize(a.path, a.company, a.question)
        elif a.command == "brief" and a.action == "run":
            with Store(a.project) if a.project else Store.find() as store:
                root = store.root
            result = run_brief(root, a.name, a.role, a.stakeholder)
        else:
            with Store(a.project) if a.project else Store.find() as store:
                result = dispatch(store, a)
        if isinstance(result, str):
            print(result)
        else:
            print(json.dumps({"status": "ok", "data": result}, indent=2, ensure_ascii=False))
        return 0
    except (BowerError, OSError, sqlite3.Error, ValueError) as exc:
        code = (
            exc.code
            if isinstance(exc, BowerError)
            else "invalid_json"
            if isinstance(exc, json.JSONDecodeError)
            else "io_error"
        )
        print(json.dumps({"status": "error", "error": {"code": code, "message": str(exc)}}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
