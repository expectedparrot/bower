"""Firm background, sourced knowledge, and private preparation dossiers."""

from __future__ import annotations

import json
from pathlib import Path

from .store import BowerError, Store, identifier, now, required

COMPANY_FIELDS = ("description", "industry", "business_model", "headquarters", "size", "website")
PERSON_FIELDS = ("name", "role", "department", "tenure", "email", "incentives", "sensitivities", "notes")


def company(store: Store) -> dict:
    records = store.list("companies")
    return (
        records[0]
        if records
        else {"id": "company", "name": store.get("project", "project")["company"], "information": []}
    )


def save_company(store: Store, record: dict) -> dict:
    return store.save("companies", record, create=not store.list("companies"))


def company_set(store: Store, source: str, **fields) -> dict:
    source = required(source, "Source")
    changed = {k: v for k, v in fields.items() if v is not None}
    if not changed:
        raise BowerError("invalid_input", "Supply at least one company detail to set.")
    record = company(store)
    for key, value in changed.items():
        if key not in (*COMPANY_FIELDS, "attributes"):
            raise BowerError("invalid_input", f"Unknown company field: {key}.")
        if key == "attributes":
            if not isinstance(value, dict):
                raise BowerError("invalid_input", "Attributes must be a JSON object.")
            record[key] = {**record.get(key, {}), **value}
            for attribute in value:
                record.setdefault("field_sources", {})[f"attributes.{attribute}"] = source
        else:
            record[key] = required(value, key.replace("_", " ").title())
            record.setdefault("field_sources", {})[key] = source
    return save_company(store, record)


def information(
    store: Store,
    owner: str,
    record_id: str,
    info_id: str,
    text: str | None,
    source: str | None,
    kind: str | None,
    *,
    update: bool = False,
) -> dict:
    is_company = owner == "company"
    record = company(store) if is_company else store.get("stakeholders", record_id)
    # Promote the old persona-only field on write; history retains the original record.
    if "information" not in record:
        record["information"] = record.pop("persona_information", [])
    items = record["information"]
    identifier(info_id)
    existing = next((item for item in items if item["id"] == info_id), None)
    if update and existing is None:
        raise BowerError("not_found", f"No information '{info_id}' for {owner} '{record_id}'.")
    if not update and existing is not None:
        raise BowerError("already_exists", f"This information ID exists; use {owner} update-info to revise it.")
    if update and all(value is None for value in (text, source, kind)):
        raise BowerError("invalid_input", "Supply information text, source, or kind to update.")
    if kind is not None and kind not in ("fact", "assumption"):
        raise BowerError("invalid_input", "Information kind must be fact or assumption.")
    item = dict(existing) if existing else {"id": info_id, "created_at": now()}
    for field, value in (("text", text), ("source", source), ("kind", kind)):
        if not update or value is not None:
            item[field] = required(value, f"Information {field}")
    item["updated_at"] = now()
    if existing:
        items[items.index(existing)] = item
    else:
        items.append(item)
    if is_company:
        save_company(store, record)
    else:
        store.save("stakeholders", record)
    return {f"{owner}_id": record_id, "information": item}


def import_people(store: Store, path: Path, source: str) -> dict:
    from .workflow import stakeholder_add

    source = required(source, "Source")
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise BowerError("invalid_input", "Roster must be a nonempty JSON array of people.")
    seen = {p["id"] for p in store.list("stakeholders")}
    for row in rows:
        if not isinstance(row, dict) or not {"id", "name", "role"} <= row.keys():
            raise BowerError("invalid_input", "Each person needs id, name, and role.")
        unknown = row.keys() - {"id", *PERSON_FIELDS, "attributes"}
        if unknown:
            raise BowerError("invalid_input", f"Unknown roster fields: {', '.join(sorted(unknown))}.")
        if not isinstance(row["id"], str):
            raise BowerError("invalid_input", "Person IDs must be text.")
        identifier(row["id"])
        if row["id"] in seen:
            raise BowerError(
                "already_exists", f"Stakeholder '{row['id']}' already exists or is repeated in the roster."
            )
        seen.add(row["id"])
        for key in ("name", "role"):
            required(row[key], key.title())
        if any(not isinstance(row[key], str) for key in PERSON_FIELDS if key in row):
            raise BowerError("invalid_input", "Person profile fields must be text.")
        if not isinstance(row.get("attributes", {}), dict):
            raise BowerError("invalid_input", "Attributes must be a JSON object.")
    imported = []
    for row in rows:
        fields = {k: v for k, v in row.items() if k != "id"}
        fields["profile_source"] = source
        fields["import_path"] = str(path.resolve())
        imported.append(stakeholder_add(store, row["id"], **fields)["id"])
    return {"stakeholder_ids": imported, "count": len(imported), "source": source}


def person_information(person: dict) -> list[dict]:
    return person.get("information", person.get("persona_information", []))


def dossier(store: Store, stakeholder: str | None = None) -> dict:
    people = [store.get("stakeholders", stakeholder)] if stakeholder else store.list("stakeholders")
    return {"company": company(store), "stakeholders": people}


def information_markdown(items: list[dict]) -> list[str]:
    return [f"- {item['id']} [{item['kind']}]: {item['text']} (Source: {item['source']})" for item in items]


def markdown(data: dict) -> str:
    firm = data["company"]
    lines = [f"# Study context: {firm['name']}", "", "## Firm details", ""]
    for key in COMPANY_FIELDS:
        if firm.get(key):
            lines.append(
                f"- {key.replace('_', ' ').title()}: {firm[key]} (Source: {firm.get('field_sources', {}).get(key, 'Unrecorded')})"
            )
    if firm.get("attributes"):
        for key, value in firm["attributes"].items():
            lines.append(
                f"- {key}: {value} (Source: {firm.get('field_sources', {}).get('attributes.' + key, 'Unrecorded')})"
            )
    lines.extend(["", *information_markdown(firm.get("information", []))])
    for person in data["stakeholders"]:
        lines.extend(["", f"## {person['name']} ({person['id']})", ""])
        for key in (*PERSON_FIELDS[1:], "attributes", "profile_source"):
            if person.get(key):
                lines.append(f"- {key.replace('_', ' ').title()}: {person[key]}")
        lines.extend(information_markdown(person_information(person)))
    lines.extend(["", "Background informs preparation; assess study findings through linked evidence.", ""])
    return "\n".join(lines)
