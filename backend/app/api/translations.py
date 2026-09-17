from collections.abc import Iterable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.auth import get_current_user
from backend.app.api.documents import owned_document
from backend.app.db.session import SessionLocal
from backend.app.models import (
    AuditEvent,
    Document,
    DocumentBlock,
    DocumentTranslation,
    ProcessingJob,
    TranslationBlock,
    User,
)
from backend.app.services.audit_logging import log_job_event, record_download
from backend.app.services.markdown_builder import build_markdown
from backend.app.services.translation_service import (
    add_missing_auxiliary_blocks,
    create_translation,
    missing_auxiliary_rows,
)

router = APIRouter(tags=["translations"])
CurrentUser = Annotated[User, Depends(get_current_user)]


class StartTranslation(BaseModel):
    source_language: Literal["sv", "en", "ko"] | None = None
    source_translation_id: UUID | None = None
    target_language: Literal["sv", "en", "ko"]


class TranslationBlockUpdate(BaseModel):
    text: str = Field(min_length=1, max_length=1_000_000)

    @field_validator("text")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Translation text must not be blank")
        return value


def confirm_translation_block(block: TranslationBlock, text: str) -> None:
    block.translated_text = text
    block.status = "completed"
    block.error_message = None
    block.is_user_edited = True


def restore_translation_after_confirmation(
    translation: DocumentTranslation,
    document: Document,
    *,
    has_remaining_failures: bool,
    is_latest: bool,
) -> None:
    if has_remaining_failures or translation.status != "failed":
        return
    translation.status = "review_required"
    translation.completed_at = datetime.now(UTC)
    if is_latest:
        document.status = "translation_review_required"


def translation_block_payload(
    block: TranslationBlock,
    source: DocumentBlock,
) -> dict:
    return {
        "translationBlockId": str(block.id),
        "sourceBlockId": str(source.id),
        "pageIndex": source.anchor_page_index,
        "sourceText": block.source_text,
        "translatedText": block.translated_text,
        "status": block.status,
        "errorMessage": block.error_message,
        "isUserEdited": block.is_user_edited,
    }


def build_translated_markdown(
    blocks: Iterable[tuple[TranslationBlock, DocumentBlock]],
    include_headers_footers: bool = False,
) -> str:
    return build_markdown(
        (
            SimpleNamespace(
                current_text=block.translated_text or "",
                role=source.role,
                block_type=source.block_type,
                level=source.level,
            )
            for block, source in blocks
        ),
        include_headers_footers=include_headers_footers,
    )


async def prior_failure_classification(
    session: AsyncSession,
    translation_id: UUID,
) -> dict[str, str]:
    """The most recent safe failure type/stage recorded for a translation.

    Reads it back from the worker's own AuditEvent rather than from
    ProcessingJob.error_message, which holds raw exception text and is about to
    be cleared by the retry.
    """
    events = (
        await session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.event_type.in_(["translation_failed", "processing_job_failed"]),
                AuditEvent.event_metadata["translation_id"].astext == str(translation_id),
            )
            .order_by(AuditEvent.created_at.desc())
            .limit(1)
        )
    ).all()
    metadata = events[0].event_metadata if events else {}
    return {
        "failure_stage": metadata.get("failure_stage") or "translation",
        "error_type": metadata.get("error_type") or "unknown",
    }


