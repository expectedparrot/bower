"""Validated domain operations. The caller owns the transaction."""

from __future__ import annotations

from datetime import date, datetime

from . import brief, context
from .design import make_guide, validate_question
from .store import KINDS, BowerError, Store, now, required


def choice(value: str, allowed: tuple[str, ...], label: str) -> str:
    if value not in allowed:
        raise BowerError("invalid_input", f"{label} must be one of: {', '.join(allowed)}.")
    return value


def timestamp(value: str) -> str:
    if value:
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                raise ValueError
        except ValueError as exc:
            raise BowerError(
                "invalid_input", "Schedule must be an ISO timestamp with timezone, e.g. 2026-09-15T10:00-04:00."
            ) from exc
    return value


def stakeholder_add(store: Store, record_id: str, **fields) -> dict:
    for field in ("name", "role"):
        fields[field] = required(fields[field], field.title())
    if not isinstance(fields.get("attributes", {}), dict):
        raise BowerError("invalid_input", "Attributes must be a JSON object.")
    return store.save("stakeholders", {"id": record_id, **fields}, create=True)


def stakeholder_update(store: Store, record_id: str, **fields) -> dict:
    record = store.get("stakeholders", record_id)
    for key, value in fields.items():
        if value is not None:
            if key in ("name", "role"):
                value = required(value, key.title())
            if key == "attributes":
                if not isinstance(value, dict):
                    raise BowerError("invalid_input", "Attributes must be a JSON object.")
                value = {**record.get("attributes", {}), **value}
            record[key] = value
    return store.save("stakeholders", record)


def issue_add(store: Store, record_id: str, title: str, parent: str | None) -> dict:
    if parent:
        store.get("issues", parent)
    return store.save(
        "issues", {"id": record_id, "title": required(title, "Issue title"), "parent_id": parent}, create=True
    )


def hypothesis_add(store: Store, record_id: str, issue: str, **fields) -> dict:
    store.get("issues", issue)
    for key in ("statement", "topic", "test_question", "disconfirming_evidence"):
        fields[key] = required(fields[key], key.replace("_", " ").title())
    return store.save(
        "hypotheses", {"id": record_id, "issue_id": issue, **fields, "status": "open", "assessments": []}, create=True
    )


def hypothesis_revise(store: Store, record_id: str, reason: str, **fields) -> dict:
    record = store.get("hypotheses", record_id)
    reason = required(reason, "Revision reason")
    changed = {k: required(v, k) for k, v in fields.items() if v is not None}
    if not changed:
        raise BowerError("invalid_input", "Supply at least one hypothesis field to revise.")
    record.update(changed)
    record["status"] = "open"
    record.setdefault("revisions", []).append({"at": now(), "reason": reason, "changes": changed})
    return store.save("hypotheses", record)


def hypothesis_assess(store: Store, record_id: str, status: str, rationale: str, evidence_ids: list[str]) -> dict:
    record = store.get("hypotheses", record_id)
    choice(status, ("open", "supported", "rejected", "inconclusive"), "Status")
    rationale = required(rationale, "Assessment rationale")
    evidence_ids = list(dict.fromkeys(evidence_ids))
    if status != "open" and not evidence_ids:
        raise BowerError("missing_evidence", "Cite evidence for a hypothesis assessment.")
    sources = []
    for eid in evidence_ids:
        evidence = store.get("evidence", eid)
        sources.append(evidence["kind"])
        if evidence["hypothesis_id"] != record_id:
            raise BowerError("invalid_reference", f"Evidence '{eid}' concerns another hypothesis.")
    record["status"] = status
    basis = (
        "simulation"
        if sources and all(s == "simulation" for s in sources)
        else "mixed"
        if "simulation" in sources
        else "observed"
    )
    record["assessment_basis"] = basis
    record["assessments"].append(
        {"at": now(), "status": status, "rationale": rationale, "evidence_ids": evidence_ids, "basis": basis}
    )
    return store.save("hypotheses", record)


def interview_plan(
    store: Store,
    record_id: str,
    stakeholder: str,
    hypotheses: list[str],
    purpose: str,
    minutes: int,
    lead: str = "",
    note_taker: str = "",
    scheduled_at: str = "",
) -> dict:
    mandate = brief.completed(store)
    person = store.get("stakeholders", stakeholder)
    selected = [store.get("hypotheses", hid) for hid in dict.fromkeys(hypotheses)]
    questions = make_guide(person, selected, minutes)
    return store.save(
        "interviews",
        {
            "id": record_id,
            "stakeholder_id": stakeholder,
            "stakeholder_snapshot": person,
            "company_snapshot": context.company(store),
            "brief_snapshot": mandate,
            "hypothesis_ids": [h["id"] for h in selected],
            "hypothesis_snapshots": selected,
            "purpose": required(purpose, "Interview purpose"),
            "minutes": minutes,
            "lead": lead,
            "note_taker": note_taker,
            "scheduled_at": timestamp(scheduled_at),
            "status": "planned",
            "questions": questions,
            "responses": {},
            "notes": [],
            "debrief": None,
            "attribution_agreement": None,
        },
        create=True,
    )


