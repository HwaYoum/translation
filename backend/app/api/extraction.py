import json
import os
from collections import defaultdict
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID, uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from backend.app.api.auth import get_current_user
from backend.app.api.documents import owned_document
from backend.app.api.translations import build_translated_markdown, translation_payload
from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models import (
    AuditEvent,
    BlockFragment,
    BlockRevision,
    Document,
    DocumentBlock,
    DocumentTranslation,
    ProcessingJob,
    TranslationBlock,
    User,
)
from backend.app.services.audit_logging import record_download
from backend.app.services.document_storage import stored_path
from backend.app.services.markdown_builder import build_markdown
from backend.app.services.translation_service import (
    create_translation,
    mark_translations_stale,
    missing_auxiliary_rows,
    source_revision,
)

router = APIRouter(tags=["extraction"])
CurrentUser = Annotated[User, Depends(get_current_user)]


class BlockUpdate(BaseModel):
    text: str = Field(max_length=1_000_000)
    type: str = Field(min_length=1, max_length=32)
    role: Literal["content", "discarded"]


class MergeBlocks(BaseModel):
    other_block_id: UUID


class SplitBlock(BaseModel):
    offset: int = Field(gt=0)


def block_payload(
    block: DocumentBlock,
    fragments: list[BlockFragment],
) -> dict:
    return {
        "blockId": str(block.id),
        "sourceKey": block.block_key,
        "type": block.block_type,
        "role": block.role,
        "text": block.current_text,
        "editable": block.editable,
        "level": block.level,
        "revision": block.revision,
        "segments": [
            {
                "pageIndex": fragment.page_index,
                "bbox": fragment.bbox,
                "needsReview": fragment.needs_review,
            }
            for fragment in fragments
        ],
    }


async def extraction_payload(document_id: UUID, owner_id: UUID) -> dict:
    async with SessionLocal() as session:
        document = await owned_document(session, document_id, owner_id)
        blocks = (
            await session.scalars(
                select(DocumentBlock)
                .where(DocumentBlock.document_id == document.id)
                .order_by(DocumentBlock.sort_order)
            )
        ).all()
        fragments = (
            await session.scalars(
                select(BlockFragment)
                .join(
                    DocumentBlock,
                    DocumentBlock.id == BlockFragment.document_block_id,
                )
                .where(DocumentBlock.document_id == document.id)
                .order_by(
                    BlockFragment.document_block_id,
                    BlockFragment.fragment_index,
                )
            )
        ).all()
        revision = await source_revision(session, document.id)

    by_block: dict[UUID, list[BlockFragment]] = defaultdict(list)
    for fragment in fragments:
        by_block[fragment.document_block_id].append(fragment)

    page_count = document.page_count or 0
    source_sizes: list[list[int]] = [[1000, 1000] for _ in range(page_count)]
    if blocks and blocks[0].source_job_id:
        document_dir = Path(document.storage_key).parents[1].as_posix()
        middle_path = stored_path(
            get_settings().document_storage_root,
            f"{document_dir}/extraction/{blocks[0].source_job_id}/middle.json",
        )
        if middle_path.is_file():
            middle = json.loads(middle_path.read_text(encoding="utf-8"))
            source_sizes = [page["page_size"] for page in middle["pdf_info"]]

    pages = [
        {"pageIndex": index, "sourceSize": source_sizes[index], "blocks": []}
        for index in range(page_count)
    ]
    for block in blocks:
        pages[block.anchor_page_index]["blocks"].append(
            block_payload(block, by_block[block.id])
        )

    return {
        "schemaVersion": 1,
        "documentId": str(document.id),
        "language": document.source_language,
        "revision": revision,
        "reviewComplete": await reviewed_markdown_exists(session, document, revision),
        "updatedAt": document.updated_at.isoformat(),
        "pages": pages,
    }


@router.get("/api/documents/{document_id}/extraction")
async def get_extraction(
    document_id: UUID,
    current_user: CurrentUser,
    download: Annotated[bool, Query()] = False,
) -> dict:
    payload = await extraction_payload(document_id, current_user.id)
    if download:
        await record_download(current_user.id, document_id, "extraction_json")
    return payload