async def translation_payload(translation_id: UUID, owner_id: UUID) -> dict:
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(DocumentTranslation, Document)
                .join(Document, Document.id == DocumentTranslation.document_id)
                .where(
                    DocumentTranslation.id == translation_id,
                    Document.owner_id == owner_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Translation not found")
        translation, document = row
        blocks = (
            await session.execute(
                select(TranslationBlock, DocumentBlock)
                .join(
                    DocumentBlock,
                    DocumentBlock.id == TranslationBlock.source_block_id,
                )
                .where(TranslationBlock.translation_id == translation.id)
                .order_by(DocumentBlock.sort_order)
            )
        ).all()
        return {
            "id": str(translation.id),
            "documentId": str(document.id),
            "sourceLanguage": translation.source_language,
            "sourceTranslationId": (
                str(translation.source_translation_id)
                if translation.source_translation_id
                else None
            ),
            "targetLanguage": translation.target_language,
            "sourceRevision": translation.source_revision,
            "status": translation.status,
            "hasMissingAuxiliaryBlocks": bool(
                await missing_auxiliary_rows(session, translation)
            ),
            "blocks": [
                translation_block_payload(block, source)
                for block, source in blocks
            ],
        }


async def is_latest_translation(
    session: AsyncSession,
    translation: DocumentTranslation,
) -> bool:
    latest_id = await session.scalar(
        select(DocumentTranslation.id)
        .where(DocumentTranslation.document_id == translation.document_id)
        .order_by(
            DocumentTranslation.created_at.desc(),
            DocumentTranslation.id.desc(),
        )
        .limit(1)
    )
    return latest_id == translation.id


@router.post(
    "/api/documents/{document_id}/translations",
    status_code=status.HTTP_201_CREATED,
)
async def start_translation(
    document_id: UUID,
    payload: StartTranslation,
    current_user: CurrentUser,
) -> dict:
    async with SessionLocal() as session:
        document = await owned_document(session, document_id, current_user.id)
        if document.status not in {
            "reviewed",
            "translate_queued",
            "translating",
            "translation_review_required",
            "completed",
        }:
            raise HTTPException(status_code=409, detail="Review is not complete")
        try:
            translation = await create_translation(
                session,
                document,
                payload.target_language,
                payload.source_language,
                payload.source_translation_id,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

        job_type = f"translate_{payload.target_language}"
        job = await session.scalar(
            select(ProcessingJob).where(
                ProcessingJob.translation_id == translation.id,
                ProcessingJob.status.in_(["queued", "running"]),
            )
        )
        if job is None and translation.status == "queued":
            session.add(
                ProcessingJob(
                    document_id=document.id,
                    translation_id=translation.id,
                    job_type=job_type,
                )
            )
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="translation_queued",
                event_metadata={
                    "translation_id": str(translation.id),
                    "source_language": translation.source_language,
                    "source_translation_id": (
                        str(translation.source_translation_id)
                        if translation.source_translation_id
                        else None
                    ),
                    "target_language": payload.target_language,
                    "source": "manual",
                    "success": True,
                },
            )
        )
        await session.commit()
        translation_id = translation.id
    return await translation_payload(translation_id, current_user.id)


@router.get("/api/documents/{document_id}/translations")
async def list_translations(
    document_id: UUID,
    current_user: CurrentUser,
) -> list[dict]:
    async with SessionLocal() as session:
        document = await owned_document(session, document_id, current_user.id)
        translation_ids = list(
            await session.scalars(
                select(DocumentTranslation.id)
                .where(DocumentTranslation.document_id == document.id)
                .order_by(DocumentTranslation.created_at.desc())
            )
        )
    return [
        await translation_payload(translation_id, current_user.id)
        for translation_id in translation_ids
    ]


@router.get("/api/translations/{translation_id}")
async def get_translation(
    translation_id: UUID,
    current_user: CurrentUser,
    download: Annotated[bool, Query()] = False,
) -> dict:
    payload = await translation_payload(translation_id, current_user.id)
    if download:
        await record_download(
            current_user.id,
            UUID(payload["documentId"]),
            "translation_json",
            translation_id=translation_id,
        )
    return payload


@router.post("/api/translations/{translation_id}/review/complete")
async def complete_translation_review(
    translation_id: UUID,
    current_user: CurrentUser,
) -> dict:
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(DocumentTranslation, Document)
                .join(Document, Document.id == DocumentTranslation.document_id)
                .where(
                    DocumentTranslation.id == translation_id,
                    Document.owner_id == current_user.id,
                )
                .with_for_update(of=DocumentTranslation)
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Translation not found")
        translation, document = row
        if translation.status == "completed":
            return await translation_payload(translation.id, current_user.id)
        if translation.status != "review_required":
            raise HTTPException(status_code=409, detail="Translation is not ready for review")

        blocks = (
            await session.scalars(
                select(TranslationBlock)
                .where(TranslationBlock.translation_id == translation.id)
                .with_for_update()
            )
        ).all()
        if not blocks or any(
            block.status != "completed" or block.translated_text is None
            for block in blocks
        ):
            raise HTTPException(status_code=409, detail="Translation is not complete")

        translation.status = "completed"
        if await is_latest_translation(session, translation):
            document.status = "completed"
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="translation_review_completed",
                event_metadata={
                    "translation_id": str(translation.id),
                    "source_language": translation.source_language,
                    "target_language": translation.target_language,
                    "username": current_user.username,
                    "success": True,
                },
            )
        )
        await session.commit()
    return await translation_payload(translation_id, current_user.id)


