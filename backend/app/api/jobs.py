from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.auth import get_current_user
from backend.app.api.documents import owned_document
from backend.app.db.session import SessionLocal
from backend.app.models import AuditEvent, Document, ProcessingJob, User
from backend.app.services.audit_logging import log_job_event

router = APIRouter(tags=["jobs"])


class ProcessingJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    document_id: UUID
    translation_id: UUID | None
    job_type: str
    status: str
    external_task_id: str | None
    progress: int
    attempt_count: int
    error_message: str | None
    status_detail: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


async def owned_job(
    session: AsyncSession,
    job_id: UUID,
    owner_id: UUID,
) -> tuple[ProcessingJob, Document]:
    row = (
        await session.execute(
            select(ProcessingJob, Document)
            .join(Document, Document.id == ProcessingJob.document_id)
            .where(
                ProcessingJob.id == job_id,
                Document.owner_id == owner_id,
            )
            .with_for_update(of=ProcessingJob)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    job, document = row
    return job, document


@router.get(
    "/api/documents/{document_id}/jobs",
    response_model=list[ProcessingJobResponse],
)
async def list_document_jobs(
    document_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[ProcessingJob]:
    async with SessionLocal() as session:
        await owned_document(session, document_id, current_user.id)
        jobs = await session.scalars(
            select(ProcessingJob)
            .where(ProcessingJob.document_id == document_id)
            .order_by(ProcessingJob.created_at, ProcessingJob.id)
        )
        return list(jobs)


@router.post(
    "/api/jobs/{job_id}/retry",
    response_model=ProcessingJobResponse,
)
async def retry_processing_job(
    job_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProcessingJob:
    async with SessionLocal() as session:
        job, document = await owned_job(session, job_id, current_user.id)
        if job.status not in {"failed", "cancelled"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only failed or cancelled jobs can be retried",
            )

        job.status = "queued"
        job.external_task_id = None
        job.progress = 0
        job.error_message = None
        job.status_detail = None
        job.started_at = None
        job.completed_at = None
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="processing_job_retried",
                event_metadata={
                    "job_id": str(job.id),
                    "job_type": job.job_type,
                    "success": True,
                },
            )
        )
        await session.commit()
        await session.refresh(job)
        log_job_event(
            "processing_job_retried",
            job_id=job.id,
            document_id=job.document_id,
            translation_id=job.translation_id,
            user_id=current_user.id,
            attempt_count=job.attempt_count,
        )
        return job


@router.post(
    "/api/jobs/{job_id}/cancel",
    response_model=ProcessingJobResponse,
)
async def cancel_processing_job(
    job_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ProcessingJob:
    async with SessionLocal() as session:
        job, document = await owned_job(session, job_id, current_user.id)
        if job.status != "queued":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only queued jobs can be cancelled",
            )

        job.status = "cancelled"
        job.status_detail = None
        job.completed_at = datetime.now(UTC)
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="processing_job_cancelled",
                event_metadata={"job_id": str(job.id), "job_type": job.job_type},
            )
        )
        await session.commit()
        await session.refresh(job)
        return job
