"""Native EDSL round trips without inference, hosting, or email delivery."""

import json
from uuid import uuid4

import pytest

from bower import brief
from bower import edsl_bridge as bridge
from bower import workflow as w
from bower.cli import main
from bower.store import BowerError, Store

edsl = pytest.importorskip("edsl")


@pytest.fixture
def root(tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("Bower crossed the EDSL execution boundary")

    monkeypatch.setattr(edsl.Coop, "_send_server_request", no_network)
    monkeypatch.setattr(edsl.Survey, "run", no_network)
    monkeypatch.setattr(edsl.Survey, "humanize", no_network)
    Store.initialize(tmp_path, "Acme", "Reduce delays")
    with Store(tmp_path) as s:
        brief.start(s, "Morgan", "COO")
        for q in brief.QUESTIONS:
            brief.answer(s, q["id"], f"Private sponsor {q['id']}")
        brief.finish(s)
        w.stakeholder_add(
            s,
            "alex",
            name="Alex",
            role="Plant manager",
            email="alex@example.com",
            incentives="Private incentive",
            sensitivities="Private sensitivity",
            attributes={"salary": 100},
        )
        w.issue_add(s, "ops", "Operations", None)
        w.hypothesis_add(
            s,
            "handoff",
            "ops",
            statement="Private hypothesis statement",
            topic="shift handoffs",
            test_question="Describe the latest shift change.",
            disconfirming_evidence="Upstream waiting",
        )
        w.interview_plan(s, "i1", "alex", ["handoff"], "Find causes of delay", 30)
    return tmp_path


def build_and_register(root):
    with Store(root) as s:
        result = bridge.build(s, "i1")
        bridge.register(s, "i1", str(uuid4()))
    return result


def save_results(root, path, *, change=None):
    base = root / ".bower" / "interviews" / "i1"
    survey = bridge.local_load(edsl.Survey, base / "survey.ep")
    agent = bridge.local_load(edsl.AgentList, base / "agents.ep")[0]
    answers = {name: f"Actual response to {name}" for name in survey.question_names}
    if change == "survey":
        survey = edsl.Survey(
            [
                edsl.QuestionFreeText(question_name=name, question_text="Unrelated survey question")
                for name in survey.question_names
            ]
        )
    if change in ("email", "bower_binding", "bower_stakeholder_id"):
        agent.traits[change] = "wrong@example.com"
    if change == "missing":
        answers.pop("q3")
    if change == "blank":
        answers["q3"] = " "
    if change == "null":
        answers["q3"] = None
    if change == "extra":
        answers["unexpected"] = "Unexpected answer"
    row = edsl.Result(
        agent=agent, scenario=edsl.Scenario(), model=edsl.Model("test"), iteration=0, answer=answers, survey=survey
    )
    rows = [] if change == "empty" else [row, row] if change == "multiple" else [row]
    edsl.Results(survey=survey, data=rows).git.save(str(path), message="Local test responses")
    return path


def test_build_register_results_debrief_and_evidence(root, tmp_path):
    build_and_register(root)
    incoming = save_results(root, tmp_path / "returned.ep")
    original = incoming.read_bytes()
    with Store(root) as s:
        result = bridge.register_results(s, "i1", incoming)
        assert result["registration"]["answer_count"] == 7
        record = s.get("interviews", "i1")
        assert record["status"] == "received"
        assert (root / record["results_registration"]["path"]).read_bytes() == original
        assert record["responses"]["q3"]["source"] == "edsl_results"
        assert any("finish" in a["argv"] for a in w.next_steps(s)["next_steps"])
        w.interview_finish(s, "i1", "Handoff ownership needs checking", "", "")
        w.evidence_add(s, "e1", "handoff", "supports", "interview", "Claim", "Registered EDSL result q3", "i1", "q3")
        assert s.get("evidence", "e1")["response_snapshot"]["text"] == "Actual response to q3"
        assert w.coverage(s)[0]["completed_interviews"] == ["i1"]
        with pytest.raises(BowerError):
            bridge.register_results(s, "i1", incoming)
        assert (root / record["results_registration"]["path"]).read_bytes() == original


def test_build_keeps_private_context_local_and_has_email_handoff(root):
    with Store(root) as s:
        result = bridge.build(s, "i1")
        base = root / ".bower" / "interviews" / "i1"
        survey = bridge.local_load(edsl.Survey, base / "survey.ep")
        roster = bridge.local_load(edsl.AgentList, base / "agents.ep")
        public = json.dumps(survey.to_dict()) + json.dumps(roster.to_dict())
        assert "Private" not in public
        assert "salary" not in public
        assert roster[0].traits["email"] == "alex@example.com"
        assert survey.question_names == [f"q{i}" for i in range(1, 8)]
        assert result["registration"]["artifacts"]["survey.ep"]["sha256"] == bridge.sha256(base / "survey.ep")
        assert json.loads((base / "delivery-map.json").read_text()) == {"email": {"col_name": "email"}}
        assert result["next_steps"][0]["argv"][:3] == ["ep", "humanize", "create"]
        with pytest.raises(BowerError, match="frozen"):
            w.interview_question(s, "i1", "q1", "Changed after build", None)
        bridge.register(s, "i1", str(uuid4()))
        delivery = bridge.handoff(s, "i1")[0]
        assert delivery["sends_email"] is True
        assert delivery["argv"][:4] == ["ep", "humanize", "deliveries", "create"]
        assert all(not step.get("sends_email") for step in w.next_steps(s)["next_steps"])


@pytest.mark.parametrize(
    "change",
    [
        "survey",
        "email",
        "bower_binding",
        "bower_stakeholder_id",
        "missing",
        "blank",
        "null",
        "extra",
        "empty",
        "multiple",
    ],
)
def test_results_reject_wrong_or_incomplete_packages(root, tmp_path, change):
    build_and_register(root)
    incoming = save_results(root, tmp_path / "invalid.ep", change=change)
    with Store(root) as s:
        with pytest.raises(BowerError):
            bridge.register_results(s, "i1", incoming)
        assert s.get("interviews", "i1")["status"] == "published"
        assert s.get("interviews", "i1")["responses"] == {}
        assert not (root / ".bower" / "interviews" / "i1" / "results.ep").exists()


def test_build_requires_email_and_import_requires_registration(root, tmp_path):
    with Store(root) as s:
        w.stakeholder_update(s, "alex", email="")
        with pytest.raises(BowerError, match="email"):
            bridge.build(s, "i1")
        w.stakeholder_update(s, "alex", email="alex@example.com")
        bridge.build(s, "i1")
        with pytest.raises(BowerError, match="published"):
            bridge.register_results(s, "i1", tmp_path / "missing.ep")
        with pytest.raises(BowerError, match="UUID"):
            bridge.register(s, "i1", "not-a-uuid")


def test_tampered_registered_survey_is_rejected(root):
    build_and_register(root)
    path = root / ".bower" / "interviews" / "i1" / "survey.ep"
    path.write_bytes(b"changed")
    with Store(root) as s:
        with pytest.raises(BowerError, match="changed"):
            bridge.handoff(s, "i1")


def test_cli_roundtrip(root, tmp_path, capsys):
    def cli(*args):
        assert main(["--project", str(root), "interview", *args]) == 0
        return json.loads(capsys.readouterr().out)["data"]

    cli("build", "i1", "--output", str(tmp_path / "artifacts" / "interview"))
    assert cli("handoff", "i1")[0]["argv"][0] == "ep"
    cli("register", "i1", "--human-survey", str(uuid4()))
    path = save_results(root, tmp_path / "returned.ep")
    cli("register-results", "i1", "--results", str(path))
    assert cli("show", "i1")["status"] == "received"


@pytest.mark.parametrize(
    "args",
    [
        ["interview", "build", "i1"],
        ["persona", "build", "alex-v1", "--stakeholder", "alex"],
        ["simulation", "prepare", "pilot", "--interview", "i1", "--persona", "alex-v1", "--model", "test"],
    ],
)
def test_cli_requires_explicit_artifact_output(root, args, capsys):
    assert main(["--project", str(root), *args]) == 2
    assert "--output" in capsys.readouterr().err
    with Store(root) as s:
        assert s.get("interviews", "i1")["status"] == "planned"
        assert s.list("personas") == []
        assert s.list("simulations") == []


def test_output_paths_are_relative_to_caller_and_retained(root, monkeypatch, capsys):
    caller = root / "caller directory"
    caller.mkdir()
    monkeypatch.chdir(caller)
    assert main(["--project", str(root), "interview", "build", "i1", "--output", "alex package"]) == 0
    result = json.loads(capsys.readouterr().out)["data"]
    output = caller / "alex package"
    assert result["registration"]["output"] == str(output)
    for name in ("survey.ep", "agents.ep", "delivery-map.json", "manifest.json"):
        assert (output / name).read_bytes() == (root / ".bower/interviews/i1" / name).read_bytes()
    command = result["next_steps"][0]
    assert command["argv"][command["argv"].index("--survey") + 1] == str(output / "survey.ep")
    assert command["argv"][command["argv"].index("--agent_list") + 1] == str(output / "agents.ep")
    with Store(root) as s:
        bridge.register(s, "i1", str(uuid4()))
        steps = bridge.handoff(s, "i1")
        assert steps[1]["argv"][-1] == str(output / "results.ep")
        source = save_results(root, output / "results.ep")
        bridge.register_results(s, "i1", source)
        assert source.read_bytes() == (root / ".bower/interviews/i1/results.ep").read_bytes()


def test_existing_output_is_preserved_without_registering(root):
    output = root / "existing"
    output.mkdir()
    (output / "survey.ep").write_bytes(b"Keep this file")
    with Store(root) as s:
        with pytest.raises(BowerError, match="already exist"):
            bridge.build(s, "i1", output=output)
        assert s.get("interviews", "i1")["status"] == "planned"
    assert (output / "survey.ep").read_bytes() == b"Keep this file"
    assert not (root / ".bower/interviews/i1").exists()


def test_external_output_edit_rejected_even_with_retained_copy(root):
    output = root / "exported"
    with Store(root) as s:
        bridge.build(s, "i1", output=output)
        (output / "survey.ep").write_bytes(b"Changed external survey")
        with pytest.raises(BowerError, match="changed"):
            bridge.register(s, "i1", str(uuid4()))
        assert s.get("interviews", "i1")["status"] == "built"
