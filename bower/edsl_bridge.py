"""Build and register local EDSL artifacts; execution and delivery belong to ep."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
import shutil
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from .artifacts import locations, reference, retain
from .store import BowerError, Store, now, required


def edsl_module():
    try:
        import edsl
    except ImportError as exc:
        raise BowerError(
            "edsl_required", "Survey building and result registration require EDSL: install bower[edsl]."
        ) from exc
    return edsl


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def email_address(value: str) -> str:
    value = required(value, "Stakeholder email")
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
        raise BowerError("invalid_email", "Record a valid stakeholder email before building the survey.")
    return value


def local_load(cls, path: Path):
    # HEAD would allow EDSL's automatic Coop sync. Pin the local commit instead.
    with redirect_stdout(StringIO()):
        return cls.git.load(str(path), ref="HEAD^{commit}")


def question_signature(survey) -> list[dict]:
    return [{"name": q.question_name, "text": q.question_text, "type": q.question_type} for q in survey.questions]


def build(store: Store, interview_id: str, mode: str = "human", output: Path | None = None) -> dict:
    record = store.get("interviews", interview_id)
    if record["status"] != "planned":
        raise BowerError(
            "invalid_state", "Build a planned interview after reviewing its questions. A built survey is frozen."
        )
    if mode not in ("human", "simulation"):
        raise BowerError("invalid_input", "Build mode must be human or simulation.")
    person = store.get("stakeholders", record["stakeholder_id"])
    email = email_address(person.get("email", "")) if mode == "human" else None
    edsl = edsl_module()
    survey = edsl.Survey(
        [edsl.QuestionFreeText(question_name=q["id"], question_text=q["text"]) for q in record["questions"]],
        name=f"Bower interview {interview_id}",
    )
    binding = str(uuid4())
    # Only routing identifiers go into the roster, never private preparation or hypotheses.
    traits = {
        "email": email,
        "bower_interview_id": interview_id,
        "bower_stakeholder_id": record["stakeholder_id"],
        "bower_binding": binding,
    }
    agents = edsl.AgentList([edsl.Agent(name=record["stakeholder_id"], traits=traits)]) if mode == "human" else None
    target, retained = locations(store, "interviews", interview_id, output)
    base = target.parent
    base.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".build-", dir=base) as temporary:
        staging = Path(temporary)
        try:
            with redirect_stdout(StringIO()):
                survey.git.save(str(staging / "survey.ep"), message=f"Build Bower interview {interview_id}")
                if agents is not None:
                    agents.git.save(str(staging / "agents.ep"), message="Build targeted human survey roster")
            loaded = local_load(edsl.Survey, staging / "survey.ep")
            if agents is not None:
                local_load(edsl.AgentList, staging / "agents.ep")
        except Exception as exc:
            raise BowerError("edsl_build_failed", f"Could not save and verify native EDSL artifacts: {exc}") from exc
        files = ["survey.ep"]
        if mode == "human":
            (staging / "delivery-map.json").write_text(json.dumps({"email": {"col_name": "email"}}, indent=2) + "\n")
            files += ["agents.ep", "delivery-map.json"]
        manifest = {
            "schema_version": 1,
            "output": str(target),
            "retained_path": str(retained),
            "mode": mode,
            "interview_id": interview_id,
            "stakeholder_id": record["stakeholder_id"],
            "email": email,
            "binding": binding,
            "built_at": now(),
            "question_signature": question_signature(loaded),
            "artifacts": {
                filename: {
                    "path": reference(store, target / filename),
                    "sha256": sha256(staging / filename),
                }
                for filename in files
            },
        }
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        staging.rename(target)
    retain(target, retained)
    record.update(status="built", survey_registration=manifest)
    store.save("interviews", record)
    return {"registration": manifest, "next_steps": handoff(store, interview_id)}


def verify_artifacts(store: Store, record: dict) -> dict:
    manifest = record.get("survey_registration")
    if not manifest:
        raise BowerError(
            "build_required", "Build and register a survey with `bower interview build ID --output DIRECTORY` first."
        )
    for artifact in manifest["artifacts"].values():
        path = store.root / artifact["path"]
        if not path.is_file() or sha256(path) != artifact["sha256"]:
            raise BowerError("artifact_changed", f"Registered artifact is missing or changed: {path}.")
    return manifest


def action(argv: list[str], reason: str, *, network: bool = False, sends_email: bool = False) -> dict:
    return {
        "argv": argv,
        "command": shlex.join(argv),
        "reason": reason,
        "requires_network": network,
        "sends_email": sends_email,
    }


def handoff(store: Store, interview_id: str) -> list[dict]:
    record = store.get("interviews", interview_id)
    manifest = verify_artifacts(store, record)
    base = store.root / Path(manifest["artifacts"]["survey.ep"]["path"]).parent
    results_path = base / (
        "incoming-results.ep" if base == store.root / ".bower" / "interviews" / interview_id else "results.ep"
    )
    if manifest.get("mode") == "simulation":
        return [
            action(
                ["bower", "simulation", "prepare", "--help"],
                "Prepare a simulation using this survey and a registered stakeholder persona.",
            )
        ]
    if record["status"] == "built":
        return [
            action(
                [
                    "ep",
                    "humanize",
                    "create",
                    "--survey",
                    str(base / "survey.ep"),
                    "--agent_list",
                    str(base / "agents.ep"),
                    "--delivery_map",
                    str(base / "delivery-map.json"),
                    "--name",
                    f"Bower interview {interview_id}",
                    "--survey_visibility",
                    "private",
                    "--agent_list_visibility",
                    "private",
                ],
                f"Create the reviewed human survey with a roster for {manifest['email']}.",
                network=True,
            ),
            action(
                [
                    "bower",
                    "--project",
                    str(store.root),
                    "interview",
                    "register",
                    interview_id,
                    "--human-survey",
                    "HUMAN_SURVEY_UUID",
                ],
                "Register the human survey UUID returned by ep.",
            ),
        ]
    if record["status"] == "published":
        uuid = record["human_survey_uuid"]
        return [
            action(
                [
                    "ep",
                    "humanize",
                    "deliveries",
                    "create",
                    uuid,
                    "--name",
                    f"Invite {interview_id}",
                    "--respondent-email-template",
                    "respondent_invitation",
                ],
                f"Deliver the invitation to {manifest['email']} through ep; run once per intended invitation.",
                network=True,
                sends_email=True,
            ),
            action(
                ["ep", "humanize", "responses", uuid, "--output", str(results_path)],
                "After the stakeholder responds, retrieve native EDSL Results.",
                network=True,
            ),
            action(
                [
                    "bower",
                    "--project",
                    str(store.root),
                    "interview",
                    "register-results",
                    interview_id,
                    "--results",
                    str(results_path),
                ],
                "Validate and retain the results in .bower.",
            ),
        ]
    if record["status"] == "received":
        return [
            action(
                [
                    "bower",
                    "--project",
                    str(store.root),
                    "interview",
                    "finish",
                    interview_id,
                    "--summary",
                    "INTERVIEW_DEBRIEF",
                ],
                "Review the registered answers and record an analyst debrief.",
            )
        ]
    return []


def register(store: Store, interview_id: str, human_survey: str) -> dict:
    record = store.get("interviews", interview_id)
    manifest = verify_artifacts(store, record)
    if manifest.get("mode") == "simulation":
        raise BowerError(
            "invalid_state", "This survey was built for simulation; prepare a simulation instead of human delivery."
        )
    if record["status"] != "built":
        raise BowerError("invalid_state", "Only a built survey can be registered as published.")
    try:
        uuid = str(UUID(human_survey))
    except ValueError as exc:
        raise BowerError("invalid_uuid", "Use the human survey UUID returned by ep humanize create.") from exc
    if any(i.get("human_survey_uuid") == uuid for i in store.list("interviews")):
        raise BowerError("already_exists", "That human survey is already registered to an interview.")
    record.update(status="published", human_survey_uuid=uuid, published_at=now())
    store.save("interviews", record)
    return {"interview_id": interview_id, "human_survey_uuid": uuid, "next_steps": handoff(store, interview_id)}


def register_results(store: Store, interview_id: str, source: Path) -> dict:
    record = store.get("interviews", interview_id)
    manifest = verify_artifacts(store, record)
    if record["status"] != "published":
        raise BowerError("invalid_state", "Register the published human survey before registering its results.")
    source = source.resolve()
    if not source.is_file() or source.suffix != ".ep":
        raise BowerError("invalid_results", "Supply a native EDSL Results .ep file retrieved through ep.")
    edsl = edsl_module()
    base = store.root / ".bower" / "interviews" / interview_id
    destination = base / "results.ep"
    if destination.exists():
        raise BowerError(
            "already_exists", "Registered results already exist; original responses will not be overwritten."
        )
    with TemporaryDirectory(prefix=".results-", dir=base) as temporary:
        copied = Path(temporary) / "results.ep"
        shutil.copyfile(source, copied)
        try:
            results = local_load(edsl.Results, copied)
            if len(results) != 1:
                raise BowerError(
                    "invalid_results",
                    "Expected exactly one stakeholder response; empty or multiple-response packages are not accepted.",
                )
            if results.survey is None or question_signature(results.survey) != manifest["question_signature"]:
                raise BowerError(
                    "survey_mismatch", "The results do not contain the registered survey's exact questions."
                )
            row = results[0]
            traits = row.agent.traits
            expected_traits = {
                "bower_binding": manifest["binding"],
                "bower_interview_id": interview_id,
                "bower_stakeholder_id": record["stakeholder_id"],
            }
            if any(traits.get(key) != value for key, value in expected_traits.items()):
                raise BowerError(
                    "respondent_mismatch", "The response does not match this survey's registered email roster."
                )
            if str(traits.get("email", "")).casefold() != manifest["email"].casefold():
                raise BowerError("respondent_mismatch", "The response email differs from the registered target.")
            expected_questions = {q["id"] for q in record["questions"]}
            if set(row.answer) != expected_questions:
                raise BowerError("invalid_results", "Answers must match all registered question IDs exactly.")
            invalid = [qid for qid, answer in row.answer.items() if not isinstance(answer, str) or not answer.strip()]
            if invalid:
                raise BowerError(
                    "incomplete_results", f"Missing or invalid text answers: {', '.join(sorted(invalid))}."
                )
            responses = {
                qid: {"text": answer, "status": "answered", "at": now(), "source": "edsl_results"}
                for qid, answer in row.answer.items()
            }
        except BowerError:
            raise
        except Exception as exc:
            raise BowerError("invalid_results", f"Could not read native EDSL Results: {exc}") from exc
        registration = {
            "path": str(destination.relative_to(store.root)),
            "sha256": sha256(copied),
            "source_path": str(source),
            "human_survey_uuid": record["human_survey_uuid"],
            "response_id": row.agent.name,
            "registered_at": now(),
            "answer_count": len(responses),
        }
        copied.rename(destination)
    record.update(status="received", responses=responses, results_registration=registration)
    store.save("interviews", record)
    return {"interview_id": interview_id, "registration": registration, "next_steps": handoff(store, interview_id)}
