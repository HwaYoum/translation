import asyncio
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import Protocol
from uuid import UUID

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.session import SessionLocal
from backend.app.models import (
    AuditEvent,
    Document,
    DocumentBlock,
    DocumentTranslation,
    ProcessingJob,
    TranslationBlock,
)
from backend.app.services.section_contexts import (
    ContextGenerator,
    SectionContextResult,
    generate_section_context,
)
from backend.app.services.translation_artifacts import TranslationArtifactWriter
from backend.app.services.translation_sections import (
    ContextSourceSelection,
    SectionPlan,
    plan_sections,
    select_context_source,
)
from backend.app.services.translation_units import PlannerItem
from backend.app.services.translation_windows import (
    ContextWindowPlan,
    WindowValidationError,
    parse_window_response,
    plan_context_windows,
    serialize_window,
)

SOURCE_EDIT_EVENTS = {
    "document_block_updated",
    "document_blocks_merged",
    "document_block_split",
}
ARTIFACT_RUN_NUMBER = 1


class Translator(Protocol):
    async def translate(
        self,
        text: str,
        source_language: str,
        target_language: str,
    ) -> str: ...


class FallbackTranslator(Protocol):
    async def translate_fallback(
        self,
        *,
        context_text: str,
        source_text: str,
        source_language: str,
        target_language: str,
    ) -> str: ...


@dataclass(frozen=True)
class TranslationWindowResult:
    block_key: str
    order: int
    translated_text: str | None
    error: str | None
    used_fallback: bool


@dataclass(frozen=True)
class TranslationExecutionSettings:
    model_name: str = "google/translategemma-12b-it"
    context_model_name: str = "gemma4:12b"
    concurrency: int = 4
    context_concurrency: int = 1
    context_source_page_count: int = 2
    context_substantive_page_min_letters: int = 500
    context_source_max_chars: int = 6000
    context_output_max_chars: int = 500
    context_max_attempts: int = 2
    core_max_chars: int = 1200
    window_max_chars: int = 2400
    max_attempts: int = 2

    def __post_init__(self) -> None:
        if (
            min(
                self.concurrency,
                self.context_concurrency,
                self.context_source_page_count,
                self.context_substantive_page_min_letters,
                self.context_source_max_chars,
                self.context_output_max_chars,
                self.context_max_attempts,
                self.core_max_chars,
                self.window_max_chars,
                self.max_attempts,
            )
            <= 0
        ):
            raise ValueError("Translation execution settings must be positive")
        if self.core_max_chars > self.window_max_chars:
            raise ValueError("Core limit cannot exceed window limit")
        if self.context_source_page_count != 2:
            raise ValueError("Context source page count must be exactly two")
        if self.context_max_attempts != 2 or self.max_attempts != 2:
            raise ValueError("Model execution requires exactly two attempts")


def block_needs_model_translation(block: TranslationBlock) -> bool:
    return (
        not block.is_user_edited
        and block.status in {"queued", "running", "failed"}
        and not (block.status == "failed" and block.translated_text is not None)
    )


def block_translation_values(
    results: list[TranslationWindowResult],
) -> dict[str, str | None]:
    if any(result.error is not None or result.translated_text is None for result in results):
        return {
            "translated_text": None,
            "status": "failed",
            "error_message": "Translation request failed",
        }
    translated_text = "".join(
        result.translated_text or "" for result in sorted(results, key=lambda item: item.order)
    )
    fallback_used = any(result.used_fallback for result in results)
    return {
        "translated_text": translated_text,
        "status": "failed" if fallback_used else "completed",
        "error_message": None,
    }