@router.get("/api/documents/{document_id}/extraction/pages/{page_index}")
async def get_extraction_page(
    document_id: UUID,
    page_index: int,
    current_user: CurrentUser,
) -> dict:
    payload = await extraction_payload(document_id, current_user.id)
    if not 0 <= page_index < len(payload["pages"]):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Page not found",
        )
    payload["pages"] = payload["pages"][
        max(0, page_index - 1) : min(len(payload["pages"]), page_index + 2)
    ]
    return payload


@router.patch("/api/documents/{document_id}/blocks/{block_id}")
async def update_block(
    document_id: UUID,
    block_id: UUID,
    payload: BlockUpdate,
    current_user: CurrentUser,
) -> dict:
    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(DocumentBlock, Document)
                .join(Document, Document.id == DocumentBlock.document_id)
                .where(
                    DocumentBlock.id == block_id,
                    DocumentBlock.document_id == document_id,
                    Document.owner_id == current_user.id,
                )
                .with_for_update(of=DocumentBlock)
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Block not found",
            )
        block, document = row
        before_text = block.current_text
        before_type = block.block_type
        before_role = block.role
        changed_fields = [
            field
            for field, before, after in (
                ("text", before_text, payload.text),
                ("type", before_type, payload.type),
                ("role", before_role, payload.role),
            )
            if before != after
        ]
        if not changed_fields:
            fragments = (
                await session.scalars(
                    select(BlockFragment)
                    .where(BlockFragment.document_block_id == block.id)
                    .order_by(BlockFragment.fragment_index)
                )
            ).all()
            return block_payload(block, list(fragments))
        block.current_text = payload.text
        block.block_type = payload.type
        block.role = payload.role
        block.editable = payload.role == "content" and bool(payload.text.strip())
        block.revision += 1
        document.status = "review_required"
        await mark_translations_stale(session, document.id, [block.id])
        session.add(
            BlockRevision(
                document_block_id=block.id,
                user_id=current_user.id,
                revision=block.revision,
                action="update",
                before_text=before_text,
                after_text=block.current_text,
                before_type=before_type,
                after_type=block.block_type,
                revision_metadata={
                    "before_role": before_role,
                    "after_role": block.role,
                    "username": current_user.username,
                },
            )
        )
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="document_block_updated",
                event_metadata={
                    "block_id": str(block.id),
                    "block_key": block.block_key,
                    "revision": block.revision,
                    "original_filename": document.original_filename,
                    "changed_fields": changed_fields,
                    "username": current_user.username,
                },
            )
        )
        fragments = (
            await session.scalars(
                select(BlockFragment)
                .where(BlockFragment.document_block_id == block.id)
                .order_by(BlockFragment.fragment_index)
            )
        ).all()
        await session.commit()
        return block_payload(block, list(fragments))


@router.post("/api/documents/{document_id}/blocks/{block_id}/merge")
async def merge_blocks(
    document_id: UUID,
    block_id: UUID,
    payload: MergeBlocks,
    current_user: CurrentUser,
) -> dict:
    if block_id == payload.other_block_id:
        raise HTTPException(status_code=422, detail="Blocks must be different")
    async with SessionLocal() as session:
        document = await owned_document(session, document_id, current_user.id)
        blocks = (
            await session.scalars(
                select(DocumentBlock)
                .where(
                    DocumentBlock.document_id == document.id,
                    DocumentBlock.id.in_([block_id, payload.other_block_id]),
                )
                .order_by(DocumentBlock.sort_order)
                .with_for_update()
            )
        ).all()
        if len(blocks) != 2:
            raise HTTPException(status_code=404, detail="Block not found")
        target = next(block for block in blocks if block.id == block_id)
        other = next(block for block in blocks if block.id == payload.other_block_id)
        ordered_text = [block.current_text for block in blocks]
        before_text = target.current_text
        target.current_text = "\n\n".join(ordered_text)
        target.anchor_page_index = min(block.anchor_page_index for block in blocks)
        target.revision += 1

        target_fragments = (
            await session.scalars(
                select(BlockFragment)
                .where(BlockFragment.document_block_id == target.id)
                .order_by(BlockFragment.fragment_index)
            )
        ).all()
        other_fragments = (
            await session.scalars(
                select(BlockFragment)
                .where(BlockFragment.document_block_id == other.id)
                .order_by(BlockFragment.fragment_index)
            )
        ).all()
        for index, fragment in enumerate(
            [*target_fragments, *other_fragments]
        ):
            fragment.document_block_id = target.id
            fragment.fragment_index = index
        await session.delete(other)
        session.add(
            BlockRevision(
                document_block_id=target.id,
                user_id=current_user.id,
                revision=target.revision,
                action="merge",
                before_text=before_text,
                after_text=target.current_text,
                before_type=target.block_type,
                after_type=target.block_type,
                revision_metadata={
                    "merged_block_id": str(payload.other_block_id),
                    "username": current_user.username,
                },
            )
        )
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="document_blocks_merged",
                event_metadata={
                    "block_id": str(target.id),
                    "merged_block_id": str(payload.other_block_id),
                    "original_filename": document.original_filename,
                    "username": current_user.username,
                },
            )
        )
        document.status = "review_required"
        await mark_translations_stale(
            session,
            document.id,
            [target.id, payload.other_block_id],
        )
        await session.commit()
        return block_payload(target, [*target_fragments, *other_fragments])