@router.post("/api/translations/{translation_id}/include-auxiliary-blocks")
async def include_auxiliary_blocks(
    translation_id: UUID,
    current_user: CurrentUser,
) -> dict:
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(DocumentTranslation, Document)
                .join(Document, Document.id == DocumentTranslation.document_id)
                .where(
                    DocumentTranslation.id == translation_id,
                    Document.owner_id == current_user.id,
                )
                .with_for_update(of=DocumentTranslation)
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Translation not found")
        translation, document = row
        if translation.status in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="Translation is active")
        added = await add_missing_auxiliary_blocks(session, translation, document)
        if not added:
            raise HTTPException(status_code=409, detail="No auxiliary blocks to add")
        if translation.status == "queued":
            session.add(
                ProcessingJob(
                    document_id=document.id,
                    translation_id=translation.id,
                    job_type=f"translate_{translation.target_language}",
                )
            )
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="translation_auxiliary_blocks_queued",
                event_metadata={
                    "translation_id": str(translation.id),
                    "block_count": added,
                },
            )
        )
        await session.commit()
    return await translation_payload(translation_id, current_user.id)


@router.post("/api/translations/{translation_id}/retry")
async def retry_translation(
    translation_id: UUID,
    current_user: CurrentUser,
) -> dict:
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(DocumentTranslation, Document)
                .join(Document, Document.id == DocumentTranslation.document_id)
                .where(
                    DocumentTranslation.id == translation_id,
                    Document.owner_id == current_user.id,
                )
                .with_for_update(of=DocumentTranslation)
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Translation not found")
        translation, document = row
        job_type = f"translate_{translation.target_language}"
        # The row lock above serialises concurrent retries; a second caller
        # sees the already-queued job and is rejected without duplicating it.
        active_job = await session.scalar(
            select(ProcessingJob).where(
                ProcessingJob.translation_id == translation.id,
                ProcessingJob.status.in_(["queued", "running"]),
            )
        )
        if active_job is not None:
            raise HTTPException(status_code=409, detail="Translation retry is already queued")
        failed_blocks = (
            await session.scalars(
                select(TranslationBlock)
                .where(
                    TranslationBlock.translation_id == translation.id,
                    TranslationBlock.status == "failed",
                    TranslationBlock.translated_text.is_(None),
                )
                .with_for_update()
            )
        ).all()
        if not failed_blocks:
            raise HTTPException(status_code=409, detail="No failed blocks to retry")

        job = await session.scalar(
            select(ProcessingJob)
            .where(
                ProcessingJob.translation_id == translation.id,
            )
            .order_by(ProcessingJob.created_at.desc())
            .limit(1)
        )
        # Carried forward from the worker's failure event, which already holds a
        # safe classification, so the trail survives clearing the raw
        # ProcessingJob and TranslationBlock error messages below.
        previous_failure = await prior_failure_classification(session, translation.id)

        for block in failed_blocks:
            block.status = "queued"
            block.error_message = None
        translation.status = "queued"
        document.status = "translate_queued"

        # Exactly one job carries the retry: an idle previous job is reused,
        # otherwise a single new one is queued.
        if job is None or job.status == "completed":
            queued_job = ProcessingJob(
                document_id=document.id,
                translation_id=translation.id,
                job_type=job_type,
            )
            session.add(queued_job)
        else:
            queued_job = job
            queued_job.status = "queued"
            queued_job.progress = 0
            queued_job.error_message = None
            queued_job.started_at = None
            queued_job.completed_at = None
        await session.flush()
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="translation_retry_queued",
                event_metadata={
                    "translation_id": str(translation.id),
                    "block_count": len(failed_blocks),
                    "success": True,
                    **previous_failure,
                },
            )
        )
        await session.commit()
        retried_job_id = queued_job.id
        attempt_count = queued_job.attempt_count
        retried_document_id = document.id
    log_job_event(
        "processing_job_retried",
        job_id=retried_job_id,
        document_id=retried_document_id,
        translation_id=translation_id,
        user_id=current_user.id,
        attempt_count=attempt_count,
    )
    return await translation_payload(translation_id, current_user.id)