async def translate_window_with_fallback(
    window: ContextWindowPlan,
    translator: Translator,
    fallback_translator: FallbackTranslator | None,
    *,
    source_language: str,
    target_language: str,
    max_attempts: int,
    artifacts: TranslationArtifactWriter,
    translation_model_name: str,
    fallback_model_name: str,
    fallback_semaphore: asyncio.Semaphore | None = None,
) -> TranslationWindowResult:
    last_error = "Translation window failed"
    for attempt_number in range(1, max_attempts + 1):
        attempt_window = (
            window
            if attempt_number == 1 or not window.section_context
            else replace(window, section_context="")
        )
        started = monotonic()
        request_text = ""
        raw_response: str | None = None
        try:
            request_text = serialize_window(attempt_window)
            raw_response = await translator.translate(
                request_text, source_language, target_language
            )
            parsed = parse_window_response(attempt_window, raw_response)
        except (
            httpx.HTTPError,
            OSError,
            RuntimeError,
            ValueError,
            WindowValidationError,
        ) as error:
            last_error = str(error)[:4000]
            await artifacts.append_translation_attempt(
                {
                    "blockKey": window.block_key,
                    "partKey": window.part_key,
                    "attemptNumber": attempt_number,
                    "status": "failed",
                    "model": translation_model_name,
                    "fallback": False,
                    "contextUsed": bool(attempt_window.section_context),
                    "requestText": request_text,
                    "rawResponse": raw_response,
                    "elapsedMs": round((monotonic() - started) * 1000),
                    "error": last_error,
                }
            )
            continue
        await artifacts.append_translation_attempt(
            {
                "blockKey": window.block_key,
                "partKey": window.part_key,
                "attemptNumber": attempt_number,
                "status": "completed",
                "model": translation_model_name,
                "fallback": False,
                "contextUsed": bool(attempt_window.section_context),
                "requestText": request_text,
                "rawResponse": raw_response,
                "elapsedMs": round((monotonic() - started) * 1000),
                "error": None,
            }
        )
        await artifacts.append_validation(
            {
                "blockKey": window.block_key,
                "partKey": window.part_key,
                "attemptNumber": attempt_number,
                "valid": True,
                "warnings": list(parsed.warnings),
            }
        )
        return TranslationWindowResult(
            block_key=window.block_key,
            order=window.order,
            translated_text=parsed.parts.get(window.part_key),
            error=None,
            used_fallback=False,
        )

    if fallback_translator is not None:
        attempt_number = max_attempts + 1
        started = monotonic()
        request_text = (
            f"Context:\n{window.section_context.strip() or '(none)'}\n\n"
            f"Target sentence:\n{window.source_text}"
        )
        raw_response = None

        async def request_fallback() -> str:
            return await fallback_translator.translate_fallback(
                context_text=window.section_context,
                source_text=window.source_text,
                source_language=source_language,
                target_language=target_language,
            )

        try:
            if fallback_semaphore is None:
                raw_response = await request_fallback()
            else:
                async with fallback_semaphore:
                    raw_response = await request_fallback()
            fallback_window = replace(window, section_context="")
            parsed = parse_window_response(fallback_window, raw_response)
        except (
            httpx.HTTPError,
            OSError,
            RuntimeError,
            ValueError,
            WindowValidationError,
        ) as error:
            last_error = str(error)[:4000]
            await artifacts.append_translation_attempt(
                {
                    "blockKey": window.block_key,
                    "partKey": window.part_key,
                    "attemptNumber": attempt_number,
                    "status": "failed",
                    "model": fallback_model_name,
                    "fallback": True,
                    "contextUsed": bool(window.section_context),
                    "requestText": request_text,
                    "rawResponse": raw_response,
                    "elapsedMs": round((monotonic() - started) * 1000),
                    "error": last_error,
                }
            )
        else:
            await artifacts.append_translation_attempt(
                {
                    "blockKey": window.block_key,
                    "partKey": window.part_key,
                    "attemptNumber": attempt_number,
                    "status": "completed",
                    "model": fallback_model_name,
                    "fallback": True,
                    "contextUsed": bool(window.section_context),
                    "requestText": request_text,
                    "rawResponse": raw_response,
                    "elapsedMs": round((monotonic() - started) * 1000),
                    "error": None,
                }
            )
            await artifacts.append_validation(
                {
                    "blockKey": window.block_key,
                    "partKey": window.part_key,
                    "attemptNumber": attempt_number,
                    "valid": True,
                    "warnings": list(parsed.warnings),
                    "fallback": True,
                }
            )
            return TranslationWindowResult(
                block_key=window.block_key,
                order=window.order,
                translated_text=parsed.parts.get(window.part_key),
                error=None,
                used_fallback=True,
            )

    await artifacts.append_validation(
        {
            "blockKey": window.block_key,
            "partKey": window.part_key,
            "valid": False,
            "error": last_error,
        }
    )
    return TranslationWindowResult(
        block_key=window.block_key,
        order=window.order,
        translated_text=None,
        error=last_error,
        used_fallback=False,
    )


