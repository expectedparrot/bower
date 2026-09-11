"""Synthesis with explicit evidence gaps, and portable record exports."""

from .store import KINDS, Store
from .workflow import coverage


def report_data(store: Store) -> dict:
    evidence = store.list("evidence")
    hypotheses = []
    rows = {r["hypothesis_id"]: r for r in coverage(store)}
    for h in store.list("hypotheses"):
        items = [e for e in evidence if e["hypothesis_id"] == h["id"]]
        hypotheses.append(
            {
                "id": h["id"],
                "issue_id": h["issue_id"],
                "statement": h["statement"],
                "status": h["status"],
                "assessment_basis": h.get("assessment_basis", "observed"),
                "disconfirming_evidence": h["disconfirming_evidence"],
                "latest_assessment": h["assessments"][-1] if h["assessments"] else None,
                "coverage": {k: v for k, v in rows[h["id"]].items() if k != "stakeholders_heard"},
                "evidence": [{k: e[k] for k in ("id", "kind", "stance", "summary", "checks")} for e in items],
            }
        )
    return {
        "project": store.get("project", "project"),
        "issues": store.list("issues"),
        "hypotheses": hypotheses,
        "report_scope": "Names, profiles, raw answers, notes, and source locations are omitted. "
        "Review free-text summaries and rationale for identifying details before sharing.",
        "interpretation": "Statuses are analyst judgments, not statistical confidence. "
        "Counts do not establish independent corroboration; checks record analyst review. "
        "Simulation findings are model-generated and do not count as stakeholder testimony or independent business data.",
    }


def report_markdown(data: dict) -> str:
    lines = [
        f"# {data['project']['company']} — interview synthesis",
        "",
        data["project"]["question"],
        "",
        data["report_scope"],
        "",
        data["interpretation"],
        "",
    ]
    for h in data["hypotheses"]:
        lines.extend(
            [
                f"## {h['id']}: {h['statement']}",
                "",
                f"Status: **{h['status']}** · Issue: {h['issue_id']} · Assessment basis: {h['assessment_basis']}",
                f"Would disconfirm: {h['disconfirming_evidence']}",
                "",
            ]
        )
        if h["latest_assessment"]:
            a = h["latest_assessment"]
            lines.extend(
                [
                    f"Latest recorded assessment ({a['status']}, {a.get('basis', 'observed')}): {a['rationale']}",
                    f"Cited evidence: {', '.join(a['evidence_ids']) or 'None'}",
                    "",
                ]
            )
        if not h["evidence"]:
            lines.append("No evidence recorded yet.")
        for e in h["evidence"]:
            if e["kind"] == "simulation":
                continue
            lines.append(f"- [{e['id']}] {e['stance']} ({e['kind']}): {e['summary']}")
            for check in e["checks"]:
                lines.append(f"  Check against {check['against']}: {check['result']} — {check['rationale']}")
        simulated = [e for e in h["evidence"] if e["kind"] == "simulation"]
        if simulated:
            lines.extend(["", "### Simulation findings", ""])
            for e in simulated:
                lines.append(f"- [{e['id']}] {e['stance']} (simulation): {e['summary']}")
                for check in e["checks"]:
                    lines.append(f"  Check against {check['against']}: {check['result']} — {check['rationale']}")
        c = h["coverage"]
        lines.extend(
            [
                "",
                f"Completed/planned interviews: {len(c['completed_interviews'])}/{len(c['planned_interviews'])}",
                f"Completed simulations: {', '.join(c['completed_simulations']) or 'None'}",
                f"Untriangulated claims: {', '.join(c['untriangulated_claims']) or 'None'}",
                f"Data/document sources: {', '.join(c['data_sources']) or 'None'}",
                f"Guides using a prior hypothesis: {', '.join(c['stale_guides']) or 'None'}",
                f"Evidence using a prior hypothesis: {', '.join(c['evidence_from_prior_statement']) or 'None'}",
                "",
            ]
        )
    return "\n".join(lines)


def export_data(store: Store) -> dict:
    return {
        "schema_version": 1,
        "project": store.get("project", "project"),
        "records": {k: store.list(k) for k in KINDS},
        "history": {k: {r["id"]: store.history(k, r["id"]) for r in store.list(k)} for k in KINDS},
    }
