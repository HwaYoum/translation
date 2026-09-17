from __future__ import annotations

import asyncio
import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from backend.app.services.document_storage import stored_path

SCHEMA_VERSION = "translation-artifacts-v1"
JSONL_FILES = (
    "contexts.jsonl",
    "translation_attempts.jsonl",
    "validations.jsonl",
)
HASHED_FILES = (
    "sections.json",
    "contexts.jsonl",
    "translation_attempts.jsonl",
    "validations.jsonl",
)
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}


def _json_default(value: object) -> object:
    if isinstance(value, (UUID, Path)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _serialized(payload: object, *, indent: int | None = None) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        indent=indent,
        separators=None if indent is not None else (",", ":"),
        default=_json_default,
    )


class TranslationArtifactWriter:
    def __init__(
        self,
        run_dir: Path,
        translation_id: UUID,
        run_number: int,
    ) -> None:
        self.run_dir = run_dir
        self.translation_id = translation_id
        self.run_number = run_number
        self._append_lock = asyncio.Lock()

    @classmethod
    def for_run(
        cls,
        storage_root: Path,
        storage_key: str,
        translation_id: UUID,
        run_number: int,
    ) -> TranslationArtifactWriter:
        if run_number <= 0:
            raise ValueError("Translation artifact run number must be positive")
        key = Path(storage_key)
        parts = key.parts
        if (
            key.is_absolute()
            or ".." in parts
            or len(parts) < 5
            or parts[-2] != "original"
            or parts[-4] != "documents"
        ):
            raise ValueError("Invalid document storage key")
        document_dir_key = key.parents[1].as_posix()
        run_key = (
            Path(document_dir_key)
            / "translations"
            / str(translation_id)
            / "runs"
            / f"{run_number:04d}"
        ).as_posix()
        run_dir = stored_path(storage_root, run_key)
        existing = tuple(run_dir.iterdir()) if run_dir.exists() else ()
        manifest_path = run_dir / "manifest.json"
        if existing and not manifest_path.is_file():
            raise ValueError("Cannot reuse non-empty artifact run directory")
        run_dir.mkdir(parents=True, exist_ok=True)
        writer = cls(run_dir, translation_id, run_number)
        if manifest_path.exists():
            writer._validate_existing_identity()
        else:
            writer._atomic_json(
                manifest_path,
                {
                    "schemaVersion": SCHEMA_VERSION,
                    "translationId": str(translation_id),
                    "runNumber": run_number,
                    "status": "initializing",
                },
            )
        sections_path = run_dir / "sections.json"
        if not sections_path.exists():
            writer._atomic_json(sections_path, [])
        for filename in JSONL_FILES:
            (run_dir / filename).touch(exist_ok=True)
        return writer

    def write_manifest(self, payload: Mapping[str, object]) -> None:
        supplied_id = payload.get("translationId", str(self.translation_id))
        supplied_run = payload.get("runNumber", self.run_number)
        if str(supplied_id) != str(self.translation_id) or supplied_run != self.run_number:
            raise ValueError("Translation artifact manifest identity does not match run")
        current = self._read_manifest()
        current.update(payload)
        current["schemaVersion"] = SCHEMA_VERSION
        current["translationId"] = str(self.translation_id)
        current["runNumber"] = self.run_number
        if current.get("status") in TERMINAL_STATUSES:
            current["fileHashes"] = self._file_hashes()
        self._atomic_json(self.run_dir / "manifest.json", current)

    def write_sections(self, payload: Sequence[Mapping[str, object]]) -> None:
        self._atomic_json(self.run_dir / "sections.json", list(payload))

    async def append_context_attempt(self, payload: Mapping[str, object]) -> None:
        await self._append("contexts.jsonl", payload)

    async def append_translation_attempt(self, payload: Mapping[str, object]) -> None:
        await self._append("translation_attempts.jsonl", payload)

    async def append_validation(self, payload: Mapping[str, object]) -> None:
        await self._append("validations.jsonl", payload)

    async def _append(self, filename: str, payload: Mapping[str, object]) -> None:
        line = _serialized(dict(payload)) + "\n"
        async with self._append_lock:
            with (self.run_dir / filename).open("a", encoding="utf-8", newline="") as output:
                output.write(line)

    def _validate_existing_identity(self) -> None:
        manifest = self._read_manifest()
        if (
            manifest.get("translationId") != str(self.translation_id)
            or manifest.get("runNumber") != self.run_number
        ):
            raise ValueError("Translation artifact manifest identity does not match run")

    def _read_manifest(self) -> dict[str, Any]:
        try:
            payload = json.loads((self.run_dir / "manifest.json").read_text("utf-8"))
        except (OSError, ValueError) as error:
            raise ValueError("Invalid translation artifact manifest") from error
        if not isinstance(payload, dict):
            raise TypeError("Translation artifact manifest must be an object")
        return payload

    def _file_hashes(self) -> dict[str, str]:
        return {
            filename: hashlib.sha256((self.run_dir / filename).read_bytes()).hexdigest()
            for filename in HASHED_FILES
        }

    @staticmethod
    def _atomic_json(path: Path, payload: object) -> None:
        temporary = path.with_name(f".{uuid4().hex[:8]}.tmp")
        try:
            temporary.write_text(_serialized(payload, indent=2) + "\n", encoding="utf-8")
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
