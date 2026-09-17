from collections.abc import Collection
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import ProcessingJob


async def claim_next_job(
    session: AsyncSession,
    allowed_job_types: Collection[str] | None = None,
) -> ProcessingJob | None:
    statement = (
        select(ProcessingJob)
        .where(ProcessingJob.status == "queued")
        .order_by(ProcessingJob.created_at, ProcessingJob.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if allowed_job_types is not None:
        statement = statement.where(ProcessingJob.job_type.in_(allowed_job_types))
    job = await session.scalar(statement)
    if job is None:
        return None

    job.status = "running"
    job.attempt_count += 1
    job.started_at = datetime.now(UTC)
    await session.flush()
    return job


async def defer_job(session: AsyncSession, job: ProcessingJob, detail: str) -> None:
    job.status = "queued"
    job.status_detail = detail
    job.started_at = None
    job.attempt_count = max(0, job.attempt_count - 1)
    await session.flush()
