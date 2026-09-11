import json

import pytest

from bower import brief
from bower import workflow as w
from bower.cli import main, run_brief
from bower.design import guide_markdown
from bower.reporting import export_data, report_data, report_markdown
from bower.store import BowerError, Store


@pytest.fixture
def root(tmp_path):
    Store.initialize(tmp_path, "Example Co", "Why are deliveries late?")
    return tmp_path


def commission(store):
    brief.start(store, "Sponsor Private", "COO")
    for q in brief.QUESTIONS:
        brief.answer(store, q["id"], f"Agreed {q['id']} context")
    brief.finish(store)


def seed(store, with_brief=True):
    if with_brief:
        commission(store)
    w.stakeholder_add(
        store,
        "alex",
        name="Alex Private",
        role="Plant manager",
        department="Operations",
        incentives="Private incentive",
        sensitivities="Private sensitivity",
        attributes={"region": "East"},
    )
    w.issue_add(store, "ops", "Operations", None)
    w.hypothesis_add(
        store,
        "handoff",
        "ops",
        statement="Handoffs cause delays",
        topic="handoffs",
        test_question="Walk me through the last shift handoff.",
        disconfirming_evidence="Late orders have no handoff wait.",
    )


def plan(store):
    return w.interview_plan(store, "i1", "alex", ["handoff"], "Understand operational delays", 30)


def test_commissioning_required_and_derived_mandate(root):
    with Store(root) as s:
        seed(s, with_brief=False)
        assert w.next_steps(s)["next_steps"][0]["command"] == "bower context show"
        assert any(step["command"] == "bower brief run" for step in w.next_steps(s)["next_steps"])
        with pytest.raises(BowerError, match="commissioning"):
            plan(s)
        brief.start(s, "Sponsor", "COO")
        brief.answer(s, "decision", "Decide whether to change shift ownership")
        with pytest.raises(BowerError, match="remaining answers"):
            brief.finish(s)
        for q in brief.QUESTIONS[1:]:
            brief.answer(s, q["id"], f"Context for {q['id']}")
        brief.finish(s)
        assert s.get("project", "project")["question"] == "Decide whether to change shift ownership"
        i = plan(s)
        assert i["brief_snapshot"]["responses"]["scope"]["text"] == "Context for scope"
        assert "Decide whether to change shift ownership" in guide_markdown(i)
        brief.reopen(s, "Scope expanded")
        brief.answer(s, "scope", "Include a second site", replace=True)
        brief.finish(s)
        assert s.get("interviews", "i1")["brief_snapshot"] == i["brief_snapshot"]


def test_full_evidence_workflow_and_reports(root):
    with Store(root) as s:
        seed(s)
        i = plan(s)
        assert i["questions"][0]["stage"] == "rapport"
        assert i["questions"][-1]["stage"] == "closing"
        assert any(q["stage"] == "challenge" for q in i["questions"])
        w.interview_question(s, "i1", "q3", "Describe yesterday's overnight handoff.", ["How long did it take?"])
        w.interview_start(s, "i1", "Use unattributed themes; raw notes limited to study team")
        assert "stakeholder_snapshot" not in w.interview_next(s, "i1")
        for q in i["questions"]:
            w.interview_answer(s, "i1", q["id"], "Private raw answer", None)
        w.interview_finish(s, "i1", "Delays cluster at handoffs", "Varies by shift", "Ownership unclear")
        w.evidence_add(
            s, "e1", "handoff", "supports", "interview", "Handoffs may delay orders", "private-notes", "i1", "q3"
        )
        w.evidence_add(
            s, "e2", "handoff", "supports", "data", "Orders waited two hours at shift changes", "orders.csv rows 1–12"
        )
        w.evidence_check(s, "e1", "e2", "corroborated", "The observed dates match")
        w.hypothesis_assess(s, "handoff", "supported", "Interview and logs agree for this site", ["e1", "e2"])
        w.followup_add(s, "f1", "i1", "Check another site", "Study lead", "2026-10-01")
        w.followup_complete(s, "f1", "Second site data requested")
        rows = w.coverage(s)
        assert rows[0]["completed_interviews"] == ["i1"]
        assert rows[0]["untriangulated_claims"] == []
        data = report_data(s)
        rendered = report_markdown(data)
        assert "Handoffs may delay orders" in rendered
        assert "supported" in rendered
        for private in (
            "Alex Private",
            "Sponsor Private",
            "Private raw answer",
            "Private sensitivity",
            "private-notes",
        ):
            assert private not in json.dumps(data)
        assert export_data(s)["records"]["interviews"][0]["responses"]["q3"]["text"] == "Private raw answer"