def editable(interview: dict) -> None:
    if interview["status"] != "planned":
        raise BowerError(
            "invalid_state",
            "The guide is frozen after building or starting an interview. Plan a new interview to change it.",
        )


def interview_schedule(
    store: Store, record_id: str, scheduled_at: str, lead: str | None, note_taker: str | None
) -> dict:
    record = store.get("interviews", record_id)
    editable(record)
    record["scheduled_at"] = timestamp(required(scheduled_at, "Schedule"))
    if lead is not None:
        record["lead"] = lead
    if note_taker is not None:
        record["note_taker"] = note_taker
    return store.save("interviews", record)


def interview_question(store: Store, record_id: str, question_id: str, text: str, probes: list[str] | None) -> dict:
    record = store.get("interviews", record_id)
    editable(record)
    question = get_question(record, question_id)
    question["text"] = validate_question(text)
    if probes is not None:
        question["probes"] = [required(p, "Probe") for p in probes]
    return store.save("interviews", record)


def get_question(interview: dict, question_id: str) -> dict:
    for q in interview["questions"]:
        if q["id"] == question_id:
            return q
    raise BowerError("not_found", f"No question '{question_id}' in interview '{interview['id']}'.")


def interview_start(store: Store, record_id: str, agreement: str) -> dict:
    record = store.get("interviews", record_id)
    editable(record)
    record.update(
        status="in_progress", started_at=now(), attribution_agreement=required(agreement, "Attribution agreement")
    )
    return store.save("interviews", record)


def interview_next(store: Store, record_id: str) -> dict:
    record = store.get("interviews", record_id)
    pending = [q for q in record["questions"] if q["id"] not in record["responses"]]
    # Deliberately omit private preparation and hypothesis statements from the participant prompt.
    return {
        "interview_id": record_id,
        "status": record["status"],
        "remaining": len(pending),
        "question": {k: pending[0][k] for k in ("id", "stage", "text", "probes")} if pending else None,
    }


def interview_answer(
    store: Store, record_id: str, question_id: str, text: str | None, skip_reason: str | None, replace: bool = False
) -> dict:
    record = store.get("interviews", record_id)
    if record["status"] != "in_progress":
        raise BowerError(
            "invalid_state", "Start the interview before recording answers; completed interviews are closed."
        )
    get_question(record, question_id)
    if (text is None) == (skip_reason is None):
        raise BowerError("invalid_input", "Supply either answer text or a skip reason.")
    if question_id in record["responses"] and not replace:
        raise BowerError(
            "already_answered", "This question has an answer. Use --replace to correct it; history is retained."
        )
    response = {
        "at": now(),
        "status": "skipped" if skip_reason is not None else "answered",
        "text": required(text if text is not None else skip_reason, "Response"),
    }
    record["responses"][question_id] = response
    store.save("interviews", record)
    return {"interview_id": record_id, "question_id": question_id, **response}


def interview_note(store: Store, record_id: str, text: str) -> dict:
    record = store.get("interviews", record_id)
    record["notes"].append({"at": now(), "text": required(text, "Note")})
    return store.save("interviews", record)


def interview_finish(store: Store, record_id: str, summary: str, surprises: str, tensions: str) -> dict:
    record = store.get("interviews", record_id)
    if record["status"] not in ("in_progress", "received"):
        raise BowerError("invalid_state", "Register interview results before recording the final debrief.")
    pending = [q["id"] for q in record["questions"] if q["id"] not in record["responses"]]
    if pending:
        raise BowerError(
            "incomplete_interview", f"Answer or explicitly skip remaining questions: {', '.join(pending)}."
        )
    record.update(
        status="completed",
        completed_at=now(),
        debrief={
            "summary": required(summary, "Debrief summary"),
            "surprises": surprises,
            "tensions": tensions,
            "at": now(),
        },
    )
    return store.save("interviews", record)


