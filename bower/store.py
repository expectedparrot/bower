"""Transactional local records, with an append-only revision history."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

KINDS = (
    "companies",
    "briefs",
    "stakeholders",
    "personas",
    "issues",
    "hypotheses",
    "interviews",
    "simulations",
    "evidence",
    "followups",
)


class BowerError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def now() -> str:
    return datetime.now(UTC).isoformat()


def required(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BowerError("invalid_input", f"{label} must be nonempty text.")
    return value.strip()


def identifier(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", value):
        raise BowerError("invalid_id", "IDs must be 1–80 letters, digits, dots, underscores, or hyphens.")
    return value


class Store:
    def __init__(self, root: Path):
        self.root = root.resolve()
        path = self.root / ".bower" / "bower.sqlite3"
        if not path.is_file():
            raise BowerError(
                "project_not_found", "No Bower project found. Run `bower init PATH --company ... --question ...`."
            )
        self.db = sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, timeout=10)
        self.db.row_factory = sqlite3.Row
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version != 1:
            self.db.close()
            raise BowerError("schema_version", f"Unsupported database version: {version}.")

    @classmethod
    def find(cls, start: Path | None = None) -> Store:
        current = (start or Path.cwd()).resolve()
        for root in (current, *current.parents):
            if (root / ".bower" / "bower.sqlite3").is_file():
                return cls(root)
        raise BowerError(
            "project_not_found", "No Bower project found. Run `bower init PATH --company ... --question ...`."
        )

    @classmethod
    def initialize(cls, root: Path, company: str, question: str) -> dict:
        company = required(company, "Company")
        question = question.strip()
        base = root.resolve() / ".bower"
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = base / "bower.sqlite3"
        try:
            path.touch(mode=0o600, exist_ok=False)
        except FileExistsError as exc:
            raise BowerError("already_exists", f"A database already exists at {path}.") from exc
        db = sqlite3.connect(path)
        try:
            db.executescript("""
                CREATE TABLE records (
                    kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY (kind, id)
                );
                CREATE TABLE history (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL, id TEXT NOT NULL, at TEXT NOT NULL, data TEXT NOT NULL
                );
                PRAGMA user_version = 1;
            """)
            project = {"id": "project", "company": company, "question": question, "created_at": now()}
            with db:
                db.execute("INSERT INTO records VALUES (?, ?, ?)", ("project", "project", json.dumps(project)))
        finally:
            db.close()
        return {**project, "root": str(root.resolve())}

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.db.commit()
            else:
                self.db.rollback()
        finally:
            self.db.close()

    def get(self, kind: str, record_id: str) -> dict:
        row = self.db.execute("SELECT data FROM records WHERE kind=? AND id=?", (kind, record_id)).fetchone()
        if row is None:
            raise BowerError("not_found", f"No {kind} record with ID '{record_id}'.")
        return json.loads(row["data"])

    def list(self, kind: str) -> list[dict]:
        return [
            json.loads(row[0]) for row in self.db.execute("SELECT data FROM records WHERE kind=? ORDER BY id", (kind,))
        ]

    def save(self, kind: str, record: dict, *, create: bool = False) -> dict:
        identifier(record["id"])
        record["updated_at"] = now()
        if create:
            record["created_at"] = record["updated_at"]
        data = json.dumps(record, ensure_ascii=False)
        try:
            if create:
                self.db.execute("INSERT INTO records VALUES (?, ?, ?)", (kind, record["id"], data))
            else:
                result = self.db.execute("UPDATE records SET data=? WHERE kind=? AND id=?", (data, kind, record["id"]))
                if result.rowcount != 1:
                    raise BowerError("not_found", f"No {kind} record with ID '{record['id']}'.")
        except sqlite3.IntegrityError as exc:
            raise BowerError("already_exists", f"{kind} ID '{record['id']}' already exists.") from exc
        self.db.execute(
            "INSERT INTO history (kind, id, at, data) VALUES (?, ?, ?, ?)",
            (kind, record["id"], record["updated_at"], data),
        )
        return record

    def history(self, kind: str, record_id: str) -> list[dict]:
        self.get(kind, record_id)
        return [
            {"sequence": r["sequence"], "at": r["at"], "record": json.loads(r["data"])}
            for r in self.db.execute("SELECT * FROM history WHERE kind=? AND id=? ORDER BY sequence", (kind, record_id))
        ]
