"""Reproducible, editable interview guides; no model calls or invented research."""

from __future__ import annotations

from . import context
from .store import BowerError, required

CONDUCT = [
    "Explain the study's purpose and agree how notes and attribution will be used before beginning.",
    "Listen more than you speak; allow silence and ask for concrete examples.",
    "Paraphrase what you heard and invite correction. Separate observation from interpretation.",
    "Explore alternative explanations and exceptions without defending a hypothesis.",
    "Discuss processes without assigning blame; allow participants to skip sensitive questions.",
    "Use the optional probes selectively. Leave time for the closing question.",
]


def make_guide(person: dict, hypotheses: list[dict], minutes: int) -> list[dict]:
    if not hypotheses or len(hypotheses) > 3:
        raise BowerError("invalid_design", "Choose 1–3 hypotheses per interview to preserve depth.")
    minimum = 10 + 6 * len(hypotheses)
    if minutes < minimum or minutes > 120:
        raise BowerError("invalid_design", f"Allow {minimum}–120 minutes for this guide.")
    questions = []

    def add(stage, text, hypothesis_id=None, probes=None, purpose=""):
        questions.append(
            {
                "id": f"q{len(questions) + 1}",
                "stage": stage,
                "text": text,
                "hypothesis_id": hypothesis_id,
                "probes": probes or [],
                "purpose": purpose,
            }
        )

    area = person.get("department") or "your area"
    add(
        "rapport",
        f"As {person['role']}, what are your main responsibilities and what does success look like?",
        probes=["What has changed since you joined?", "Which outcomes matter most to your team?"],
        purpose="Understand the stakeholder's remit and priorities.",
    )
    add(
        "facts",
        f"Walk me through a recent example of how work gets done in {area}.",
        probes=["Who was involved?", "Where are the outcomes recorded?"],
        purpose="Establish a concrete factual baseline.",
    )
    for h in hypotheses:
        add(
            "diagnostic",
            h["test_question"],
            h["id"],
            ["What did you personally observe, and when?", "Can you walk me through a specific example?"],
            "Test the hypothesis without presenting its conclusion as fact.",
        )
        add(
            "challenge",
            f"What exceptions or alternative explanations should we consider about {h['topic']}?",
            h["id"],
            ["When does this work well?", "Whose experience might differ, and why?"],
            "Seek disconfirming observations and competing explanations.",
        )
        add(
            "verification",
            f"What records or measures could help us check what is happening with {h['topic']}?",
            h["id"],
            ["Who owns those records?", "What comparisons across time or teams would be informative?"],
            "Identify independent data for triangulation.",
        )
    add(
        "sensitive",
        "What would make improvements difficult to put into practice, and what would help?",
        probes=["Which concerns should the team understand?", "What would a workable change look like to you?"],
        purpose="Understand incentives and implementation concerns after establishing rapport.",
    )
    add(
        "closing",
        "Is there anything I haven't asked that I should have?",
        probes=["Who else should we speak with?", "May we follow up to check our understanding?"],
        purpose="Invite missing issues, referrals, and permission for follow-up.",
    )
    return questions


def validate_question(question: str) -> str:
    # Heuristic only: the interviewer still reviews tone, neutrality, and relevance.
    return required(question, "Question")


def guide_markdown(interview: dict) -> str:
    p = interview["stakeholder_snapshot"]
    lines = [
        f"# Interview {interview['id']}",
        "",
        f"Stakeholder: {p['name']} — {p['role']}",
        f"Purpose: {interview['purpose']}",
        f"Duration: {interview['minutes']} minutes",
        f"Lead: {interview['lead'] or 'Unassigned'}; note taker: {interview['note_taker'] or 'Unassigned'}",
        f"Scheduled: {interview['scheduled_at'] or 'Not scheduled'}",
        "",
        "## Study mandate",
        "",
    ]
    for field in ("decision", "success", "scope", "guardrails", "delivery"):
        lines.append(f"- {field.title()}: {interview['brief_snapshot']['responses'][field]['text']}")
    lines.extend(["", "## Private interviewer preparation", ""])
    if interview.get("company_snapshot"):
        background = context.markdown({"company": interview["company_snapshot"], "stakeholders": [p]})
        # Keep dossier headings subordinate to the guide's preparation section.
        lines.extend("#" + line if line.startswith("## ") else line for line in background.splitlines()[2:])
    else:
        for field in ("department", "tenure", "incentives", "sensitivities", "notes"):
            if p.get(field):
                lines.append(f"- {field.title()}: {p[field]}")
        lines.extend(context.information_markdown(context.person_information(p)))
    lines.extend(["", "## Hypotheses to test (interviewer only)", ""])
    for h in interview["hypothesis_snapshots"]:
        lines.extend([f"- {h['id']}: {h['statement']}", f"  Disconfirming evidence: {h['disconfirming_evidence']}"])
    lines.extend(["", "## Conduct", "", *[f"- {line}" for line in CONDUCT], "", "## Questions", ""])
    for q in interview["questions"]:
        lines.extend([f"### {q['id']} · {q['stage']}", "", q["text"], ""])
        lines.extend(f"- Optional probe: {p}" for p in q["probes"])
        lines.append("")
    return "\n".join(lines)