def evidence_add(
    store: Store,
    record_id: str,
    hypothesis: str,
    stance: str,
    kind: str,
    summary: str,
    source: str,
    interview: str | None = None,
    question: str | None = None,
    simulation: str | None = None,
    iteration: int | None = None,
) -> dict:
    h = store.get("hypotheses", hypothesis)
    choice(stance, ("supports", "challenges", "context"), "Stance")
    choice(kind, ("interview", "data", "document", "simulation"), "Evidence kind")
    if kind != "simulation" and (simulation is not None or iteration is not None):
        raise BowerError("invalid_reference", "Simulation references require --kind simulation.")
    record = {
        "id": record_id,
        "hypothesis_id": hypothesis,
        "hypothesis_snapshot": h,
        "stance": stance,
        "kind": kind,
        "summary": required(summary, "Evidence summary"),
        "source": required(source, "Source reference"),
        "interview_id": interview,
        "question_id": question,
        "checks": [],
    }
    if kind == "simulation":
        if not simulation or not question or iteration is None or interview:
            raise BowerError(
                "invalid_reference",
                "Simulation evidence requires --simulation, --question, and --iteration, without --interview.",
            )
        sim = store.get("simulations", simulation)
        if sim["status"] != "completed":
            raise BowerError("invalid_state", "Register simulation results before recording findings.")
        row = next((r for r in sim["responses"] if r["iteration"] == iteration), None)
        if row is None or question not in row["answers"]:
            raise BowerError("invalid_reference", "The simulation has no answer for that iteration and question.")
        record.update(
            simulation_id=simulation,
            iteration=iteration,
            persona_id=sim["persona_id"],
            response_snapshot={"text": row["answers"][question], "source": "simulation"},
        )
    elif kind == "interview":
        if not interview or not question:
            raise BowerError("invalid_reference", "Interview evidence requires --interview and --question.")
        i = store.get("interviews", interview)
        get_question(i, question)
        response = i["responses"].get(question)
        if not response or response["status"] != "answered":
            raise BowerError("invalid_reference", "Interview evidence must cite an answered question.")
        record["response_snapshot"] = response
        record["stakeholder_id"] = i["stakeholder_id"]
    elif interview or question:
        raise BowerError("invalid_reference", "Only interview evidence accepts interview/question references.")
    return store.save("evidence", record, create=True)


def evidence_check(store: Store, record_id: str, against: str, result: str, rationale: str) -> dict:
    record, other = store.get("evidence", record_id), store.get("evidence", against)
    if record_id == against or record["hypothesis_id"] != other["hypothesis_id"]:
        raise BowerError("invalid_reference", "Check against a different evidence item for the same hypothesis.")
    if other["kind"] not in ("data", "document"):
        raise BowerError("invalid_reference", "Triangulation requires a data or document source.")
    choice(result, ("corroborated", "contradicted", "inconclusive"), "Check result")
    record["checks"].append(
        {"against": against, "result": result, "rationale": required(rationale, "Rationale"), "at": now()}
    )
    return store.save("evidence", record)


def followup_add(store: Store, record_id: str, interview: str, action: str, owner: str, due: str) -> dict:
    store.get("interviews", interview)
    if due:
        try:
            date.fromisoformat(due)
        except ValueError as exc:
            raise BowerError("invalid_input", "Due date must be YYYY-MM-DD.") from exc
    return store.save(
        "followups",
        {
            "id": record_id,
            "interview_id": interview,
            "action": required(action, "Action"),
            "owner": required(owner, "Owner"),
            "due": due,
            "status": "open",
        },
        create=True,
    )


def followup_complete(store: Store, record_id: str, outcome: str) -> dict:
    record = store.get("followups", record_id)
    if record["status"] == "completed":
        raise BowerError("invalid_state", "This follow-up is already complete.")
    record.update(status="completed", outcome=required(outcome, "Outcome"), completed_at=now())
    return store.save("followups", record)


def status(store: Store) -> dict:
    records = {kind: store.list(kind) for kind in KINDS}
    return {
        "project": store.get("project", "project"),
        "root": str(store.root),
        "counts": {k: len(v) for k, v in records.items()},
        "open_hypotheses": [h["id"] for h in records["hypotheses"] if h["status"] == "open"],
        "pending_interviews": [
            i["id"]
            for i in records["interviews"]
            if i["status"] != "completed" and i.get("survey_registration", {}).get("mode") != "simulation"
        ],
        "pending_simulations": [s["id"] for s in records["simulations"] if s["status"] != "completed"],
        "open_followups": [f["id"] for f in records["followups"] if f["status"] == "open"],
        "untriangulated_claims": [e["id"] for e in records["evidence"] if e["kind"] == "interview" and not e["checks"]],
    }