@router.post("/api/documents/{document_id}/blocks/{block_id}/split")
async def split_block(
    document_id: UUID,
    block_id: UUID,
    payload: SplitBlock,
    current_user: CurrentUser,
) -> dict:
    async with SessionLocal() as session:
        document = await owned_document(session, document_id, current_user.id)
        block = await session.scalar(
            select(DocumentBlock)
            .where(
                DocumentBlock.document_id == document.id,
                DocumentBlock.id == block_id,
            )
            .with_for_update()
        )
        if block is None:
            raise HTTPException(status_code=404, detail="Block not found")
        if payload.offset >= len(block.current_text):
            raise HTTPException(status_code=422, detail="Invalid split offset")

        before_text = block.current_text
        first_text = before_text[: payload.offset].rstrip()
        second_text = before_text[payload.offset :].lstrip()
        if not first_text or not second_text:
            raise HTTPException(status_code=422, detail="Split creates an empty block")
        await session.execute(
            update(DocumentBlock)
            .where(
                DocumentBlock.document_id == document.id,
                DocumentBlock.sort_order > block.sort_order,
            )
            .values(sort_order=DocumentBlock.sort_order + 1)
        )
        block.current_text = first_text
        block.revision += 1
        new_block = DocumentBlock(
            document_id=document.id,
            source_job_id=block.source_job_id,
            block_key=f"{block.block_key}-split-{uuid4().hex[:8]}",
            sort_order=block.sort_order + 1,
            anchor_page_index=block.anchor_page_index,
            block_type=block.block_type,
            role=block.role,
            original_text=second_text,
            current_text=second_text,
            editable=True,
            level=block.level,
        )
        session.add(new_block)
        await session.flush()
        session.add(
            BlockRevision(
                document_block_id=block.id,
                user_id=current_user.id,
                revision=block.revision,
                action="split",
                before_text=before_text,
                after_text=first_text,
                before_type=block.block_type,
                after_type=block.block_type,
                revision_metadata={
                    "new_block_id": str(new_block.id),
                    "username": current_user.username,
                },
            )
        )
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="document_block_split",
                event_metadata={
                    "block_id": str(block.id),
                    "new_block_id": str(new_block.id),
                    "original_filename": document.original_filename,
                    "username": current_user.username,
                },
            )
        )
        document.status = "review_required"
        await mark_translations_stale(session, document.id, [block.id, new_block.id])
        fragments = (
            await session.scalars(
                select(BlockFragment)
                .where(BlockFragment.document_block_id == block.id)
                .order_by(BlockFragment.fragment_index)
            )
        ).all()
        await session.commit()
        return {
            "first": block_payload(block, list(fragments)),
            "second": block_payload(new_block, []),
        }


def reviewed_markdown_name(_revision: int) -> str:
    return "reviewed.md"


def reviewed_markdown_path(document: Document, revision: int) -> Path:
    document_dir = Path(document.storage_key).parents[1].as_posix()
    return stored_path(
        get_settings().document_storage_root,
        f"{document_dir}/review/{reviewed_markdown_name(revision)}",
    )


