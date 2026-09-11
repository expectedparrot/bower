"""Persona provenance, simulation isolation, and the native EDSL boundary."""

import json
from uuid import uuid4

import pytest

from bower import brief, personas, simulations
from bower import edsl_bridge as bridge
from bower import workflow as w
from bower.cli import main
from bower.reporting import report_data, report_markdown
from bower.store import BowerError, Store

edsl = pytest.importorskip("edsl")


@pytest.fixture
def root(tmp_path, monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("Unexpected network execution during artifact operations")

    monkeypatch.setattr(edsl.Coop, "_send_server_request", no_network)
    Store.initialize(tmp_path, "Acme", "Reduce delays")
    with Store(tmp_path) as s:
        brief.start(s, "Morgan", "COO")
        for q in brief.QUESTIONS:
            brief.answer(s, q["id"], "Sponsor-only context")
        brief.finish(s)
        w.stakeholder_add(
            s,
            "alex",
            name="Alex",
            role="Plant manager",
            department="Operations",
            tenure="3 years",
            email="alex@example.com",
            notes="Reviews daily order logs",
            attributes={"site": "North"},
        )
        personas.information(s, "alex", "ownership", "Owns the shift schedule", "Role description", "fact")
        personas.information(
            s, "alex", "style", "Likely favors concrete examples", "Analyst working assumption", "assumption"
        )
        w.issue_add(s, "ops", "Operations", None)
        w.hypothesis_add(
            s,
            "handoff",
            "ops",
            statement="Sponsor-only hypothesis",
            topic="handoffs",
            test_question="Describe a recent handoff.",
            disconfirming_evidence="Upstream delay",
        )
        w.interview_plan(s, "i1", "alex", ["handoff"], "Locate delays", 30)
    return tmp_path


def prepare(root, *, mode="human", iterations=2):
    with Store(root) as s:
        bridge.build(s, "i1", mode)
        personas.build(s, "alex-v1", "alex")
        return simulations.prepare(s, "pilot", "i1", "alex-v1", "test", "test", iterations, True)


def results_fixture(root, path, change=None):
    with Store(root) as s:
        plan = s.get("simulations", "pilot")
    survey = bridge.local_load(edsl.Survey, root / plan["survey"]["path"])
    agent = bridge.local_load(edsl.AgentList, root / plan["agent_list"]["path"])[0]
    if change == "profile":
        agent.traits["background"]["role"] = "Finance lead"
    if change == "instruction":
        agent.instruction = "A different instruction"
    if change == "binding":
        agent.traits["bower_simulation_binding"] = str(uuid4())
    if change == "survey":
        survey = edsl.Survey(
            [
                edsl.QuestionFreeText(question_name=q.question_name, question_text="Different question")
                for q in survey.questions
            ]
        )
    rows = []
    for n in range(plan["iterations"]):
        answers = {q.question_name: f"Simulated answer {n} to {q.question_name}" for q in survey.questions}
        if change == "missing":
            answers.pop("q3")
        if change == "blank":
            answers["q3"] = None
        rows.append(
            edsl.Result(
                agent=agent,
                scenario=edsl.Scenario(),
                model=edsl.Model("test"),
                iteration=0 if change == "duplicate" else n,
                answer=answers,
                survey=survey,
            )
        )
    if change == "partial":
        rows.pop()
    edsl.Results(survey=survey, data=rows).git.save(str(path), message="Simulation return fixture")
    return path


def test_information_and_persona_versions(root):
    with Store(root) as s:
        original = personas.build(s, "alex-v1", "alex")
        agent = bridge.local_load(edsl.AgentList, root / original["artifact"]["path"])[0]
        assert "Sponsor-only" not in json.dumps(agent.to_dict())
        assert "alex@example.com" not in json.dumps(agent.to_dict())
        assert agent.traits["background"]["attributes"] == {"site": "North"}
        assert {i["kind"] for i in agent.traits["information"]} == {"fact", "assumption"}
        assert "Role description" in json.dumps(agent.to_dict())
        personas.information(
            s, "alex", "ownership", "Owns two shift schedules", "Updated role description", None, update=True
        )
        w.stakeholder_update(s, "alex", tenure="4 years")
        updated = personas.build(s, "alex-v2", "alex")
        assert updated["profile_snapshot"] != original["profile_snapshot"]
        assert s.get("personas", "alex-v1")["profile_snapshot"] == original["profile_snapshot"]
        assert bridge.sha256(root / original["artifact"]["path"]) == original["artifact"]["sha256"]
        assert len(s.history("stakeholders", "alex")) == 5
        with pytest.raises(BowerError, match="immutable"):
            personas.build(s, "alex-v1", "alex")


def test_simulation_preserves_human_workflow_and_labels_findings(root, tmp_path):
    plan = prepare(root)
    path = results_fixture(root, tmp_path / "returned.ep")
    with Store(root) as s:
        human_before = s.get("interviews", "i1")
        assert plan["simulation"]["survey"] == human_before["survey_registration"]["artifacts"]["survey.ep"]
        simulations.register_results(s, "pilot", path)
        assert s.get("interviews", "i1") == human_before
        w.evidence_add(
            s,
            "sim-claim",
            "handoff",
            "supports",
            "simulation",
            "Possible handoff problem",
            "Pilot results",
            question="q3",
            simulation="pilot",
            iteration=1,
        )
        w.hypothesis_assess(s, "handoff", "supported", "Expected under the modeled assumptions", ["sim-claim"])
        coverage = w.coverage(s)[0]
        assert coverage["stakeholders_heard"] == []
        assert coverage["completed_interviews"] == []
        assert coverage["completed_simulations"] == ["pilot"]
        assert coverage["evidence_counts"]["supports"] == 0
        assert coverage["simulation_evidence_counts"]["supports"] == 1
        assert coverage["data_sources"] == []
        report = report_markdown(report_data(s))
        assert "Assessment basis: simulation" in report
        assert "### Simulation findings" in report
        assert "Possible handoff problem" in report
        bridge.register(s, "i1", str(uuid4()))
        with pytest.raises(BowerError):
            bridge.register_results(s, "i1", path)
        assert s.get("interviews", "i1")["responses"] == {}
        with pytest.raises(BowerError):
            simulations.register_results(s, "pilot", path)


def test_simulation_only_build_without_email(root, tmp_path):
    with Store(root) as s:
        w.stakeholder_update(s, "alex", email="")
    prepare(root, mode="simulation")
    path = results_fixture(root, tmp_path / "returned.ep")
    with Store(root) as s:
        manifest = s.get("interviews", "i1")["survey_registration"]
        assert set(manifest["artifacts"]) == {"survey.ep"}
        assert not (root / ".bower/interviews/i1/agents.ep").exists()
        assert simulations.handoff(s, "pilot")[0]["argv"][:2] == ["ep", "run"]
        assert w.status(s)["pending_interviews"] == []
        assert w.status(s)["pending_simulations"] == ["pilot"]
        with pytest.raises(BowerError, match="simulation"):
            bridge.register(s, "i1", str(uuid4()))
        simulations.register_results(s, "pilot", path)
        assert w.coverage(s)[0]["planned_interviews"] == []
        assert w.next_steps(s)["next_steps"][0]["command"] == "bower report"


@pytest.mark.parametrize(
    "change", ["profile", "instruction", "binding", "survey", "missing", "blank", "duplicate", "partial"]
)
def test_invalid_simulation_results_leave_state_unchanged(root, tmp_path, change):
    prepare(root)
    source = results_fixture(root, tmp_path / "bad.ep", change)
    with Store(root) as s:
        with pytest.raises(BowerError):
            simulations.register_results(s, "pilot", source)
        assert s.get("simulations", "pilot")["status"] == "prepared"
        assert not (root / ".bower/simulations/pilot/results.ep").exists()


def test_prepared_runs_bind_results_and_reject_wrong_models(root, tmp_path):
    prepare(root)
    source = results_fixture(root, tmp_path / "returned.ep")
    with Store(root) as s:
        simulations.prepare(s, "repeat", "i1", "alex-v1", "test", "test", 2, True)
        with pytest.raises(BowerError, match="persona"):
            simulations.register_results(s, "repeat", source)
        plan = s.get("simulations", "pilot")
        plan["model"] = "different-model"
        s.save("simulations", plan)
        with pytest.raises(BowerError, match="model"):
            simulations.register_results(s, "pilot", source)


def test_prepare_wrong_stakeholder_and_tampered_inputs(root):
    prepare(root)
    with Store(root) as s:
        w.stakeholder_add(s, "pat", name="Pat", role="Finance lead")
        personas.build(s, "pat-v1", "pat")
        with pytest.raises(BowerError, match="stakeholder"):
            simulations.prepare(s, "wrong", "i1", "pat-v1", "test")
        with pytest.raises(BowerError, match="positive"):
            simulations.prepare(s, "zero", "i1", "alex-v1", "test", iterations=0)
        artifact = root / s.get("simulations", "pilot")["agent_list"]["path"]
        artifact.write_bytes(b"tampered")
        with pytest.raises(BowerError, match="changed"):
            simulations.handoff(s, "pilot")


def test_cli_information_file_and_simulation_handoff(root, tmp_path, capsys):
    def cli(*args):
        assert main(["--project", str(root), *args]) == 0
        return json.loads(capsys.readouterr().out)["data"]

    info = tmp_path / "context.txt"
    info.write_text("Recently introduced an overnight escalation process.")
    cli("stakeholder", "add-info", "alex", "recent-change", "--file", str(info), "--source", "Operations update")
    cli("stakeholder", "update-info", "alex", "style", "--text", "Prefers short examples", "--kind", "assumption")
    cli("persona", "build", "alex-v1", "--stakeholder", "alex", "--output", str(tmp_path / "persona"))
    cli("interview", "build", "i1", "--mode", "simulation", "--output", str(tmp_path / "survey"))
    cli(
        "simulation",
        "prepare",
        "pilot",
        "--interview",
        "i1",
        "--persona",
        "alex-v1",
        "--model",
        "test",
        "--n",
        "2",
        "--local",
        "--output",
        str(tmp_path / "simulation"),
    )
    handoff = cli("simulation", "handoff", "pilot")
    assert handoff[0]["argv"][:2] == ["ep", "run"]
    assert "--local" in handoff[0]["argv"]
    source = results_fixture(root, tmp_path / "returned.ep")
    result = cli("simulation", "register-results", "pilot", "--results", str(source))
    assert result["registration"]["mode"] == "simulation"
    assert len(cli("simulation", "list")) == 1


def test_real_ep_run_with_local_test_model(root, monkeypatch, capsys):
    from click.testing import CliRunner
    from edsl.__main__ import app
    from edsl.config import CONFIG
    from edsl.object_store.store import ObjectStore

    # The external EP executor gets an offline configuration; Bower still only builds/imports.
    monkeypatch.setattr(ObjectStore, "default_root", staticmethod(lambda: root / "local-objects"))
    monkeypatch.setattr(CONFIG, "EDSL_DATABASE_PATH", f"sqlite:///{root / 'test-cache.db'}")
    monkeypatch.setattr(CONFIG, "EDSL_SESSION_CACHE", edsl.Cache(data={}), raising=False)
    monkeypatch.setattr(
        edsl.Coop, "edsl_settings", property(lambda self: {"remote_caching": False, "remote_inference": False})
    )
    monkeypatch.chdir(root)

    def cli(*args):
        assert main(["--project", str(root), *args]) == 0
        return json.loads(capsys.readouterr().out)["data"]

    cli("interview", "build", "i1", "--mode", "simulation", "--output", "artifacts/survey")
    cli("persona", "build", "alex-v1", "--stakeholder", "alex", "--output", "artifacts/persona")
    cli(
        "simulation",
        "prepare",
        "pilot",
        "--interview",
        "i1",
        "--persona",
        "alex-v1",
        "--model",
        "test",
        "--service",
        "test",
        "--n",
        "2",
        "--local",
        "--output",
        "artifacts/pilot",
    )
    # Execute the paths directly, without consulting Bower's handoff helper.
    result = CliRunner().invoke(
        app,
        [
            "run",
            "--survey",
            "artifacts/survey/survey.ep",
            "--agent_list",
            "artifacts/pilot/agents.ep",
            "--model",
            "test",
            "--service",
            "test",
            "--n",
            "2",
            "--local",
            "--output",
            "artifacts/pilot/results.ep",
        ],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    imported = cli("simulation", "register-results", "pilot", "--results", "artifacts/pilot/results.ep")
    assert len(imported["responses"]) == 2
    assert imported["registration"]["models"][0]["model"] == "test"
    assert (root / ".bower/simulations/pilot/results.ep").read_bytes() == (
        root / "artifacts/pilot/results.ep"
    ).read_bytes()


def test_persona_explicit_company_knowledge_and_frozen_sources(root):
    from bower import context

    with Store(root) as s:
        context.information(s, "company", "company", "footprint", "Two plants", "Overview", "fact")
        context.information(s, "company", "company", "restricted", "Sponsor-only company plan", "Sponsor", "assumption")
        ordinary = personas.build(s, "default", "alex")
        assert "company_context" not in ordinary["profile_snapshot"]
        selected = personas.build(s, "informed", "alex", company_info=["footprint"])
        agent = bridge.local_load(edsl.AgentList, root / selected["artifact"]["path"])[0]
        assert agent.traits["company_context"]["information"][0]["source"] == "Overview"
        assert "Sponsor-only company plan" not in json.dumps(agent.to_dict())
        context.information(s, "company", "company", "footprint", "Three plants", "New overview", None, update=True)
        assert s.get("personas", "informed")["profile_snapshot"] == selected["profile_snapshot"]
        with pytest.raises(BowerError, match="Unknown company information"):
            personas.build(s, "invalid", "alex", company_info=["missing"])
        assert not (root / ".bower/personas/invalid").exists()