def test_interview_state_and_references(root):
    with Store(root) as s:
        seed(s)
        plan(s)
        with pytest.raises(BowerError, match="Start the interview"):
            w.interview_answer(s, "i1", "q1", "answer", None)
        w.interview_start(s, "i1", "Agreed")
        with pytest.raises(BowerError, match="frozen"):
            w.interview_question(s, "i1", "q1", "Changed", None)
        with pytest.raises(BowerError, match="remaining questions"):
            w.interview_finish(s, "i1", "premature", "", "")
        with pytest.raises(BowerError, match="answered question"):
            w.evidence_add(s, "bad", "handoff", "supports", "interview", "Claim", "Notes", "i1", "q3")
        w.interview_answer(s, "i1", "q1", None, "Participant declined")
        with pytest.raises(BowerError, match="Use --replace"):
            w.interview_answer(s, "i1", "q1", "New", None)
        w.interview_answer(s, "i1", "q1", "Correction", None, replace=True)
        assert any(
            h["record"]["responses"].get("q1", {}).get("status") == "skipped" for h in s.history("interviews", "i1")
        )
        with pytest.raises(BowerError, match="Cite evidence"):
            w.hypothesis_assess(s, "handoff", "supported", "Seems right", [])
        with pytest.raises(BowerError, match="No issues"):
            w.issue_add(s, "missing", "Bad parent", "unknown")


def test_snapshot_and_revision_gap(root):
    with Store(root) as s:
        seed(s)
        i = plan(s)
        w.stakeholder_update(s, "alex", role="General manager", attributes={"tenure_years": 4})
        assert s.get("stakeholders", "alex")["attributes"] == {"region": "East", "tenure_years": 4}
        w.evidence_add(s, "e1", "handoff", "context", "data", "Initial data", "initial.csv")
        w.hypothesis_assess(s, "handoff", "inconclusive", "Need more coverage", ["e1"])
        w.hypothesis_revise(s, "handoff", "Narrow scope", statement="Night shift handoffs cause delays")
        assert s.get("interviews", "i1")["hypothesis_snapshots"] == i["hypothesis_snapshots"]
        assert s.get("hypotheses", "handoff")["status"] == "open"
        assert w.coverage(s)[0]["stale_guides"] == ["i1"]
        assert w.coverage(s)[0]["evidence_from_prior_statement"] == ["e1"]


def test_transaction_rolls_back_and_duplicate_init_preserves_data(root):
    with pytest.raises(RuntimeError):
        with Store(root) as s:
            w.issue_add(s, "rollback", "Rollback", None)
            raise RuntimeError("interrupted")
    with Store(root) as s:
        assert s.list("issues") == []
    with pytest.raises(BowerError, match="already exists"):
        Store.initialize(root, "Other company", "Other question")
    with Store(root) as s:
        assert s.get("project", "project")["company"] == "Example Co"


def test_brief_terminal_pause_and_resume(root, monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("We need to reduce delays\n/pause\n"))
    assert run_brief(root, "Commissioner", "COO")["status"] == "paused"
    with Store(root) as s:
        assert brief.next_question(s)["question"]["id"] == "success"
    monkeypatch.setattr("sys.stdin", io.StringIO("\n".join(["Real commissioner answer"] * 7) + "\n"))
    assert run_brief(root, None, None)["status"] == "completed"


def test_stakeholder_execution_belongs_to_ep(root, capsys):
    for command in ("start", "next", "answer", "run"):
        assert main(["--project", str(root), "interview", command, "i1"]) == 2
        assert json.loads(capsys.readouterr().err)["error"]["code"] == "usage_error"