def resolved_reviewed_markdown_path(document: Document, revision: int) -> Path:
    target = reviewed_markdown_path(document, revision)
    if target.is_file():
        return target
    document_dir = Path(document.storage_key).parents[1].as_posix()
    versioned_target = stored_path(
        get_settings().document_storage_root,
        f"{document_dir}/review/reviewed_v{revision - 1}.md",
    )
    if revision > 1 and versioned_target.is_file():
        return versioned_target
    legacy_target = stored_path(
        get_settings().document_storage_root,
        f"{document_dir}/review/revision-{revision}/reviewed.md",
    )
    return legacy_target if legacy_target.is_file() else target


async def reviewed_markdown_exists(
    session: AsyncSession,
    document: Document,
    revision: int,
) -> bool:
    """Evidence that the current source revision produced ``reviewed.md``.

    A file from an older revision is not evidence that later edits were reviewed.
    """
    if not resolved_reviewed_markdown_path(document, revision).is_file():
        return False
    reviewed_event = await session.scalar(
        select(AuditEvent.id).where(
            AuditEvent.document_id == document.id,
            AuditEvent.event_type == "extraction_review_completed",
            AuditEvent.event_metadata["revision"].astext == str(revision),
        )
    )
    return reviewed_event is not None


def build_zip(entries: list[tuple[str, Path | str]]) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, content in entries:
            if isinstance(content, Path):
                archive.write(content, name)
            else:
                archive.writestr(name, content)
    return output.getvalue()


@router.post("/api/documents/{document_id}/review/complete")
async def complete_extraction_review(
    document_id: UUID,
    current_user: CurrentUser,
) -> dict:
    async with SessionLocal() as session:
        document = await owned_document(session, document_id, current_user.id)
        blocks = (
            await session.scalars(
                select(DocumentBlock)
                .where(DocumentBlock.document_id == document.id)
                .order_by(DocumentBlock.sort_order)
            )
        ).all()
        if not blocks:
            raise HTTPException(status_code=409, detail="Extraction is not available")
        revision = await source_revision(session, document.id)
        target = reviewed_markdown_path(document, revision)
        created = not target.is_file()
        temporary = target.with_suffix(".writing")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(build_markdown(blocks), encoding="utf-8")
        os.replace(temporary, target)

        if document.status == "review_required":
            document.status = "reviewed"
        session.add(
            AuditEvent(
                user_id=current_user.id,
                project_id=document.project_id,
                document_id=document.id,
                event_type="extraction_review_completed",
                event_metadata={
                    "revision": revision,
                    "filename": reviewed_markdown_name(revision),
                    "original_filename": document.original_filename,
                    "username": current_user.username,
                    "success": True,
                },
            )
        )
        if document.processing_mode == "automatic" and document.target_language:
            translation = await create_translation(
                session,
                document,
                document.target_language,
            )
            active_job = await session.scalar(
                select(ProcessingJob.id).where(
                    ProcessingJob.translation_id == translation.id,
                    ProcessingJob.status.in_(["queued", "running"]),
                )
            )
            if active_job is None and translation.status == "queued":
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
                        event_type="translation_queued",
                        event_metadata={
                            "translation_id": str(translation.id),
                            "source_language": translation.source_language,
                            "target_language": translation.target_language,
                            "source": "automatic_source_review",
                            "success": True,
                        },
                    )
                )
        try:
            await session.commit()
        except Exception:
            if created:
                target.unlink(missing_ok=True)
            raise
    return {"status": document.status, "revision": revision}


@router.get("/api/documents/{document_id}/exports/reviewed.md")
async def download_reviewed_markdown(
    document_id: UUID,
    current_user: CurrentUser,
    include_headers_footers: Annotated[bool, Query()] = False,
) -> Response:
    async with SessionLocal() as session:
        document = await owned_document(session, document_id, current_user.id)
        revision = await source_revision(session, document.id)
        blocks = (
            (
                await session.scalars(
                    select(DocumentBlock)
                    .where(DocumentBlock.document_id == document.id)
                    .order_by(DocumentBlock.sort_order)
                )
            ).all()
            if include_headers_footers
            else []
        )
        target = resolved_reviewed_markdown_path(document, revision)
        if not await reviewed_markdown_exists(session, document, revision):
            raise HTTPException(status_code=409, detail="Review is not complete")
    await record_download(current_user.id, document.id, "reviewed_markdown")
    filename = f"{Path(document.original_filename).stem}.{reviewed_markdown_name(revision)}"
    if include_headers_footers:
        return Response(
            content=build_markdown(blocks, include_headers_footers=True),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": (
                    f"attachment; filename*=UTF-8''{quote(filename)}"
                )
            },
        )
    return FileResponse(
        target,
        media_type="text/markdown; charset=utf-8",
        filename=filename,
    )


