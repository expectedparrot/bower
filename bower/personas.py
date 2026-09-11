"""Sourced stakeholder information and immutable, reusable EDSL personas."""

from __future__ import annotations

import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import context
from .artifacts import locations, reference, retain
from .edsl_bridge import edsl_module, local_load, sha256
from .store import BowerError, Store, identifier, now

PROFILE_FIELDS = ("name", "role", "department", "tenure", "incentives", "sensitivities", "notes", "attributes")
INSTRUCTION = (
    "You are a synthetic representation of the stakeholder described in your traits. "
    "Answer interview questions naturally from that person's perspective. "
    "Use the recorded background and information; distinguish sourced facts from modeling assumptions. "
    "When the profile does not establish a fact, acknowledge the uncertainty rather than inventing "
    "events, figures, quotations, or access to business records. Your responses are simulated."
)


def information(
    store: Store,
    stakeholder: str,
    info_id: str,
    text: str | None,
    source: str | None,
    kind: str | None,
    *,
    update: bool = False,
) -> dict:
    return context.information(store, "stakeholder", stakeholder, info_id, text, source, kind, update=update)


def profile_for(person: dict) -> dict:
    return {
        "background": {key: person[key] for key in PROFILE_FIELDS if person.get(key)},
        "information": context.person_information(person),
    }


def build(
    store: Store, persona_id: str, stakeholder: str, output: Path | None = None, company_info: list[str] | None = None
) -> dict:
    identifier(persona_id)
    person = store.get("stakeholders", stakeholder)
    if any(p["id"] == persona_id for p in store.list("personas")):
        raise BowerError("already_exists", "Persona IDs are immutable versions. Choose a new ID for a new snapshot.")
    profile = profile_for(person)
    if company_info:
        firm = context.company(store)
        available = {item["id"]: item for item in firm.get("information", [])}
        missing = set(company_info) - available.keys()
        if missing:
            raise BowerError("not_found", f"Unknown company information: {', '.join(sorted(missing))}.")
        profile["company_context"] = {
            "name": firm["name"],
            "information": [available[key] for key in dict.fromkeys(company_info)],
        }
    edsl = edsl_module()
    binding = str(uuid4())
    traits = {
        "bower_persona_id": persona_id,
        "bower_persona_binding": binding,
        "bower_stakeholder_id": stakeholder,
        "bower_response_mode": "simulation",
        **profile,
    }
    agent = edsl.Agent(name=persona_id, traits=traits, instruction=INSTRUCTION)
    target, retained = locations(store, "personas", persona_id, output)
    base = target.parent
    base.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".build-", dir=base) as temporary:
        staging = Path(temporary)
        try:
            with redirect_stdout(StringIO()):
                edsl.AgentList([agent]).git.save(
                    str(staging / "agents.ep"), message=f"Build Bower persona {persona_id}"
                )
            local_load(edsl.AgentList, staging / "agents.ep")
        except Exception as exc:
            raise BowerError("edsl_build_failed", f"Could not build the native EDSL persona: {exc}") from exc
        record = {
            "id": persona_id,
            "output": str(target),
            "retained_path": str(retained),
            "stakeholder_id": stakeholder,
            "binding": binding,
            "profile_snapshot": profile,
            "instruction": INSTRUCTION,
            "built_at": now(),
            "artifact": {
                "path": reference(store, target / "agents.ep"),
                "sha256": sha256(staging / "agents.ep"),
            },
        }
        (staging / "manifest.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
        staging.rename(target)
    retain(target, retained)
    return store.save("personas", record, create=True)


def verify(store: Store, persona_id: str) -> dict:
    record = store.get("personas", persona_id)
    path = store.root / record["artifact"]["path"]
    if not path.is_file() or sha256(path) != record["artifact"]["sha256"]:
        raise BowerError("artifact_changed", f"Registered persona artifact is missing or changed: {path}.")
    return record