def _is_pass_through_block(block_type: str, text: str) -> bool:
    return block_type == "page_number" or len(text.strip()) <= 2


async def mark_translations_stale(
    session: AsyncSession,
    document_id: UUID,
    source_block_ids: list[UUID] | None = None,
) -> None:
    translation_ids = select(DocumentTranslation.id).where(
        DocumentTranslation.document_id == document_id
    )
    block_update = update(TranslationBlock).where(
        TranslationBlock.translation_id.in_(translation_ids)
    )
    if source_block_ids is not None:
        block_update = block_update.where(
            TranslationBlock.source_block_id.in_(source_block_ids)
        )
    await session.execute(block_update.values(status="stale"))
    if source_block_ids is not None:
        await session.execute(
            update(TranslationBlock)
            .where(
                TranslationBlock.translation_id.in_(translation_ids),
                TranslationBlock.status.in_(["queued", "running"]),
            )
            .values(status="stale")
        )
    await session.execute(
        update(DocumentTranslation)
        .where(DocumentTranslation.document_id == document_id)
        .values(status="stale")
    )
    await session.execute(
        update(ProcessingJob)
        .where(
            ProcessingJob.translation_id.in_(translation_ids),
            ProcessingJob.status.in_(["queued", "running"]),
        )
        .values(status="cancelled", completed_at=datetime.now(UTC))
    )


async def source_revision(session: AsyncSession, document_id: UUID) -> int:
    edit_count = await session.scalar(
        select(func.count(AuditEvent.id)).where(
            AuditEvent.document_id == document_id,
            AuditEvent.event_type.in_(SOURCE_EDIT_EVENTS),
        )
    )
    return int(edit_count or 0) + 1


async def missing_auxiliary_rows(
    session: AsyncSession,
    translation: DocumentTranslation,
) -> list[tuple[DocumentBlock, str, int]]:
    existing_source_ids = select(TranslationBlock.source_block_id).where(
        TranslationBlock.translation_id == translation.id
    )
    if translation.source_translation_id is None:
        blocks = (
            await session.scalars(
                select(DocumentBlock)
                .where(
                    DocumentBlock.document_id == translation.document_id,
                    DocumentBlock.role == "discarded",
                    func.length(func.trim(DocumentBlock.current_text)) > 0,
                    DocumentBlock.id.not_in(existing_source_ids),
                )
                .order_by(DocumentBlock.sort_order)
            )
        ).all()
        return [(block, block.current_text, block.revision) for block in blocks]

    parent_rows = (
        await session.execute(
            select(TranslationBlock, DocumentBlock)
            .join(DocumentBlock, DocumentBlock.id == TranslationBlock.source_block_id)
            .where(
                TranslationBlock.translation_id == translation.source_translation_id,
                TranslationBlock.status == "completed",
                TranslationBlock.translated_text.is_not(None),
                DocumentBlock.role == "discarded",
                DocumentBlock.id.not_in(existing_source_ids),
            )
            .order_by(DocumentBlock.sort_order)
        )
    ).all()
    return [
        (source, block.translated_text or "", block.source_revision)
        for block, source in parent_rows
    ]


async def add_missing_auxiliary_blocks(
    session: AsyncSession,
    translation: DocumentTranslation,
    document: Document,
) -> int:
    rows = await missing_auxiliary_rows(session, translation)
    queued = 0
    for source, text_value, block_revision in rows:
        copied = _is_pass_through_block(source.block_type, text_value)
        session.add(
            TranslationBlock(
                translation_id=translation.id,
                source_block_id=source.id,
                source_revision=block_revision,
                source_text=text_value,
                translated_text=text_value if copied else None,
                status="completed" if copied else "queued",
            )
        )
        queued += not copied
    if queued:
        translation.status = "queued"
        translation.completed_at = None
        document.status = "translate_queued"
    await session.flush()
    return len(rows)


