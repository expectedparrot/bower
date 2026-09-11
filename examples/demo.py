"""Offline study example using native EDSL result fixtures; no hosting or delivery."""

from __future__ import annotations

import argparse
import contextlib
import io
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bower.cli import main  # noqa: E402
from bower.edsl_bridge import edsl_module, local_load  # noqa: E402


def demo(path: Path) -> None:
    def run(*args):
        with contextlib.redirect_stdout(io.StringIO()):
            result = main(["--project", str(path), *args])
        if result:
            raise RuntimeError(f"Demo command failed: {args}")

    run("init", str(path), "--company", "Acme Manufacturing")
    run(
        "company",
        "set",
        "--industry",
        "Industrial manufacturing",
        "--description",
        "Makes components for business customers",
        "--business-model",
        "Manufacture to customer orders",
        "--attributes",
        '{"sites":["North","South"]}',
        "--source",
        "Company overview supplied by Morgan",
    )
    run(
        "company",
        "add-info",
        "footprint",
        "--text",
        "North and South share central finance; North runs day and overnight shifts",
        "--source",
        "Company overview and organization chart",
        "--kind",
        "fact",
    )
    run(
        "company",
        "add-info",
        "delivery-pattern",
        "--text",
        "Delays may be concentrated at North; the South comparison is unverified",
        "--source",
        "Initial email from Morgan",
        "--kind",
        "assumption",
    )
    run(
        "stakeholder",
        "import",
        "--file",
        str(Path(__file__).with_name("people.json")),
        "--source",
        "Organization chart supplied by Morgan",
    )
    run(
        "stakeholder",
        "add-info",
        "alex",
        "responsibilities",
        "--text",
        "Owns the shift schedule and reviews the overnight backlog each morning",
        "--source",
        "Role description and introductory email",
        "--kind",
        "fact",
    )
    run(
        "stakeholder",
        "add-info",
        "alex",
        "change-preference",
        "--text",
        "Likely prefers changes that clarify ownership without adding approvals",
        "--source",
        "Analyst working assumption",
        "--kind",
        "assumption",
    )
    run(
        "stakeholder",
        "add-info",
        "pat",
        "records-access",
        "--text",
        "Maintains the late-order cost sample and can retrieve freight invoices",
        "--source",
        "Finance team introduction",
        "--kind",
        "fact",
    )
    run("context", "show", "--output", str(path / "study-context.md"))
    run("brief", "start", "--stakeholder", "morgan")
    responses = {
        "decision": "Decide how to reduce late deliveries at the North plant without adding headcount.",
        "success": "Find causes we can verify against order logs and propose a pilot to improve on-time delivery.",
        "scope": "North plant, last quarter. Compare with South plant if data is available. Pricing is out of scope.",
        "beliefs": "I suspect shift ownership gaps. I would change my mind if timestamps locate delays upstream.",
        "stakeholders": "Plant manager, finance lead, shift supervisors, and frontline staff including dissenters.",
        "data": "Order timestamps from operations, shipment logs, and freight invoices from finance.",
        "guardrails": "Study team retains notes. Share unattributed themes. Explain that we are studying processes.",
        "delivery": "A short diagnostic and proposed pilot in two weeks. Confirm ownership and practical constraints.",
    }
    for key, value in responses.items():
        run("brief", "answer", key, "--text", value)
    run("brief", "finish")
    run("issue", "add", "operations", "--title", "Operational causes of late deliveries")
    run("issue", "add", "handoffs", "--title", "Shift handoffs", "--parent", "operations")
    run(
        "hypothesis",
        "add",
        "ownership",
        "--issue",
        "handoffs",
        "--statement",
        "Ownership gaps at shift changes delay orders",
        "--topic",
        "shift handoffs",
        "--test-question",
        "Walk me through how orders move across a shift change.",
        "--disconfirming-evidence",
        "Order timestamps show that delays occur before shift handoffs",
    )
    people = [
        (
            "alex",
            "Alex",
            "Plant manager",
            "Operations",
            "Unassigned orders can wait until the next team notices.",
        ),
        (
            "pat",
            "Pat",
            "Finance lead",
            "Finance",
            "Our sample shows most late orders waiting for materials earlier in the day.",
        ),
    ]
    for pid, name, role, department, claim in people:
        iid = f"{pid}-01"
        run(
            "interview",
            "plan",
            iid,
            "--stakeholder",
            pid,
            "--hypothesis",
            "ownership",
            "--purpose",
            f"Understand {department.lower()}'s observations",
        )
        if pid == "pat":
            run(
                "interview",
                "question",
                iid,
                "q3",
                "--text",
                "Walk me through the timing and costs in your sample of late orders.",
            )
        run("interview", "build", iid, "--output", str(path / "artifacts" / "interviews" / iid))
        run("interview", "register", iid, "--human-survey", str(uuid4()))
        answers = [
            f"I lead {department.lower()}.",
            "We review yesterday's orders each morning.",
            claim,
            "Some delays come from material shortages.",
            "Check order IDs, shift timestamps, and material availability.",
            "Clarify ownership without adding duplicative approvals.",
            "Speak to the night-shift team as well.",
        ]
        # Construct an offline fixture at the EP boundary; never execute or deliver here.
        edsl = edsl_module()
        base = path / "artifacts" / "interviews" / iid
        survey = local_load(edsl.Survey, base / "survey.ep")
        target = local_load(edsl.AgentList, base / "agents.ep")[0]
        row = edsl.Result(
            agent=target,
            scenario=edsl.Scenario(),
            model=edsl.Model("test"),
            iteration=0,
            answer={f"q{index}": answer for index, answer in enumerate(answers, 1)},
            survey=survey,
        )
        source = base / "results.ep"
        edsl.Results(survey=survey, data=[row]).git.save(str(source), message="Offline demo response fixture")
        run("interview", "register-results", iid, "--results", str(source))
        run(
            "interview",
            "finish",
            iid,
            "--summary",
            claim,
            "--tensions",
            "Teams locate the delay at different process steps",
        )
        run(
            "evidence",
            "add",
            f"e-{pid}",
            "--hypothesis",
            "ownership",
            "--kind",
            "interview",
            "--stance",
            "supports" if pid == "alex" else "challenges",
            "--interview",
            iid,
            "--question",
            "q3",
            "--source",
            f".bower/interviews/{iid}/results.ep, answer.q3",
            "--summary",
            claim,
        )
    run(
        "evidence",
        "add",
        "e-log",
        "--hypothesis",
        "ownership",
        "--kind",
        "data",
        "--stance",
        "context",
        "--source",
        "Five-order sample reviewed by the study team",
        "--summary",
        "Two orders waited at shift change; three waited for materials.",
    )
    run(
        "evidence",
        "check",
        "e-alex",
        "--against",
        "e-log",
        "--result",
        "inconclusive",
        "--rationale",
        "Some handoff waits are present, but the sample cannot establish the primary cause.",
    )
    run(
        "hypothesis",
        "assess",
        "ownership",
        "--status",
        "inconclusive",
        "--evidence",
        "e-alex",
        "--evidence",
        "e-pat",
        "--evidence",
        "e-log",
        "--rationale",
        "Accounts conflict and the small sample contains multiple causes. Compare complete timestamp distributions.",
    )
    run(
        "followup",
        "add",
        "logs",
        "--interview",
        "alex-01",
        "--owner",
        "Study lead",
        "--action",
        "Request complete order timestamps and interview the night-shift supervisor",
    )
    run(
        "followup",
        "add",
        "thanks",
        "--interview",
        "pat-01",
        "--owner",
        "Study lead",
        "--action",
        "Thank the participant and check our interpretation of material delays",
    )
    run("brief", "show", "--output", str(path / "commissioning-brief.md"))
    run("interview", "guide", "alex-01", "--output", str(path / "alex-guide.md"))
    run("report", "--output", str(path / "synthesis.md"))
    run("export", str(path / "records.json"))
    print(f"Created offline example study and reports at {path.resolve()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, required=True, help="A new engagement directory")
    demo(parser.parse_args().path)