def test_cli_json_errors_exports_and_discovery(root, capsys, monkeypatch):
    assert (
        main(
            [
                "--project",
                str(root),
                "stakeholder",
                "add",
                "bad",
                "--name",
                "Name",
                "--role",
                "Role",
                "--attributes",
                "[]",
            ]
        )
        == 2
    )
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "invalid_input"
    assert (
        main(
            [
                "--project",
                str(root),
                "stakeholder",
                "add",
                "bad",
                "--name",
                "Name",
                "--role",
                "Role",
                "--attributes",
                "{",
            ]
        )
        == 2
    )
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "invalid_json"
    nested = root / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)
    assert main(["status"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["counts"]["stakeholders"] == 0
    output = root / "export.json"
    assert main(["export", str(output)]) == 0
    capsys.readouterr()
    assert json.loads(output.read_text())["schema_version"] == 1
    assert main(["export", str(output)]) == 2
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "already_exists"
    assert main(["interview", "plan"]) == 2
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "usage_error"


@pytest.mark.parametrize("minutes", [0, -1, 15, 121])
def test_guide_rejects_unworkable_duration(root, minutes):
    with Store(root) as s:
        seed(s)
        with pytest.raises(BowerError, match="minutes"):
            w.interview_plan(s, "i1", "alex", ["handoff"], "Test", minutes)


def test_invalid_checks_and_assessment_sources(root):
    with Store(root) as s:
        seed(s)
        plan(s)
        w.interview_start(s, "i1", "Agreed")
        w.interview_answer(s, "i1", "q3", "Claim", None)
        w.evidence_add(s, "e1", "handoff", "supports", "interview", "Claim", "Notes", "i1", "q3")
        w.evidence_add(s, "e2", "handoff", "supports", "interview", "Claim again", "Notes", "i1", "q3")
        with pytest.raises(BowerError, match="data or document"):
            w.evidence_check(s, "e1", "e2", "corroborated", "Same account")
        w.hypothesis_add(
            s,
            "other",
            "ops",
            statement="Other cause",
            topic="other process",
            test_question="Describe the process",
            disconfirming_evidence="No delays",
        )
        w.evidence_add(s, "e3", "other", "context", "data", "Data", "data.csv")
        with pytest.raises(BowerError, match="another hypothesis"):
            w.hypothesis_assess(s, "handoff", "supported", "Wrong source", ["e3"])


def test_cli_commissioning_to_custom_guide(root, capsys):
    def cli(*args):
        assert main(["--project", str(root), *args]) == 0
        return json.loads(capsys.readouterr().out)["data"]

    cli("brief", "start", "--name", "Sponsor", "--role", "CEO")
    for q in brief.QUESTIONS:
        cli("brief", "answer", q["id"], "--text", f"Known {q['id']}")
    cli("brief", "finish")
    cli("stakeholder", "add", "cfo", "--name", "Pat", "--role", "CFO", "--department", "Finance")
    cli("issue", "add", "cost", "--title", "Cost")
    cli(
        "hypothesis",
        "add",
        "freight",
        "--issue",
        "cost",
        "--statement",
        "Expedites raise costs",
        "--topic",
        "freight costs",
        "--test-question",
        "How have freight costs changed?",
        "--disconfirming-evidence",
        "Flat expedite costs",
    )
    cli(
        "interview",
        "plan",
        "finance",
        "--stakeholder",
        "cfo",
        "--hypothesis",
        "freight",
        "--purpose",
        "Reconcile cost changes",
    )
    cli("interview", "question", "finance", "q3", "--text", "Walk me through the freight variance in last month's P&L.")
    guide = cli("interview", "guide", "finance", "--format", "json")
    assert "P&L" in guide["questions"][2]["text"]
    assert guide["brief_snapshot"]["commissioner"]["name"] == "Sponsor"
    cli("interview", "schedule", "finance", "--scheduled-at", "2026-10-01T09:00:00-04:00", "--lead", "Lee")
    assert cli("interview", "show", "finance")["lead"] == "Lee"
