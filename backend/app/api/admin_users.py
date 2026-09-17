from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, model_validator
from sqlalchemy import delete, func, select

from backend.app.api.auth import get_current_user
from backend.app.db.session import SessionLocal
from backend.app.models import AuditEvent, User, UserSession
from backend.app.services.audit_logging import request_context, require_admin

router = APIRouter(prefix="/api/admin/users", tags=["admin-users"])
CurrentUser = Annotated[User, Depends(get_current_user)]


class UserUpdate(BaseModel):
    role: Literal["admin", "researcher"] | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def require_change(self) -> "UserUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one user field is required")
        if "role" in self.model_fields_set and self.role is None:
            raise ValueError("role cannot be null")
        if "is_active" in self.model_fields_set and self.is_active is None:
            raise ValueError("is_active cannot be null")
        return self


def user_response(user: User) -> dict:
    return {
        "id": str(user.id),
        "username": user.username,
        "role": user.role,
        "is_active": user.is_active,
        "created_at": user.created_at.isoformat(),
        "last_login": user.last_login.isoformat() if user.last_login else None,
    }


@router.get("")
async def list_users(
    current_user: CurrentUser,
    request: Request,
    search: Annotated[str | None, Query(max_length=100)] = None,
    role: Annotated[Literal["admin", "researcher"] | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict:
    await require_admin(current_user, request, "users", log_success=page == 1)
    filters = []
    if search:
        filters.append(User.username.ilike(f"%{search.strip()}%"))
    if role is not None:
        filters.append(User.role == role)
    if is_active is not None:
        filters.append(User.is_active.is_(is_active))

    async with SessionLocal() as session:
        total = await session.scalar(select(func.count(User.id)).where(*filters))
        users = (
            await session.scalars(
                select(User)
                .where(*filters)
                .order_by(User.created_at.desc(), User.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
    return {
        "total": int(total or 0),
        "page": page,
        "page_size": page_size,
        "items": [user_response(user) for user in users],
    }


@router.patch("/{user_id}")
async def update_user(
    user_id: UUID,
    payload: UserUpdate,
    current_user: CurrentUser,
    request: Request,
) -> dict:
    await require_admin(current_user, request, "user_management")
    context = request_context(request)
    async with SessionLocal() as session:
        target = await session.scalar(
            select(User).where(User.id == user_id).with_for_update()
        )
        if target is None:
            raise HTTPException(status_code=404, detail="User not found")

        next_role = payload.role if "role" in payload.model_fields_set else target.role
        next_active = (
            payload.is_active
            if "is_active" in payload.model_fields_set
            else target.is_active
        )
        if target.id == current_user.id and (
            next_role != "admin" or next_active is False
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You cannot demote or deactivate your own account",
            )

        removing_active_admin = (
            target.role == "admin"
            and target.is_active
            and (next_role != "admin" or not next_active)
        )
        if removing_active_admin:
            other_admin = await session.scalar(
                select(User.id).where(
                    User.id != target.id,
                    User.role == "admin",
                    User.is_active.is_(True),
                )
            )
            if other_admin is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="At least one active administrator is required",
                )

        role_changed = target.role != next_role
        active_changed = target.is_active != next_active
        previous_role = target.role
        previous_active = target.is_active
        target.role = next_role
        target.is_active = next_active

        if active_changed and not next_active:
            await session.execute(
                delete(UserSession).where(UserSession.user_id == target.id)
            )
        if role_changed:
            session.add(
                AuditEvent(
                    user_id=current_user.id,
                    event_type="user_role_changed",
                    event_metadata={
                        "target_user_id": str(target.id),
                        "target_username": target.username,
                        "previous_role": previous_role,
                        "new_role": next_role,
                        "success": True,
                        **context,
                    },
                )
            )
        if active_changed:
            session.add(
                AuditEvent(
                    user_id=current_user.id,
                    event_type="user_status_changed",
                    event_metadata={
                        "target_user_id": str(target.id),
                        "target_username": target.username,
                        "previous_is_active": previous_active,
                        "new_is_active": next_active,
                        "success": True,
                        **context,
                    },
                )
            )
        await session.commit()
        await session.refresh(target)
        return user_response(target)