async def create_translation(
    session: AsyncSession,
    document: Document,
    target_language: str,
    source_language: str | None = None,
    source_translation_id: UUID | None = None,
) -> DocumentTranslation:
    supported_languages = {"sv", "en", "ko"}
    if target_language not in supported_languages:
        raise ValueError("Unsupported target language")
    revision = await source_revision(session, document.id)
    source_rows: list[tuple[DocumentBlock, str, int]]
    if source_translation_id is None:
        source_language = source_language or document.source_language
        if source_language not in supported_languages:
            raise ValueError("Unsupported source language")
        source_blocks = (
            await session.scalars(
                select(DocumentBlock)
                .where(
                    DocumentBlock.document_id == document.id,
                    func.length(func.trim(DocumentBlock.current_text)) > 0,
                )
                .order_by(DocumentBlock.sort_order)
            )
        ).all()
        if not source_blocks:
            raise ValueError("Document has no editable extraction blocks")
        source_rows = [
            (block, block.current_text, block.revision) for block in source_blocks
        ]
        existing_filter = (
            DocumentTranslation.document_id == document.id,
            DocumentTranslation.source_language == source_language,
            DocumentTranslation.target_language == target_language,
            DocumentTranslation.source_revision == revision,
            DocumentTranslation.source_translation_id.is_(None),
        )
    else:
        parent = await session.scalar(
            select(DocumentTranslation).where(
                DocumentTranslation.id == source_translation_id,
                DocumentTranslation.document_id == document.id,
            )
        )
        if parent is None:
            raise ValueError("Source translation not found")
        if parent.status not in {"review_required", "completed"}:
            raise ValueError("Source translation is not complete")
        if source_language is not None and source_language != parent.target_language:
            raise ValueError("Source language does not match source translation")
        source_language = parent.target_language
        revision = parent.source_revision
        parent_rows = (
            await session.execute(
                select(TranslationBlock, DocumentBlock)
                .join(
                    DocumentBlock,
                    DocumentBlock.id == TranslationBlock.source_block_id,
                )
                .where(TranslationBlock.translation_id == parent.id)
                .order_by(DocumentBlock.sort_order)
            )
        ).all()
        if not parent_rows or any(
            block.status != "completed" or block.translated_text is None
            for block, _ in parent_rows
        ):
            raise ValueError("Source translation is not complete")
        source_rows = [
            (source, block.translated_text or "", block.source_revision)
            for block, source in parent_rows
        ]
        existing_filter = (
            DocumentTranslation.source_translation_id == parent.id,
            DocumentTranslation.target_language == target_language,
        )
    if target_language == source_language:
        raise ValueError("Source and target languages must differ")
    existing = await session.scalar(
        select(DocumentTranslation).where(*existing_filter)
    )
    if existing is not None:
        if existing.status == "stale":
            blocks = {
                block.source_block_id: block
                for block in await session.scalars(
                    select(TranslationBlock).where(
                        TranslationBlock.translation_id == existing.id
                    )
                )
            }
            for source, text, block_revision in source_rows:
                block = blocks.get(source.id)
                if block is None:
                    copied = _is_pass_through_block(source.block_type, text)
                    session.add(
                        TranslationBlock(
                            translation_id=existing.id,
                            source_block_id=source.id,
                            source_revision=block_revision,
                            source_text=text,
                            translated_text=text if copied else None,
                            status="completed" if copied else "queued",
                        )
                    )
                    continue
                block.source_text = text
                block.source_revision = block_revision
                block.translated_text = None
                block.status = "queued"
                block.error_message = None
                block.is_user_edited = False
            existing.source_revision = revision
            existing.status = "queued"
            existing.completed_at = None
            document.status = "translate_queued"
            await session.flush()
        return existing

    reusable_blocks: dict[UUID, TranslationBlock] = {}
    if source_translation_id is None:
        previous = await session.scalar(
            select(DocumentTranslation)
            .where(
                DocumentTranslation.document_id == document.id,
                DocumentTranslation.source_language == source_language,
                DocumentTranslation.target_language == target_language,
                DocumentTranslation.source_translation_id.is_(None),
            )
            .order_by(
                DocumentTranslation.source_revision.desc(),
                DocumentTranslation.created_at.desc(),
            )
            .limit(1)
        )
        if previous is not None:
            reusable_blocks = {
                block.source_block_id: block
                for block in await session.scalars(
                    select(TranslationBlock).where(
                        TranslationBlock.translation_id == previous.id,
                        TranslationBlock.status == "completed",
                        TranslationBlock.translated_text.is_not(None),
                    )
                )
            }

    translation = DocumentTranslation(
        document_id=document.id,
        source_language=source_language,
        source_translation_id=source_translation_id,
        target_language=target_language,
        source_revision=revision,
    )
    session.add(translation)
    await session.flush()
    queued = 0
    for block, text, block_revision in source_rows:
        previous = reusable_blocks.get(block.id)
        reusable = previous is not None and previous.source_revision == block_revision
        copied = _is_pass_through_block(block.block_type, text)
        status = "completed" if reusable or copied else "queued"
        queued += status == "queued"
        session.add(
            TranslationBlock(
                translation_id=translation.id,
                source_block_id=block.id,
                source_revision=block_revision,
                source_text=text,
                translated_text=(
                    previous.translated_text
                    if reusable
                    else text if copied else None
                ),
                status=status,
                is_user_edited=previous.is_user_edited if reusable else False,
            )
        )
    translation.status = "queued" if queued else "review_required"
    document.status = "translate_queued" if queued else "translation_review_required"
    await session.flush()
    return translation


