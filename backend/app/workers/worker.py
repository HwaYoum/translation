import asyncio
import time
from contextlib import suppress
from datetime import UTC, datetime

import httpx
from sqlalchemy import select

from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models import AuditEvent, Document, DocumentTranslation, ProcessingJob
from backend.app.services.audit_logging import classify_error, log_job_event
from backend.app.services.context_client import GemmaContextClient
from backend.app.services.document_storage import stored_path
from backend.app.services.extraction_importer import import_extraction_result
from backend.app.services.gpu_manager_client import (
    GpuManagerClient,
    GpuManagerUnavailableError,
    GpuModelStartError,
    GpuReservedError,
    manager_client,
)
from backend.app.services.mineru_client import MinerUClient
from backend.app.services.processing_jobs import claim_next_job, defer_job
from backend.app.services.section_contexts import ContextGenerator
from backend.app.services.translation_client import TranslateGemmaClient
from backend.app.services.translation_service import (
    TranslationExecutionSettings,
    Translator,
    create_translation,
    process_translation,
)


async def run_once(
    mineru: MinerUClient | None = None,
    translator: Translator | None = None,
    context_generator: ContextGenerator | None = None,
    gpu_manager: GpuManagerClient | None = None,
) -> bool:
    settings = get_settings()
    async with SessionLocal() as session:
        # ponytail: running-job recovery assumes one worker; add leases before scaling out.
        job = await session.scalar(
            select(ProcessingJob)
            .where(ProcessingJob.status == "running")
            .order_by(ProcessingJob.started_at, ProcessingJob.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if job is None:
            job = await claim_next_job(session)
        if job is None:
            await session.rollback()
            return False
        started_monotonic = time.monotonic()
        stage = "translation" if job.job_type.startswith("translate_") else "extraction"

        def elapsed_ms() -> int:
            return round((time.monotonic() - started_monotonic) * 1000)

        document = await session.get(Document, job.document_id)
        log_job_event(
            "processing_job_started",
            job_id=job.id,
            document_id=job.document_id,
            translation_id=job.translation_id,
            user_id=document.owner_id if document is not None else None,
            attempt_count=job.attempt_count,
        )
        if document is None:
            job.status = "failed"
            job.error_message = "Document not found"
            job.completed_at = datetime.now(UTC)
            await session.commit()
            log_job_event(
                "processing_job_failed",
                job_id=job.id,
                document_id=job.document_id,
                translation_id=job.translation_id,
                user_id=None,
                attempt_count=job.attempt_count,
                duration_ms=elapsed_ms(),
                failure_stage="document_lookup",
                error_type="DocumentNotFound",
            )
            return True
        # Snapshot the identifiers the failure path reports: after a rollback
        # these attributes are expired and reloading them lazily is not
        # possible from async code.
        job_id = job.id
        job_attempt_count = job.attempt_count
        job_type = job.job_type
        job_translation_id = job.translation_id
        document_id = document.id
        owner_id = document.owner_id
        project_id = document.project_id
        managed_job_id: str | None = None
        heartbeat_task: asyncio.Task[None] | None = None
        owns_gpu_manager = False
        try:
            if settings.gpu_manager_enabled:
                if gpu_manager is None:
                    gpu_manager = manager_client(settings)
                    owns_gpu_manager = True
                managed_job_id = str(job.id)
                service = "translation" if job.job_type.startswith("translate_") else "extraction"
                try:
                    await gpu_manager.acquire(managed_job_id, service)
                except GpuReservedError:
                    await defer_job(session, job, "gpu_reserved")
                    await session.commit()
                    return False
                except GpuManagerUnavailableError:
                    await defer_job(session, job, "gpu_manager_unavailable")
                    await session.commit()
                    return False
                job.status_detail = "model_starting"
                await session.commit()
                try:
                    await gpu_manager.wait_ready(service)
                except GpuManagerUnavailableError:
                    await defer_job(session, job, "gpu_manager_unavailable")
                    await session.commit()
                    return False
                job.status_detail = None
                await session.commit()

                async def heartbeat() -> None:
                    while True:
                        await asyncio.sleep(30)
                        await gpu_manager.heartbeat(managed_job_id)

                heartbeat_task = asyncio.create_task(heartbeat())

            if job.job_type.startswith("translate_"):
                target_language = job.job_type.removeprefix("translate_")
                translation = (
                    await session.get(DocumentTranslation, job.translation_id)
                    if job.translation_id
                    else None
                )
                if translation is None:
                    translation = await create_translation(
                        session,
                        document,
                        target_language,
                    )
                    job.translation_id = translation.id
                if translation.document_id != document.id:
                    raise ValueError("Translation job document does not match")
                document.status = "translating"
                session.add(
                    AuditEvent(
                        user_id=document.owner_id,
                        project_id=document.project_id,
                        document_id=document.id,
                        event_type="translation_started",
                        event_metadata={
                            "translation_id": str(translation.id),
                            "target_language": target_language,
                            "job_id": str(job.id),
                            "success": True,
                        },
                    )
                )
                await session.commit()
                translator = translator or TranslateGemmaClient(
                    settings.translation_api_url,
                    model=settings.translation_model,
                    timeout=settings.model_request_timeout_seconds,
                )
                context_generator = context_generator or GemmaContextClient(
                    settings.context_api_url,
                    model=settings.context_model,
                    timeout=settings.model_request_timeout_seconds,
                )
                fallback_translator = (
                    context_generator
                    if isinstance(context_generator, GemmaContextClient)
                    else None
                )
                await process_translation(
                    translation.id,
                    translator,
                    context_generator,
                    TranslationExecutionSettings(
                        model_name=settings.translation_model,
                        context_model_name=settings.context_model,
                        concurrency=settings.translation_concurrency,
                        context_concurrency=settings.context_concurrency,
                        context_source_page_count=settings.context_source_page_count,
                        context_substantive_page_min_letters=(
                            settings.context_substantive_page_min_letters
                        ),
                        context_source_max_chars=settings.context_source_max_chars,
                        context_output_max_chars=settings.context_output_max_chars,
                        context_max_attempts=settings.context_max_attempts,
                        core_max_chars=settings.translation_core_max_chars,
                        window_max_chars=settings.translation_window_max_chars,
                        max_attempts=settings.translation_max_attempts,
                    ),
                    fallback_translator=fallback_translator,
                    storage_root=settings.document_storage_root,
                    job_id=job.id,
                )
                await session.refresh(job)
                if job.status == "cancelled":
                    return True
                await session.refresh(translation)
                await session.refresh(document)
                job.progress = 100
                job.completed_at = datetime.now(UTC)
                partial_failure = translation.status == "failed"
                if partial_failure:
                    job.status = "failed"
                    job.error_message = "One or more translation blocks failed"
                else:
                    job.status = "completed"
                    job.error_message = None
                session.add(
                    AuditEvent(
                        user_id=document.owner_id,
                        project_id=document.project_id,
                        document_id=document.id,
                        event_type=(
                            "translation_failed"
                            if partial_failure
                            else "translation_completed"
                        ),
                        event_metadata={
                            "translation_id": str(translation.id),
                            "target_language": target_language,
                            "job_id": str(job.id),
                            "success": not partial_failure,
                            **(
                                {
                                    "failure_stage": "translation_block",
                                    "error_type": "TranslationBlockFailed",
                                }
                                if partial_failure
                                else {}
                            ),
                        },
                    )
                )
                await session.commit()
                log_job_event(
                    "processing_job_failed" if partial_failure else "processing_job_completed",
                    job_id=job.id,
                    document_id=document.id,
                    translation_id=translation.id,
                    user_id=document.owner_id,
                    attempt_count=job.attempt_count,
                    duration_ms=elapsed_ms(),
                    failure_stage="translation_block" if partial_failure else None,
                    error_type="TranslationBlockFailed" if partial_failure else None,
                )
                return True

            document.status = "extracting"
            await session.commit()
            mineru = mineru or MinerUClient(
                settings.mineru_api_url,
                timeout=settings.model_request_timeout_seconds,
            )
            if job.external_task_id is None:
                pdf_path = stored_path(
                    settings.document_storage_root,
                    document.storage_key,
                )
                job.external_task_id = await mineru.create_task(pdf_path)
                await session.commit()

            while True:
                task = await mineru.get_task(job.external_task_id)
                job.progress = min(max(task.progress, 0), 99)
                await session.commit()
                if task.status in {"completed", "success", "succeeded"}:
                    break
                if task.status in {"failed", "error", "cancelled"}:
                    raise RuntimeError(f"MinerU task ended with status {task.status}")
                await asyncio.sleep(settings.mineru_poll_interval_seconds)

            result = await mineru.get_result(job.external_task_id)
            await import_extraction_result(
                session,
                document,
                job,
                result,
                settings.document_storage_root,
            )
            if document.processing_mode == "automatic":
                translation_type = f"translate_{document.target_language}"
                translation = await create_translation(
                    session,
                    document,
                    document.target_language or "",
                )
                existing = await session.scalar(
                    select(ProcessingJob.id).where(
                        ProcessingJob.translation_id == translation.id,
                    )
                )
                if existing is None:
                    session.add(
                        ProcessingJob(
                            document_id=document.id,
                            translation_id=translation.id,
                            job_type=translation_type,
                        )
                    )
                    session.add(
                        AuditEvent(
                            user_id=document.owner_id,
                            project_id=document.project_id,
                            document_id=document.id,
                            event_type="translation_queued",
                            event_metadata={
                                "translation_id": str(translation.id),
                                "source_language": translation.source_language,
                                "target_language": document.target_language,
                                "source": "automatic",
                                "success": True,
                            },
                        )
                    )
                document.status = "translate_queued"
            await session.commit()
            log_job_event(
                "processing_job_completed",
                job_id=job.id,
                document_id=document.id,
                translation_id=job.translation_id,
                user_id=document.owner_id,
                attempt_count=job.attempt_count,
                duration_ms=elapsed_ms(),
            )
        except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError, TypeError, GpuModelStartError) as error:
            await session.rollback()
            failure = classify_error(error)
            failed_job = await session.get(ProcessingJob, job_id)
            failed_document = await session.get(Document, document_id)
            failed_translation_id = (
                failed_job.translation_id if failed_job is not None else job_translation_id
            )
            if failed_job is not None:
                failed_job.status = "failed"
                failed_job.status_detail = None
                failed_job.error_message = str(error)[:4000]
                failed_job.completed_at = datetime.now(UTC)
            if failed_document is not None:
                failed_document.status = "failed"
            session.add(
                AuditEvent(
                    user_id=owner_id,
                    project_id=project_id,
                    document_id=document_id,
                    event_type=(
                        "translation_failed"
                        if job_type.startswith("translate_")
                        else "processing_job_failed"
                    ),
                    event_metadata={
                        "job_id": str(job_id),
                        "job_type": job_type,
                        "translation_id": (
                            str(failed_translation_id) if failed_translation_id else None
                        ),
                        "failure_stage": stage,
                        "error_type": failure,
                        "success": False,
                    },
                )
            )
            await session.commit()
            log_job_event(
                "processing_job_failed",
                job_id=job_id,
                document_id=document_id,
                translation_id=failed_translation_id,
                user_id=owner_id,
                attempt_count=job_attempt_count,
                duration_ms=elapsed_ms(),
                failure_stage=stage,
                error_type=failure,
            )
        finally:
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await heartbeat_task
            if gpu_manager is not None and managed_job_id is not None:
                with suppress(Exception):
                    await asyncio.shield(gpu_manager.release(managed_job_id))
            if owns_gpu_manager and gpu_manager is not None:
                with suppress(Exception):
                    await gpu_manager.close()
        return True


async def run_forever() -> None:
    settings = get_settings()
    while True:
        processed = await run_once()
        if not processed:
            await asyncio.sleep(settings.mineru_poll_interval_seconds)


if __name__ == "__main__":
    asyncio.run(run_forever())
