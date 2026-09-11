"""Simulation plans and native Results registration; ep owns all inference."""

from __future__ import annotations

import json
import shutil
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import personas
from .artifacts import locations, reference, retain
from .edsl_bridge import action, edsl_module, local_load, question_signature, sha256, verify_artifacts
from .store import BowerError, Store, identifier, now, required


def prepare(
    store: Store,
    simulation_id: str,
    interview_id: str,
    persona_id: str,
    model: str,
    service: str | None = None,
    iterations: int = 1,
    local: bool = False,
    output: Path | None = None,
) -> dict:
    identifier(simulation_id)
    model = required(model, "Model")
    if service is not None:
        service = required(service, "Service")
    if not isinstance(iterations, int) or isinstance(iterations, bool) or iterations < 1:
        raise BowerError("invalid_input", "Iterations must be a positive integer.")
    interview = store.get("interviews", interview_id)
    survey = verify_artifacts(store, interview)
    persona = personas.verify(store, persona_id)
    if persona["stakeholder_id"] != interview["stakeholder_id"]:
        raise BowerError("persona_mismatch", "Use a persona built for this interview's stakeholder.")
    if any(s["id"] == simulation_id for s in store.list("simulations")):
        raise BowerError("already_exists", "Simulation IDs are immutable. Choose a new ID for another run.")
    base, retained = locations(store, "simulations", simulation_id, output)
    record = {
        "id": simulation_id,
        "output": str(base),
        "retained_path": str(retained),
        "interview_id": interview_id,
        "stakeholder_id": interview["stakeholder_id"],
        "persona_id": persona_id,
        "persona_binding": persona["binding"],
        "mode": "simulation",
        "status": "prepared",
        "model": model,
        "service": service,
        "iterations": iterations,
        "local": local,
        "survey": dict(survey["artifacts"]["survey.ep"]),
        "persona_artifact": dict(persona["artifact"]),
        "question_signature": survey["question_signature"],
        "prepared_at": now(),
        "responses": [],
    }
    edsl = edsl_module()
    base.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".prepare-", dir=base.parent) as temporary:
        staging = Path(temporary)
        try:
            original = local_load(edsl.AgentList, store.root / persona["artifact"]["path"])[0]
            record["binding"] = str(uuid4())
            agent = edsl.Agent(
                name=original.name,
                instruction=original.instruction,
                traits={
                    **original.traits,
                    "bower_simulation_id": simulation_id,
                    "bower_simulation_binding": record["binding"],
                },
            )
            with redirect_stdout(StringIO()):
                edsl.AgentList([agent]).git.save(
                    str(staging / "agents.ep"), message=f"Bind persona to simulation {simulation_id}"
                )
            local_load(edsl.AgentList, staging / "agents.ep")
        except Exception as exc:
            raise BowerError("edsl_build_failed", f"Could not prepare the simulation agent: {exc}") from exc
        record["agent_list"] = {
            "path": reference(store, base / "agents.ep"),
            "sha256": sha256(staging / "agents.ep"),
        }
        (staging / "manifest.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
        staging.rename(base)
    retain(base, retained)
    store.save("simulations", record, create=True)
    return {"simulation": record, "next_steps": handoff(store, simulation_id)}


def verify(store: Store, record: dict) -> None:
    for artifact in (record["survey"], record["agent_list"]):
        path = store.root / artifact["path"]
        if not path.is_file() or sha256(path) != artifact["sha256"]:
            raise BowerError("artifact_changed", f"Registered simulation input is missing or changed: {path}.")


def handoff(store: Store, simulation_id: str) -> list[dict]:
    record = store.get("simulations", simulation_id)
    verify(store, record)
    if record["status"] != "prepared":
        return []
    source = (
        Path(record["output"]) / "results.ep"
        if record.get("output") != record.get("retained_path")
        else (store.root / ".bower" / "simulations" / simulation_id / "incoming-results.ep")
    )
    argv = [
        "ep",
        "run",
        "--survey",
        str(store.root / record["survey"]["path"]),
        "--agent_list",
        str(store.root / record["agent_list"]["path"]),
        "--model",
        record["model"],
        "--n",
        str(record["iterations"]),
        "--output",
        str(source),
    ]
    if record["service"]:
        argv += ["--service", record["service"]]
    if record["local"]:
        argv += ["--local"]
    return [
        {
            **action(argv, "Run the registered survey against the synthetic persona through ep.", network=True),
            "spends_money": record["model"] != "test",
            "mode": "simulation",
        },
        action(
            [
                "bower",
                "--project",
                str(store.root),
                "simulation",
                "register-results",
                simulation_id,
                "--results",
                str(source),
            ],
            "Validate and register the simulated responses in .bower.",
        ),
    ]


def register_results(store: Store, simulation_id: str, source: Path) -> dict:
    record = store.get("simulations", simulation_id)
    verify(store, record)
    if record["status"] != "prepared":
        raise BowerError(
            "invalid_state", "This simulation already has registered results. Prepare a new run to repeat it."
        )
    source = source.resolve()
    if not source.is_file() or source.suffix != ".ep":
        raise BowerError("invalid_results", "Supply a native EDSL Results .ep file produced by ep run.")
    edsl = edsl_module()
    base = store.root / ".bower" / "simulations" / simulation_id
    destination = base / "results.ep"
    if destination.exists():
        raise BowerError("already_exists", "Registered simulation results will not be overwritten.")
    with TemporaryDirectory(prefix=".results-", dir=base) as temporary:
        copied = Path(temporary) / "results.ep"
        shutil.copyfile(source, copied)
        try:
            results = local_load(edsl.Results, copied)
            agent = local_load(edsl.AgentList, store.root / record["agent_list"]["path"])[0]
            if results.survey is None or question_signature(results.survey) != record["question_signature"]:
                raise BowerError(
                    "survey_mismatch", "Simulation results must use the registered survey's exact questions."
                )
            if len(results) != record["iterations"]:
                raise BowerError(
                    "invalid_results", f"Expected {record['iterations']} simulation rows; received {len(results)}."
                )
            expected = {q["name"] for q in record["question_signature"]}
            responses, seen, models = [], set(), []
            for row in results:
                iteration = row["iteration"]
                if row.agent.traits != agent.traits or row.agent.instruction != agent.instruction:
                    raise BowerError(
                        "persona_mismatch", "A returned row uses a different persona profile or instruction."
                    )
                model = row.model.to_dict()
                if model["model"] != record["model"] or (
                    record["service"] and model.get("inference_service") != record["service"]
                ):
                    raise BowerError(
                        "model_mismatch", "A returned row uses a different model or service than the simulation plan."
                    )
                if (
                    not isinstance(iteration, int)
                    or isinstance(iteration, bool)
                    or iteration not in range(record["iterations"])
                    or iteration in seen
                ):
                    raise BowerError(
                        "invalid_results",
                        "Simulation iterations must be unique and cover the requested range from zero.",
                    )
                seen.add(iteration)
                if set(row.answer) != expected or any(
                    not isinstance(v, str) or not v.strip() for v in row.answer.values()
                ):
                    raise BowerError(
                        "incomplete_results",
                        "Each simulation row must contain a nonempty text answer for every registered question.",
                    )
                responses.append({"iteration": iteration, "answers": dict(row.answer), "source": "simulation"})
                models.append(model)
        except BowerError:
            raise
        except Exception as exc:
            raise BowerError("invalid_results", f"Could not read native EDSL simulation Results: {exc}") from exc
        registration = {
            "path": str(destination.relative_to(store.root)),
            "sha256": sha256(copied),
            "source_path": str(source),
            "registered_at": now(),
            "row_count": len(responses),
            "models": models,
            "mode": "simulation",
        }
        copied.rename(destination)
    record.update(
        status="completed",
        completed_at=now(),
        responses=sorted(responses, key=lambda r: r["iteration"]),
        results_registration=registration,
    )
    store.save("simulations", record)
    return {"simulation_id": simulation_id, "registration": registration, "responses": record["responses"]}