async def process_translation(
    translation_id: UUID,
    translator: Translator,
    context_generator: ContextGenerator | None = None,
    execution_settings: TranslationExecutionSettings | None = None,
    *,
    fallback_translator: FallbackTranslator | None = None,
    storage_root: Path = Path("data/projects"),
    job_id: UUID | None = None,
    concurrency: int | None = None,
) -> None:
    effective = execution_settings or TranslationExecutionSettings()
    if concurrency is not None:
        effective = replace(effective, concurrency=concurrency)
    async with SessionLocal() as session:
        translation = await session.get(DocumentTranslation, translation_id)
        if translation is None:
            raise ValueError("Translation not found")
        document = await session.get(Document, translation.document_id)
        if document is None:
            raise ValueError("Document not found")
        rows = (
            await session.execute(
                select(TranslationBlock, DocumentBlock)
                .join(DocumentBlock, DocumentBlock.id == TranslationBlock.source_block_id)
                .where(TranslationBlock.translation_id == translation.id)
                .order_by(DocumentBlock.sort_order, TranslationBlock.id)
            )
        ).all()
        active_blocks = [
            block
            for block, _source in rows
            if block_needs_model_translation(block)
        ]
        if not active_blocks:
            return

        items = [
            PlannerItem(
                key=str(block.id),
                source_block_id=str(source.id),
                sort_order=source.sort_order,
                source_text=block.source_text,
                source_revision=block.source_revision,
                block_type=source.block_type,
                role=source.role,
                page_index=source.anchor_page_index,
                status=block.status,
                is_user_edited=block.is_user_edited,
            )
            for block, source in rows
        ]

        sections = plan_sections(items)
        section_keys_by_item = {
            item.key: section.key for section in sections for item in section.items
        }

        artifacts = TranslationArtifactWriter.for_run(
            storage_root, document.storage_key, translation.id, ARTIFACT_RUN_NUMBER
        )
        artifacts.write_sections([section.as_dict() for section in sections])

        context_semaphore = asyncio.Semaphore(effective.context_concurrency)

        async def generate_for_section(section: SectionPlan) -> tuple[
            SectionPlan, ContextSourceSelection, SectionContextResult
        ]:
            if context_generator is None:
                raise RuntimeError("Context generator is not configured")
            async with context_semaphore:
                selection = select_context_source(
                    section,
                    page_count=effective.context_source_page_count,
                    substantive_page_min_letters=(
                        effective.context_substantive_page_min_letters
                    ),
                    source_max_chars=effective.context_source_max_chars,
                )
                result = await generate_section_context(
                    context_generator,
                    section,
                    selection,
                    source_language=translation.source_language,
                    max_attempts=effective.context_max_attempts,
                    output_max_chars=effective.context_output_max_chars,
                )
                for attempt in result.attempts:
                    await artifacts.append_context_attempt(
                        {"sectionKey": section.key, **asdict(attempt)}
                    )
                return section, selection, result

        section_results = await asyncio.gather(
            *(
                generate_for_section(section)
                for section in sections
                if context_generator is not None
            )
        )

        contexts_by_section: dict[str, str] = {}
        section_payloads = []
        for section, selection, result in section_results:
            contexts_by_section[section.key] = result.context_text
            section_payloads.append(
                {
                    **section.as_dict(),
                    "contextSource": selection.as_dict(),
                    "context": {
                        "status": result.status,
                        "contextLanguage": result.context_language,
                        "contextText": result.context_text,
                        "materialType": result.material_type,
                        "warnings": list(result.warnings),
                    },
                }
            )
        artifacts.write_sections(section_payloads)

        active_block_keys = {str(block.id) for block in active_blocks}
        window_items = [
            item if item.key in active_block_keys else replace(item, status="completed")
            for item in items
        ]
        windows = plan_context_windows(
            window_items,
            core_max_chars=effective.core_max_chars,
            window_max_chars=effective.window_max_chars,
            section_keys_by_item=section_keys_by_item,
            contexts_by_section=contexts_by_section,
        )

        translation.status = "running"
        document.status = "translating"
        for block in active_blocks:
            block.status = "running"
            block.attempt_count += 1
            block.error_message = None
        if job_id is not None:
            job = await session.get(ProcessingJob, job_id)
            if job is not None:
                job.progress = 0
        await session.commit()
        source_language = translation.source_language
        target_language = translation.target_language

    semaphore = asyncio.Semaphore(effective.concurrency)

    async def translate_window(
        window: ContextWindowPlan,
    ) -> TranslationWindowResult:
        async with semaphore:
            return await translate_window_with_fallback(
                window,
                translator,
                fallback_translator,
                source_language=source_language,
                target_language=target_language,
                max_attempts=effective.max_attempts,
                artifacts=artifacts,
                translation_model_name=effective.model_name,
                fallback_model_name=effective.context_model_name,
                fallback_semaphore=context_semaphore,
            )

    windows_per_block: dict[str, int] = {}
    for window in windows:
        windows_per_block[window.block_key] = windows_per_block.get(window.block_key, 0) + 1

    tasks = [asyncio.create_task(translate_window(window)) for window in windows]
    results_by_block: dict[str, list[TranslationWindowResult]] = {}
    seen_windows: dict[str, int] = {}
    total = max(1, len(windows))
    for completed, task in enumerate(asyncio.as_completed(tasks), start=1):
        result = await task
        block_key = result.block_key
        seen_windows[block_key] = seen_windows.get(block_key, 0) + 1
        results_by_block.setdefault(block_key, []).append(result)

        async with SessionLocal() as session:
            if seen_windows[block_key] == windows_per_block[block_key]:
                values = block_translation_values(results_by_block[block_key])
                updated_block = await session.scalar(
                    update(TranslationBlock)
                    .where(
                        TranslationBlock.id == UUID(block_key),
                        TranslationBlock.status == "running",
                        TranslationBlock.is_user_edited.is_(False),
                    )
                    .values(**values)
                    .returning(TranslationBlock.id)
                )
                if updated_block is None:
                    continue
            if job_id is not None:
                job = await session.get(ProcessingJob, job_id)
                if job is not None:
                    job.progress = round(completed / total * 100)
            await session.commit()

    async with SessionLocal() as session:
        translation = await session.scalar(
            select(DocumentTranslation)
            .where(DocumentTranslation.id == translation_id)
            .with_for_update()
        )
        if translation is None:
            raise ValueError("Translation not found")
        if translation.status != "running":
            return
        document = await session.get(Document, translation.document_id)
        failure_count = int(
            await session.scalar(
                select(func.count(TranslationBlock.id)).where(
                    TranslationBlock.translation_id == translation_id,
                    TranslationBlock.status == "failed",
                )
            )
            or 0
        )
        has_failures = failure_count > 0
        translation.status = "failed" if has_failures else "review_required"
        if not has_failures:
            translation.completed_at = datetime.now(UTC)
        if document is not None:
            document.status = "failed" if has_failures else "translation_review_required"
        if job_id is not None:
            job = await session.get(ProcessingJob, job_id)
            if job is not None:
                job.progress = 100
        try:
            artifacts.write_manifest(
                {
                    "status": translation.status,
                    "completedAt": translation.completed_at,
                    "requestCount": len(windows),
                    "failedBlockCount": failure_count,
                }
            )
        except (OSError, TypeError, ValueError):
            pass
        await session.commit()