@router.get("/api/documents/{document_id}/exports/archive.zip")
async def download_document_archive(
    document_id: UUID,
    files: Annotated[list[str], Query(alias="file")],
    current_user: CurrentUser,
    include_headers_footers: Annotated[bool, Query()] = False,
) -> Response:
    selected = list(dict.fromkeys(files))
    if not selected:
        raise HTTPException(status_code=422, detail="Select at least one file")

    async with SessionLocal() as session:
        document = await owned_document(session, document_id, current_user.id)
        revision = await source_revision(session, document.id)
        folder = Path(document.original_filename).stem
        language_names = {"sv": "Swedish", "en": "English", "ko": "Korean"}
        entries: list[tuple[str, Path | str]] = []
        for item in selected:
            if item == "original":
                original = stored_path(
                    get_settings().document_storage_root,
                    document.storage_key,
                )
                if not original.is_file():
                    raise HTTPException(status_code=404, detail="PDF file not found")
                entries.append((f"{folder}/{document.original_filename}", original))
                continue
            if item == "reviewed":
                reviewed = resolved_reviewed_markdown_path(document, revision)
                if not await reviewed_markdown_exists(session, document, revision):
                    raise HTTPException(
                        status_code=409,
                        detail="Review is not complete",
                    )
                if include_headers_footers:
                    blocks = (
                        await session.scalars(
                            select(DocumentBlock)
                            .where(DocumentBlock.document_id == document.id)
                            .order_by(DocumentBlock.sort_order)
                        )
                    ).all()
                    entries.append(
                        (
                            f"{folder}/reviewed.md",
                            build_markdown(blocks, include_headers_footers=True),
                        )
                    )
                    continue
                entries.append((f"{folder}/reviewed.md", reviewed))
                continue
            if item == "reviewed-json":
                payload = await extraction_payload(document.id, current_user.id)
                entries.append(
                    (
                        f"{folder}/{language_names[document.source_language]}.json",
                        json.dumps(payload, ensure_ascii=False, indent=2),
                    )
                )
                continue
            json_translation = item.startswith("translation-json:")
            markdown_translation = item.startswith("translation:")
            if not json_translation and not markdown_translation:
                raise HTTPException(status_code=422, detail="Invalid file selection")
            try:
                translation_id = UUID(
                    item.removeprefix(
                        "translation-json:" if json_translation else "translation:"
                    )
                )
            except ValueError as error:
                raise HTTPException(
                    status_code=422,
                    detail="Invalid translation selection",
                ) from error
            translation = await session.scalar(
                select(DocumentTranslation).where(
                    DocumentTranslation.id == translation_id,
                    DocumentTranslation.document_id == document.id,
                )
            )
            if translation is None:
                raise HTTPException(status_code=404, detail="Translation not found")
            language_name = (
                f"{language_names[translation.source_language]}-to-"
                f"{language_names[translation.target_language]}"
            )
            if json_translation:
                payload = await translation_payload(translation.id, current_user.id)
                entries.append(
                    (
                        f"{folder}/{language_name}.json",
                        json.dumps(payload, ensure_ascii=False, indent=2),
                    )
                )
                continue
            if translation.status != "completed":
                raise HTTPException(
                    status_code=409,
                    detail="Translation review is not complete",
                )
            if include_headers_footers and await missing_auxiliary_rows(
                session, translation
            ):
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
            entries.append(
                (
                    f"{folder}/{language_name}.md",
                    build_translated_markdown(blocks, include_headers_footers),
                )
            )

    content = await run_in_threadpool(build_zip, entries)
    await record_download(current_user.id, document_id, "archive_zip")
    filename = quote(f"{folder}.zip")
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )
