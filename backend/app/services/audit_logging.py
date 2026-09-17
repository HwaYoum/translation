"""Operational stdout logging and AuditEvent helpers.

Level 1 emits one-line JSON records to stdout with Python's standard library
only. Level 2/3 reuse :class:`AuditEvent` for persistence; nothing here creates
a parallel persistence system.
"""

import json
import sys
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from starlette.status import HTTP_403_FORBIDDEN

from backend.app.db.session import SessionLocal
from backend.app.models import AuditEvent, Document

USER_AGENT_MAX_LENGTH = 200

# Keys that may leave the server through the admin audit API. Anything absent
# is dropped, so historical rows holding source text, storage paths, or
# credentials cannot be surfaced.
AUDIT_METADATA_ALLOWLIST = frozenset(
    {
        "artifact",
        "attempt_count",
        "block_count",
        "block_id",
        "block_key",
        "changed_fields",
        "client_ip",
        "deleted_at",
        "document_id",
        "error_type",
        "failure_stage",
        "filename",
        "job_id",
        "job_type",
        "merged_block_id",
        "method",
        "new_block_id",
        "original_filename",
        "processing_mode",
        "reason",
        "resource",
        "retention",
        "revision",
        "sha256",
        "source",
        "source_block_id",
        "source_language",
        "source_revision",
        "source_translation_id",
        "success",
        "target_language",
        "target_user_id",
        "target_username",
        "translation_block_id",
        "translation_id",
        "user_agent",
        "username",
        "previous_role",
        "new_role",
        "previous_is_active",
        "new_is_active",
    }
)


def classify_error(error: BaseException) -> str:
    """A safe classification of a failure: the exception class name only."""
    return type(error).__name__


def log_job_event(
    event: str,
    *,
    job_id: UUID | str | None,
    document_id: UUID | str | None,
    translation_id: UUID | str | None,
    user_id: UUID | str | None,
    attempt_count: int,
    duration_ms: int | None = None,
    failure_stage: str | None = None,
    error_type: str | None = None,
) -> None:
    """Write one JSON line describing a processing job transition to stdout.

    Never accepts raw exception text, request bodies, source or translated
    text, tokens, or secrets: callers pass a classification instead.
    """
    record: dict[str, Any] = {
        "event": event,
        "job_id": str(job_id) if job_id is not None else None,
        "document_id": str(document_id) if document_id is not None else None,
        "translation_id": str(translation_id) if translation_id is not None else None,
        "user_id": str(user_id) if user_id is not None else None,
        "attempt_count": attempt_count,
        "timestamp": datetime.now(UTC).isoformat(),
    }
    if duration_ms is not None:
        record["duration_ms"] = duration_ms
    if failure_stage is not None:
        record["failure_stage"] = failure_stage
    if error_type is not None:
        record["error_type"] = error_type
    sys.stdout.write(json.dumps(record, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def request_context(request: Any) -> dict[str, str]:
    """Direct client IP and a bounded User-Agent.

    Forwarded headers are deliberately ignored: no trusted-proxy configuration
    exists, so they cannot be believed.
    """
    context: dict[str, str] = {}
    client = getattr(request, "client", None)
    if client is not None and client.host:
        context["client_ip"] = client.host
    user_agent = request.headers.get("user-agent")
    if user_agent:
        context["user_agent"] = user_agent[:USER_AGENT_MAX_LENGTH]
    return context


async def record_event(
    *,
    event_type: str,
    user_id: UUID | None = None,
    project_id: UUID | None = None,
    document_id: UUID | None = None,
    event_metadata: dict[str, Any] | None = None,
) -> None:
    """Persist one AuditEvent on its own session.

    Used where the request itself fails (rejected logins, permission denials)
    and the caller's session is unusable or about to be discarded.
    """
    async with SessionLocal() as session:
        session.add(
            AuditEvent(
                user_id=user_id,
                project_id=project_id,
                document_id=document_id,
                event_type=event_type,
                event_metadata=event_metadata or {},
            )
        )
        await session.commit()


async def record_download(
    user_id: UUID,
    document_id: UUID | None,
    artifact: str,
    *,
    translation_id: UUID | None = None,
) -> None:
    """Record an explicit artifact download.

    Only identifiers, the artifact kind, and success are stored; never the
    downloaded content. Workspace fetches and previews do not reach here,
    which keeps them out of the download audit trail.
    """
    async with SessionLocal() as session:
        project_id = (
            await session.scalar(
                select(Document.project_id).where(Document.id == document_id)
            )
            if document_id is not None
            else None
        )
        metadata: dict[str, Any] = {"artifact": artifact, "success": True}
        if translation_id is not None:
            metadata["translation_id"] = str(translation_id)
        session.add(
            AuditEvent(
                user_id=user_id,
                project_id=project_id,
                document_id=document_id,
                event_type="artifact_downloaded",
                event_metadata=metadata,
            )
        )
        await session.commit()


async def require_admin(
    user: Any,
    request: Any,
    resource: str,
    *,
    log_success: bool = True,
) -> None:
    """Admins pass and are logged; everyone else gets 403 and a denial event."""
    context = request_context(request)
    if user.role != "admin":
        await record_event(
            event_type="admin_access_denied",
            user_id=user.id,
            event_metadata={
                "username": user.username,
                "resource": resource,
                "reason": "not_admin",
                "success": False,
                **context,
            },
        )
        raise HTTPException(status_code=HTTP_403_FORBIDDEN, detail="Admin required")
    if log_success:
        await record_event(
            event_type="admin_access",
            user_id=user.id,
            event_metadata={
                "username": user.username,
                "resource": resource,
                "success": True,
                **context,
            },
        )


def sanitized_metadata(event_metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Reduce stored metadata to the allowlist before it leaves the server."""
    return {
        key: value
        for key, value in (event_metadata or {}).items()
        if key in AUDIT_METADATA_ALLOWLIST
        and (value is None or isinstance(value, str | int | float | bool))
    }