@router.patch("/api/translations/{translation_id}/blocks/{block_id}")
async def update_translation_block(
    translation_id: UUID,
    block_id: UUID,
    payload: TranslationBlockUpdate,
    current_user: CurrentUser,
) -> dict:
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(
                    TranslationBlock,
                    DocumentBlock,
                    DocumentTranslation,
                    Document,
                )
                .join(
                    DocumentTranslation,
                    DocumentTranslation.id == TranslationBlock.translation_id,
                )
                .join(Document, Document.id == DocumentTranslation.document_id)
                .join(
                    DocumentBlock,
                    DocumentBlock.id == TranslationBlock.source_block_id,
                )
                .where(
                    TranslationBlock.id == block_id,
                    TranslationBlock.translation_id == translation_id,
                    Document.owner_id == current_user.id,
                )
                .with_for_update(of=[TranslationBlock, DocumentTranslation])
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Translation block not found")
        block, source, translation, document = row
        if translation.status in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="Translation is active")
        if block.status not in {"completed", "failed"} or (
            block.status == "completed" and block.translated_text is None
        ):
            raise HTTPException(status_code=409, detail="Translation result is not ready")
        was_failed = block.status == "failed"
        translation_was_completed = translation.status == "completed"
        descendant_ids: list[UUID] = []
        frontier = [translation_id]
        while frontier:
            frontier = list(
                await session.scalars(
                    select(DocumentTranslation.id).where(
                        DocumentTranslation.source_translation_id.in_(frontier)
                    )
                )
            )
            descendant_ids.extend(frontier)
        if descendant_ids:
            active_descendant = await session.scalar(
                select(DocumentTranslation.id).where(
                    DocumentTranslation.id.in_(descendant_ids),
                    DocumentTranslation.status.in_(["queued", "running"]),
                )
            )
            if active_descendant is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Wait for dependent translation to finish",
                )
        confirm_translation_block(block, payload.text)
        if was_failed:
            remaining_failure = await session.scalar(
                select(TranslationBlock.id)
                .where(
                    TranslationBlock.translation_id == translation.id,
                    TranslationBlock.status == "failed",
                    TranslationBlock.id != block.id,
                )
                .limit(1)
            )
            restore_translation_after_confirmation(
                translation,
                document,
                has_remaining_failures=remaining_failure is not None,
                is_latest=await is_latest_translation(session, translation),
            )
        elif translation_was_completed:
            translation.status = "review_required"
            if descendant_ids or await is_latest_translation(session, translation):
                document.status = "translation_review_required"
        if descendant_ids:
            await session.execute(
                update(DocumentTranslation)
                .where(DocumentTranslation.id.in_(descendant_ids))
                .values(status="stale")
            )
            await session.execute(
                update(TranslationBlock)
                .where(
                    TranslationBlock.translation_id.in_(descendant_ids),
                    TranslationBlock.source_block_id == source.id,
                )
                .values(status="stale")
            )
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="translation_block_updated",
                event_metadata={
                    "translation_id": str(translation_id),
                    "translation_block_id": str(block.id),
                    "source_block_id": str(source.id),
                    "source_revision": block.source_revision,
                    "success": True,
                },
            )
        )
        await session.commit()
        return translation_block_payload(block, source)


@router.get("/api/translations/{translation_id}/exports/translated.md")
async def export_translation(
    translation_id: UUID,
    current_user: CurrentUser,
    include_headers_footers: Annotated[bool, Query()] = False,
) -> Response:
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(DocumentTranslation, Document)
                .join(Document, Document.id == DocumentTranslation.document_id)
                .where(
                    DocumentTranslation.id == translation_id,
                    Document.owner_id == current_user.id,
                )
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Translation not found")
        translation, document = row
        if translation.status != "completed":
            raise HTTPException(status_code=409, detail="Translation review is not complete")
        if include_headers_footers and await missing_auxiliary_rows(session, translation):
            raise HTTPException(
                status_code=409,
                detail="헤더·푸터 추가 번역을 먼저 완료해 주세요.",
            )
        blocks = (
            await session.execute(
                select(TranslationBlock, DocumentBlock)
                .join(
                    DocumentBlock,
                    DocumentBlock.id == TranslationBlock.source_block_id,
                )
                .where(TranslationBlock.translation_id == translation.id)
                .order_by(DocumentBlock.sort_order)
            )
        ).all()
    if not blocks or any(block.status != "completed" for block, _ in blocks):
        raise HTTPException(status_code=409, detail="Translation is not complete")
    await record_download(
        current_user.id,
        document.id,
        "translated_markdown",
        translation_id=translation.id,
    )
    markdown = build_translated_markdown(blocks, include_headers_footers)
    filename = quote(
        f"{document.original_filename.rsplit('.', 1)[0]}."
        f"{translation.source_language}-{translation.target_language}.md"
    )
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}"
        },
    )
