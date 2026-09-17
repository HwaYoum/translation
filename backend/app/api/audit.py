from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select

from backend.app.api.auth import get_current_user
from backend.app.db.session import SessionLocal
from backend.app.models import AuditEvent, Document, User
from backend.app.services.audit_logging import require_admin, sanitized_metadata

router = APIRouter(prefix="/api/admin/audit-events", tags=["audit"])
CurrentUser = Annotated[User, Depends(get_current_user)]

MAX_PAGE_SIZE = 200


def event_response(
    event: AuditEvent,
    username: str | None,
    document_filename: str | None,
) -> dict:
    return {
        "id": str(event.id),
        "created_at": event.created_at.isoformat(),
        "event_type": event.event_type,
        "user_id": str(event.user_id) if event.user_id else None,
        "username": username,
        "project_id": str(event.project_id) if event.project_id else None,
        "document_id": str(event.document_id) if event.document_id else None,
        "document_filename": document_filename,
        "success": (event.event_metadata or {}).get("success"),
        "metadata": sanitized_metadata(event.event_metadata),
    }


@router.get("")
async def list_audit_events(
    current_user: CurrentUser,
    request: Request,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
    user: Annotated[str | None, Query()] = None,
    event_type: Annotated[str | None, Query()] = None,
    document_id: Annotated[UUID | None, Query()] = None,
    success: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> dict:
    # Logging only the first page keeps offset pagination stable while still
    # auditing each new filtered browse session.
    await require_admin(
        current_user,
        request,
        "audit_events",
        log_success=page == 1,
    )
    filters = []
    if date_from is not None:
        filters.append(
            AuditEvent.created_at >= datetime.combine(date_from, time.min, tzinfo=UTC)
        )
    if date_to is not None:
        filters.append(
            AuditEvent.created_at
            < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC)
        )
    if event_type:
        filters.append(AuditEvent.event_type == event_type)
    if document_id is not None:
        filters.append(AuditEvent.document_id == document_id)
    if success is not None:
        filters.append(
            AuditEvent.event_metadata["success"].astext == ("true" if success else "false")
        )

    async with SessionLocal() as session:
        if user:
            try:
                actor_ids = [UUID(user)]
            except ValueError:
                actor_ids = list(
                    await session.scalars(select(User.id).where(User.username == user))
                )
                if not actor_ids:
                    return {"total": 0, "page": page, "page_size": page_size, "items": []}
            filters.append(AuditEvent.user_id.in_(actor_ids))

        total = await session.scalar(
            select(func.count(AuditEvent.id)).where(*filters)
        )
        rows = (
            await session.execute(
                select(AuditEvent, User.username, Document.original_filename)
                .outerjoin(User, User.id == AuditEvent.user_id)
                .outerjoin(Document, Document.id == AuditEvent.document_id)
                .where(*filters)
                .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
    return {
        "total": int(total or 0),
        "page": page,
        "page_size": page_size,
        "items": [
            event_response(event, username, document_filename)
            for event, username, document_filename in rows
        ],
    }


@router.get("/{event_id}")
async def get_audit_event(
    event_id: UUID,
    current_user: CurrentUser,
    request: Request,
) -> dict:
    await require_admin(current_user, request, "audit_event_detail")
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(AuditEvent, User.username, Document.original_filename)
                .outerjoin(User, User.id == AuditEvent.user_id)
                .outerjoin(Document, Document.id == AuditEvent.document_id)
                .where(AuditEvent.id == event_id)
            )
        ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audit event not found")
    event, username, document_filename = row
    return event_response(event, username, document_filename)
