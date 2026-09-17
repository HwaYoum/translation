from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.auth import get_current_user
from backend.app.db.session import SessionLocal
from backend.app.models import Project, User

router = APIRouter(prefix="/api/projects", tags=["projects"])
ProjectStatus = Literal["active", "archived"]


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("project name must not be blank")
        return name


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    status: ProjectStatus | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("project name must not be null")
        name = value.strip()
        if not name:
            raise ValueError("project name must not be blank")
        return name

    @field_validator("status")
    @classmethod
    def reject_null_status(cls, value: ProjectStatus | None) -> ProjectStatus | None:
        if value is None:
            raise ValueError("project status must not be null")
        return value


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_id: UUID
    name: str
    description: str | None
    status: ProjectStatus
    created_at: datetime
    updated_at: datetime


async def owned_project(session: AsyncSession, project_id: UUID, owner_id: UUID) -> Project:
    project = await session.scalar(
        select(Project).where(
            Project.id == project_id,
            Project.owner_id == owner_id,
        )
    )
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Project:
    project = Project(
        owner_id=current_user.id,
        name=payload.name,
        description=payload.description,
    )
    async with SessionLocal() as session:
        session.add(project)
        await session.commit()
        await session.refresh(project)
    return project


@router.get("", response_model=list[ProjectResponse])
async def list_projects(
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[Project]:
    async with SessionLocal() as session:
        projects = await session.scalars(
            select(Project)
            .where(Project.owner_id == current_user.id)
            .order_by(Project.created_at.desc())
        )
        return list(projects)


@router.get("/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Project:
    async with SessionLocal() as session:
        return await owned_project(session, project_id, current_user.id)


@router.patch("/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: UUID,
    payload: ProjectUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Project:
    async with SessionLocal() as session:
        project = await owned_project(session, project_id, current_user.id)
        for field, value in payload.model_dump(exclude_unset=True).items():
            setattr(project, field, value)
        await session.commit()
        await session.refresh(project)
        return project
