"""Context works before commissioning and preserves sources and preparation snapshots."""

import json

import pytest

from bower import brief, context, workflow
from bower.cli import main
from bower.design import guide_markdown
from bower.reporting import export_data, report_data
from bower.store import BowerError, Store


@pytest.fixture
def root(tmp_path):
    Store.initialize(tmp_path, "Acme", "")
    return tmp_path


def test_context_before_commissioning_and_snapshot_history(root, capsys):
    def cli(*args):
        assert main(["--project", str(root), *args]) == 0
        return json.loads(capsys.readouterr().out)["data"]

    assert cli("company", "show")["name"] == "Acme"
    cli("company", "set", "--industry", "Manufacturing", "--source", "Company overview")
    document = root / "operating-notes.txt"
    document.write_text("Private firm context: two plants")
    cli("company", "add-info", "footprint", "--file", str(document), "--source", "Operating notes")
    document.write_text("The original source file has changed")
    cli("stakeholder", "add", "morgan", "--name", "Morgan", "--role", "COO", "--source", "Org chart")
    cli(
        "stakeholder",
        "add-info",
        "morgan",
        "priorities",
        "--text",
        "Private sponsor background",
        "--source",
        "Introductory email",
        "--kind",
        "assumption",
    )
    dossier = cli("context", "show", "--stakeholder", "morgan", "--format", "json")
    assert dossier["company"]["information"][0]["text"] == "Private firm context: two plants"
    assert dossier["stakeholders"][0]["information"][0]["kind"] == "assumption"
    started = cli("brief", "start", "--stakeholder", "morgan")
    assert started["commissioner_snapshot"]["id"] == "morgan"
    assert started["company_snapshot"] == dossier["company"]
    with Store(root) as s:
        for q in brief.QUESTIONS:
            brief.answer(s, q["id"], "The sponsor's answer")
        brief.finish(s)
        workflow.issue_add(s, "ops", "Operations", None)
        workflow.hypothesis_add(
            s,
            "delays",
            "ops",
            statement="Handoffs may delay orders",
            topic="handoffs",
            test_question="Describe yesterday's handoff.",
            disconfirming_evidence="Upstream waits",
        )
        planned = workflow.interview_plan(s, "i1", "morgan", ["delays"], "Understand the process", 30)
        guide = guide_markdown(planned)
        assert "Private firm context: two plants" in guide
        assert "Private sponsor background" in guide
        assert "Introductory email" in guide and "[assumption]" in guide
        context.information(s, "company", "company", "footprint", "Three plants", "New notes", None, update=True)
        context.information(
            s, "stakeholder", "morgan", "priorities", "Revised priorities", "New email", None, update=True
        )
        assert s.get("interviews", "i1") == planned
        assert brief.get(s)["company_snapshot"] == dossier["company"]
        assert "Private firm context" not in json.dumps(report_data(s))
        assert "Private sponsor background" not in json.dumps(report_data(s))
        exported = export_data(s)
        assert len(exported["history"]["companies"]["company"]) == 3
        assert exported["records"]["companies"][0]["information"][0]["source"] == "New notes"
        assert len(s.history("stakeholders", "morgan")) == 3


def test_company_field_sources_and_attribute_merge(root):
    with Store(root) as s:
        context.company_set(s, "Overview", industry="Manufacturing", attributes={"sites": 2, "owner": "Family"})
        current = context.company_set(s, "Updated overview", size="About 400 staff", attributes={"sites": 3})
        assert current["industry"] == "Manufacturing"
        assert current["attributes"] == {"sites": 3, "owner": "Family"}
        assert current["field_sources"]["industry"] == "Overview"
        assert current["field_sources"]["attributes.owner"] == "Overview"
        assert current["field_sources"]["attributes.sites"] == "Updated overview"
        with pytest.raises(BowerError):
            context.company_set(s, "No changes")


def test_roster_import_and_context_output(root, capsys):
    roster = root / "people.json"
    roster.write_text(
        json.dumps(
            [
                {"id": "morgan", "name": "Morgan", "role": "COO"},
                {"id": "alex", "name": "Alex", "role": "Plant manager", "attributes": {"site": "North"}},
            ]
        )
    )
    assert main(["--project", str(root), "stakeholder", "import", "--file", str(roster), "--source", "Org chart"]) == 0
    capsys.readouterr()
    output = root / "context.md"
    assert main(["--project", str(root), "context", "show", "--output", str(output)]) == 0
    assert "Org chart" in output.read_text() and "North" in output.read_text()
    with Store(root) as s:
        assert len(s.list("stakeholders")) == 2
        assert not s.list("briefs")
        assert s.get("stakeholders", "alex")["import_path"] == str(roster)
        assert len(s.history("stakeholders", "morgan")) == 1


@pytest.mark.parametrize(
    "bad_row",
    [
        {"id": "valid", "name": "Repeated", "role": "COO"},
        {"id": "bad", "name": "Missing role"},
        {"id": "bad", "name": "Bad", "role": "COO", "email": None},
        {"id": 3, "name": "Bad", "role": "COO"},
        {"id": "bad", "name": "Bad", "role": "COO", "unknown": "field"},
    ],
)
def test_invalid_roster_never_partially_imported(root, bad_row, capsys):
    roster = root / "people.json"
    roster.write_text(json.dumps([{"id": "valid", "name": "Valid", "role": "COO"}, bad_row]))
    assert main(["--project", str(root), "stakeholder", "import", "--file", str(roster), "--source", "Chart"]) == 2
    with Store(root) as s:
        assert s.list("stakeholders") == []
        assert s.db.execute("SELECT count(*) FROM history").fetchone()[0] == 0


def test_legacy_person_information_remains_readable(root):
    old = {"id": "note", "text": "Prior information", "source": "Prior file", "kind": "fact"}
    with Store(root) as s:
        workflow.stakeholder_add(s, "alex", name="Alex", role="Manager", persona_information=[old])
        assert "Prior information" in context.markdown(context.dossier(s))
        context.information(s, "stakeholder", "alex", "note", "Corrected", "New file", None, update=True)
        assert s.get("stakeholders", "alex")["information"][0]["text"] == "Corrected"
        assert s.history("stakeholders", "alex")[0]["record"]["persona_information"] == [old]


def test_brief_rejects_ambiguous_commissioner(root, capsys):
    with Store(root) as s:
        workflow.stakeholder_add(s, "morgan", name="Morgan", role="COO")
    assert main(["--project", str(root), "brief", "start", "--stakeholder", "morgan", "--name", "Someone else"]) == 2
    with Store(root) as s:
        assert not s.list("briefs")
