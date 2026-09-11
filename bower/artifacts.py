"""Explicit execution packages and retained study copies."""

import shutil
from pathlib import Path

from .store import BowerError, Store


def locations(store: Store, kind: str, record_id: str, output: Path | None) -> tuple[Path, Path]:
    retained = store.root / ".bower" / kind / record_id
    target = output.resolve() if output is not None else retained
    for path in {target, retained}:
        if path.exists():
            raise BowerError("already_exists", f"Artifacts already exist at {path}. Choose a new output and ID.")
    if target != retained and (target in retained.parents or retained in target.parents):
        raise BowerError("invalid_output", "Output must not overlap the retained artifact directory.")
    return target, retained


def reference(store: Store, path: Path) -> str:
    try:
        return str(path.relative_to(store.root))
    except ValueError:
        return str(path)


def retain(target: Path, retained: Path) -> None:
    if target != retained:
        retained.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(target, retained)
