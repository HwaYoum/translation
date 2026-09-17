import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import UUID


class InvalidPDFError(ValueError):
    pass


class PDFTooLargeError(ValueError):
    pass


@dataclass(frozen=True)
class StoredPDF:
    storage_key: str
    sha256: str
    path: Path


def stored_path(storage_root: Path, storage_key: str) -> Path:
    root = storage_root.resolve()
    path = (root / storage_key).resolve()
    path.relative_to(root)
    return path


def remove_stored_pdf(path: Path, storage_root: Path) -> None:
    root = storage_root.resolve()
    resolved = path.resolve()
    resolved.relative_to(root)
    resolved.unlink(missing_ok=True)

    parent = resolved.parent
    while parent != root:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def remove_document_directory(storage_root: Path, storage_key: str) -> None:
    root = storage_root.resolve()
    source = stored_path(root, storage_key)
    document_dir = source.parents[1]
    document_dir.relative_to(root)
    if document_dir.parent.name != "documents":
        raise ValueError("Invalid document storage path")
    shutil.rmtree(document_dir, ignore_errors=False)


def store_pdf(
    source: BinaryIO,
    storage_root: Path,
    project_id: UUID,
    document_id: UUID,
    max_bytes: int,
) -> StoredPDF:
    storage_key = (
        Path(str(project_id))
        / "documents"
        / str(document_id)
        / "original"
        / "source.pdf"
    ).as_posix()
    target = stored_path(storage_root, storage_key)
    temporary = target.with_suffix(".uploading")
    target.parent.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256()
    total = 0
    first_chunk = True

    try:
        source.seek(0)
        with temporary.open("wb") as destination:
            while chunk := source.read(1024 * 1024):
                if first_chunk:
                    first_chunk = False
                    if not chunk.startswith(b"%PDF-"):
                        raise InvalidPDFError
                total += len(chunk)
                if total > max_bytes:
                    raise PDFTooLargeError
                digest.update(chunk)
                destination.write(chunk)
        if first_chunk:
            raise InvalidPDFError
        os.replace(temporary, target)
    except Exception:
        temporary.unlink(missing_ok=True)
        remove_stored_pdf(target, storage_root)
        raise

    return StoredPDF(storage_key=storage_key, sha256=digest.hexdigest(), path=target)
