"""The commissioning conversation establishes the mandate before fieldwork."""

from . import context
from .store import BowerError, Store, now, required

QUESTIONS = [
    {
        "id": "decision",
        "text": "What prompted this study, and what decision do you need to make with its findings?",
        "probes": ["Why now?", "Who will make the decision, and when?"],
    },
    {
        "id": "success",
        "text": "What would a useful outcome look like, and how would you measure success?",
        "probes": ["Which business metrics or observable changes matter?", "What would make this study unhelpful?"],
    },
    {
        "id": "scope",
        "text": "Which parts of the business should we examine, and what is outside the scope?",
        "probes": ["Which teams, locations, processes, and time period?", "What is already decided?"],
    },
    {
        "id": "beliefs",
        "text": "What do you currently think explains the problem, and what would change your mind?",
        "probes": ["What evidence supports that view?", "What alternative explanations should we test?"],
    },
    {
        "id": "stakeholders",
        "text": "Whose experience should we hear, including people likely to see things differently?",
        "probes": [
            "Who can introduce us?",
            "Who is affected, owns the process, or might be missing from the usual conversations?",
        ],
    },
    {
        "id": "data",
        "text": "What existing evidence and business data can we use to check what we hear?",
        "probes": ["Who owns it and can grant access?", "Are there earlier studies or known gaps?"],
    },
    {
        "id": "guardrails",
        "text": "What should we agree about confidentiality, sensitive topics, and communicating the study?",
        "probes": [
            "Who may access raw notes, and how should findings be attributed?",
            "What concerns might participants have?",
            "What can we truthfully promise them?",
        ],
    },
    {
        "id": "delivery",
        "text": "What deliverables, timing, and practical constraints should shape the work?",
        "probes": [
            "Who needs to act on the findings?",
            "What time and resources are available?",
            "Is there anything I haven't asked that we should understand before starting?",
        ],
    },
]


def get(store: Store) -> dict:
    return store.get("briefs", "commissioning")


def start(store: Store, name: str | None = None, role: str | None = None, stakeholder: str | None = None) -> dict:
    if stakeholder and (name is not None or role is not None):
        raise BowerError("invalid_input", "Use --stakeholder or --name and --role, not both.")
    person = store.get("stakeholders", stakeholder) if stakeholder else None
    if person:
        name, role = person["name"], person["role"]
    return store.save(
        "briefs",
        {
            "id": "commissioning",
            "commissioner": {"name": required(name, "Commissioner name"), "role": required(role, "Commissioner role")},
            "commissioner_snapshot": person,
            "company_snapshot": context.company(store),
            "status": "in_progress",
            "questions": QUESTIONS,
            "responses": {},
        },
        create=True,
    )


def next_question(store: Store) -> dict:
    record = get(store)
    pending = [q for q in record["questions"] if q["id"] not in record["responses"]]
    return {"status": record["status"], "remaining": len(pending), "question": pending[0] if pending else None}


def answer(store: Store, question_id: str, text: str, replace: bool = False) -> dict:
    record = get(store)
    if record["status"] != "in_progress":
        raise BowerError("invalid_state", "Reopen the brief before correcting the commissioning conversation.")
    if question_id not in {q["id"] for q in record["questions"]}:
        raise BowerError("not_found", f"Unknown commissioning question '{question_id}'.")
    if question_id in record["responses"] and not replace:
        raise BowerError("already_answered", "Use --replace to correct an answer; history is retained.")
    record["responses"][question_id] = {"text": required(text, "Commissioner answer"), "at": now()}
    store.save("briefs", record)
    return {"question_id": question_id, **record["responses"][question_id]}


def finish(store: Store) -> dict:
    record = get(store)
    if record["status"] != "in_progress":
        raise BowerError("invalid_state", "The commissioning brief is already complete.")
    pending = [q["id"] for q in record["questions"] if q["id"] not in record["responses"]]
    if pending:
        raise BowerError(
            "incomplete_brief", f"Record the remaining answers (including explicit unknowns): {', '.join(pending)}."
        )
    record.update(status="completed", completed_at=now())
    store.save("briefs", record)
    project = store.get("project", "project")
    project["question"] = record["responses"]["decision"]["text"]
    store.save("project", project)
    return record


def reopen(store: Store, reason: str) -> dict:
    record = get(store)
    if record["status"] != "completed":
        raise BowerError("invalid_state", "This brief is already in progress.")
    record.update(status="in_progress")
    record.setdefault("revisions", []).append({"at": now(), "reason": required(reason, "Revision reason")})
    return store.save("briefs", record)


def completed(store: Store) -> dict:
    records = store.list("briefs")
    if not records or records[0]["status"] != "completed":
        raise BowerError("brief_required", "Complete the commissioning conversation first: `bower brief run`.")
    return records[0]


def markdown(record: dict) -> str:
    lines = [
        "# Commissioning brief",
        "",
        f"Commissioner: {record['commissioner']['name']} — {record['commissioner']['role']}",
        f"Status: {record['status']}",
        "",
    ]
    for q in record["questions"]:
        lines.extend(
            [
                f"## {q['id'].title()}",
                "",
                q["text"],
                "",
                record["responses"].get(q["id"], {}).get("text", "Not yet discussed."),
                "",
            ]
        )
    lines.extend(["Commissioner beliefs are starting hypotheses, not findings. Review unknowns before fieldwork.", ""])
    return "\n".join(lines)