def coverage(store: Store) -> list[dict]:
    interviews, evidence = store.list("interviews"), store.list("evidence")
    simulations = store.list("simulations")
    rows = []
    for h in store.list("hypotheses"):
        selected = [i for i in interviews if h["id"] in i["hypothesis_ids"]]
        items = [e for e in evidence if e["hypothesis_id"] == h["id"]]
        rows.append(
            {
                "hypothesis_id": h["id"],
                "issue_id": h["issue_id"],
                "status": h["status"],
                "assessment_basis": h.get("assessment_basis", "observed"),
                "planned_interviews": [
                    i["id"] for i in selected if i.get("survey_registration", {}).get("mode") != "simulation"
                ],
                "completed_interviews": [i["id"] for i in selected if i["status"] == "completed"],
                "stakeholders_heard": sorted({e["stakeholder_id"] for e in items if e["kind"] == "interview"}),
                "evidence_counts": {
                    s: sum(e["stance"] == s and e["kind"] != "simulation" for e in items)
                    for s in ("supports", "challenges", "context")
                },
                "simulation_evidence_counts": {
                    s: sum(e["stance"] == s and e["kind"] == "simulation" for e in items)
                    for s in ("supports", "challenges", "context")
                },
                "completed_simulations": [
                    sim["id"]
                    for sim in simulations
                    if sim["status"] == "completed" and sim["interview_id"] in {i["id"] for i in selected}
                ],
                "data_sources": [e["id"] for e in items if e["kind"] in ("data", "document")],
                "untriangulated_claims": [e["id"] for e in items if e["kind"] == "interview" and not e["checks"]],
                "stale_guides": [
                    i["id"]
                    for i in selected
                    if any(
                        snap["id"] == h["id"] and snap["statement"] != h["statement"]
                        for snap in i["hypothesis_snapshots"]
                    )
                ],
                "evidence_from_prior_statement": [
                    e["id"] for e in items if e["hypothesis_snapshot"]["statement"] != h["statement"]
                ],
            }
        )
    return rows


def next_steps(store: Store) -> dict:
    state = status(store)
    briefs = store.list("briefs")
    if not briefs or briefs[0]["status"] != "completed":
        return {
            "state": state,
            "next_steps": [
                {
                    "command": "bower context show",
                    "reason": "Review firm details, known people, and sourced background before commissioning.",
                },
                {
                    "command": "bower company set --help",
                    "reason": "Add or revise firm details as context becomes available.",
                },
                {
                    "command": "bower stakeholder import --help",
                    "reason": "Load known people up front, or add them individually.",
                },
                {
                    "command": "bower brief run",
                    "reason": "Interview the commissioner about the decision, success, scope, beliefs, access, and confidentiality before fieldwork.",
                },
            ],
            "conduct": "Ask one question at a time. Treat sponsor beliefs as hypotheses, and record unknowns explicitly.",
        }
    actions = []
    if not state["counts"]["stakeholders"]:
        actions.append({"command": "bower stakeholder add --help", "reason": "Record interviewees and their context."})
    if not state["counts"]["issues"]:
        actions.append(
            {"command": "bower issue add --help", "reason": "Decompose the decision question into issue branches."}
        )
    if not state["counts"]["hypotheses"]:
        actions.append(
            {
                "command": "bower hypothesis add --help",
                "reason": "State testable hypotheses and disconfirming evidence.",
            }
        )
    for row in coverage(store):
        if not row["planned_interviews"] and not any(
            row["hypothesis_id"] in i["hypothesis_ids"] for i in store.list("interviews")
        ):
            actions.append(
                {"command": "bower interview plan --help", "reason": f"Design an interview for {row['hypothesis_id']}."}
            )
    sims = store.list("simulations")
    for sim in sims:
        if sim["status"] == "prepared":
            from .simulations import handoff as simulation_handoff

            actions.extend(simulation_handoff(store, sim["id"]))
    for i in store.list("interviews"):
        if i.get("survey_registration", {}).get("mode") == "simulation" and any(
            sim["interview_id"] == i["id"] for sim in sims
        ):
            continue
        if i.get("survey_registration") and i["status"] != "completed":
            from .edsl_bridge import handoff

            steps = handoff(store, i["id"])
            # Sending an invitation is an explicit external action, not a repeated recommendation.
            actions.extend(step for step in steps if not step["sends_email"])
            continue
        if i["status"] != "completed":
            actions.append(
                {
                    "command": f"bower interview build {i['id']} --output artifacts/interviews/{i['id']}"
                    if i["status"] == "planned"
                    else f"bower interview show {i['id']}",
                    "reason": "Review the guide, then build and register its EDSL survey for humanize delivery."
                    if i["status"] == "planned"
                    else "Review the existing interview record.",
                }
            )
    if state["untriangulated_claims"]:
        actions.append(
            {"command": "bower evidence check --help", "reason": "Check interview claims against data or documents."}
        )
    if state["open_followups"]:
        actions.append({"command": "bower followup list", "reason": "Review outstanding follow-ups."})
    if not actions:
        actions.append({"command": "bower report", "reason": "Review findings, gaps, and hypothesis assessments."})
    return {
        "state": state,
        "next_steps": actions,
        "conduct": "Record real answers faithfully; assess evidence explicitly.",
    }
