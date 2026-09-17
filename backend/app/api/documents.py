from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from backend.app.api.auth import get_current_user
from backend.app.api.projects import owned_project
from backend.app.core.config import get_settings
from backend.app.db.session import SessionLocal
from backend.app.models import AuditEvent, Document, ProcessingJob, User
from backend.app.services.audit_logging import record_download, require_admin
from backend.app.services.document_storage import (
    InvalidPDFError,
    PDFTooLargeError,
    remove_stored_pdf,
    store_pdf,
    stored_path,
)

router = APIRouter(tags=["documents"])

LanguageCode = Literal["sv", "en", "ko"]
ProcessingMode = Literal["review_first", "automatic"]


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_id: UUID
    project_id: UUID | None
    original_filename: str
    sha256: str
    page_count: int | None
    source_language: str
    processing_mode: str
    target_language: str | None
    status: str
    created_at: datetime
    updated_at: datetime


class DeleteDocumentsRequest(BaseModel):
    document_ids: list[UUID] = Field(min_length=1, max_length=100)


class ArchivedDocumentResponse(BaseModel):
    id: UUID
    owner_id: UUID
    owner_username: str
    original_filename: str
    page_count: int | None
    source_language: str
    status: str
    created_at: datetime
    deleted_at: datetime


def original_filename(filename: str | None) -> str:
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or len(name) > 255:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid filename",
        )
    return name


async def owned_document(
    session: AsyncSession,
    document_id: UUID,
    owner_id: UUID,
) -> Document:
    document = await session.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.owner_id == owner_id,
            Document.deleted_at.is_(None),
        )
    )
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return document


async def create_document(
    *,
    current_user: User,
    file: UploadFile,
    project_id: UUID | None,
    processing_mode: ProcessingMode,
    source_language: LanguageCode,
    target_language: LanguageCode | None,
) -> Document:
    if processing_mode == "automatic" and target_language is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Target language is required for automatic processing",
        )
    if processing_mode == "review_first" and target_language is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Target language is selected after review",
        )
    if target_language == source_language:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Source and target languages must differ",
        )

    settings = get_settings()
    filename = original_filename(file.filename)
    document_id = uuid4()
    storage_container_id = project_id or current_user.id

    async with SessionLocal() as session:
        if project_id is not None:
            await owned_project(session, project_id, current_user.id)
        try:
            stored = await run_in_threadpool(
                store_pdf,
                file.file,
                settings.document_storage_root,
                storage_container_id,
                document_id,
                settings.max_pdf_bytes,
            )
        except InvalidPDFError as error:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="Only PDF files are supported",
            ) from error
        except PDFTooLargeError as error:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="PDF exceeds the configured size limit",
            ) from error

        document = Document(
            id=document_id,
            owner_id=current_user.id,
            project_id=project_id,
            original_filename=filename,
            storage_key=stored.storage_key,
            sha256=stored.sha256,
            processing_mode=processing_mode,
            source_language=source_language,
            target_language=target_language,
        )
        try:
            session.add(document)
            await session.flush()
            session.add(ProcessingJob(document_id=document_id, job_type="extract"))
            session.add(
                AuditEvent(
                    user_id=current_user.id,
                    project_id=project_id,
                    document_id=document_id,
                    event_type="document_uploaded",
                    event_metadata={
                        "original_filename": filename,
                        "sha256": stored.sha256,
                        "processing_mode": processing_mode,
                        "source_language": source_language,
                        "target_language": target_language,
                        "success": True,
                    },
                )
            )
            await session.commit()
        except Exception:
            await session.rollback()
            await run_in_threadpool(
                remove_stored_pdf,
                stored.path,
                settings.document_storage_root,
            )
            raise
        await session.refresh(document)
        return document


@router.post(
    "/api/documents",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_owned_document(
    current_user: Annotated[User, Depends(get_current_user)],
    file: Annotated[UploadFile, File()],
    processing_mode: Annotated[ProcessingMode, Form()] = "review_first",
    source_language: Annotated[LanguageCode, Form()] = "sv",
    target_language: Annotated[LanguageCode | None, Form()] = None,
) -> Document:
    return await create_document(
        current_user=current_user,
        file=file,
        project_id=None,
        processing_mode=processing_mode,
        source_language=source_language,
        target_language=target_language,
    )


@router.get("/api/documents", response_model=list[DocumentResponse])
async def list_owned_documents(
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[Document]:
    async with SessionLocal() as session:
        documents = await session.scalars(
            select(Document)
            .where(
                Document.owner_id == current_user.id,
                Document.deleted_at.is_(None),
            )
            .order_by(Document.created_at.desc())
        )
        return list(documents)


@router.post("/api/documents/delete")
async def delete_owned_documents(
    payload: DeleteDocumentsRequest,
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, int]:
    document_ids = list(dict.fromkeys(payload.document_ids))
    async with SessionLocal() as session:
        documents = list(
            await session.scalars(
                select(Document)
                .where(
                    Document.id.in_(document_ids),
                    Document.owner_id == current_user.id,
                    Document.deleted_at.is_(None),
                )
                .with_for_update()
            )
        )
        if len(documents) != len(document_ids):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document not found",
            )
        running_job = await session.scalar(
            select(ProcessingJob.id).where(
                ProcessingJob.document_id.in_(document_ids),
                ProcessingJob.status == "running",
            )
        )
        if running_job is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A selected document is currently processing",
            )

        deleted_at = datetime.now(UTC)
        await session.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.document_id.in_(document_ids),
                ProcessingJob.status == "queued",
            )
            .values(
                status="cancelled",
                completed_at=deleted_at,
                error_message="Document archived by owner",
            )
        )
        for document in documents:
            document.deleted_at = deleted_at
            session.add(
                AuditEvent(
                    user_id=current_user.id,
                    project_id=document.project_id,
                    document_id=document.id,
                    event_type="document_deleted",
                    event_metadata={
                        "document_id": str(document.id),
                        "original_filename": document.original_filename,
                        "storage_key": document.storage_key,
                        "deleted_at": deleted_at.isoformat(),
                        "retention": "admin_archive",
                        "success": True,
                    },
                )
            )
        await session.commit()
    return {"deleted": len(documents)}


@router.get(
    "/api/admin/documents/archived",
    response_model=list[ArchivedDocumentResponse],
)
async def list_archived_documents(
    current_user: Annotated[User, Depends(get_current_user)],
    request: Request,
) -> list[dict]:
    await require_admin(current_user, request, "archived_documents")
    async with SessionLocal() as session:
        rows = (
            await session.execute(
                select(Document, User.username)
                .join(User, User.id == Document.owner_id)
                .where(Document.deleted_at.is_not(None))
                .order_by(Document.deleted_at.desc())
            )
        ).all()
    return [
        {
            "id": document.id,
            "owner_id": document.owner_id,
            "owner_username": username,
            "original_filename": document.original_filename,
            "page_count": document.page_count,
            "source_language": document.source_language,
            "status": document.status,
            "created_at": document.created_at,
            "deleted_at": document.deleted_at,
        }
        for document, username in rows
    ]


@router.get("/api/admin/documents/{document_id}/file")
async def download_archived_document_file(
    document_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    request: Request,
) -> FileResponse:
    await require_admin(current_user, request, "archived_document_file")
    settings = get_settings()
    async with SessionLocal() as session:
        document = await session.scalar(
            select(Document).where(
                Document.id == document_id,
                Document.deleted_at.is_not(None),
            )
        )
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    path = stored_path(settings.document_storage_root, document.storage_key)
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file not found")
    await record_download(current_user.id, document.id, "archived_original_pdf")
    return FileResponse(
        Path(path),
        media_type="application/pdf",
        filename=document.original_filename,
    )


@router.post(
    "/api/projects/{project_id}/documents",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    project_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    file: Annotated[UploadFile, File()],
    processing_mode: Annotated[ProcessingMode, Form()] = "review_first",
    source_language: Annotated[LanguageCode, Form()] = "sv",
    target_language: Annotated[LanguageCode | None, Form()] = None,
) -> Document:
    return await create_document(
        current_user=current_user,
        file=file,
        project_id=project_id,
        processing_mode=processing_mode,
        source_language=source_language,
        target_language=target_language,
    )


@router.get(
    "/api/projects/{project_id}/documents",
    response_model=list[DocumentResponse],
)
async def list_documents(
    project_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[Document]:
    async with SessionLocal() as session:
        await owned_project(session, project_id, current_user.id)
        documents = await session.scalars(
            select(Document)
            .where(
                Document.project_id == project_id,
                Document.deleted_at.is_(None),
            )
            .order_by(Document.created_at.desc())
        )
        return list(documents)


@router.get("/api/documents/{document_id}", response_model=DocumentResponse)
async def get_document(
    document_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Document:
    async with SessionLocal() as session:
        return await owned_document(session, document_id, current_user.id)


@router.get("/api/documents/{document_id}/file")
async def get_document_file(
    document_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    download: Annotated[bool, Query()] = False,
) -> FileResponse:
    settings = get_settings()
    async with SessionLocal() as session:
        document = await owned_document(session, document_id, current_user.id)
        path = stored_path(settings.document_storage_root, document.storage_key)

    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file not found")
    # The workspace renders this same URL for PDF preview; only the explicit
    # download flag counts as a download.
    if download:
        await record_download(current_user.id, document_id, "original_pdf")
    return FileResponse(Path(path), media_type="application/pdf")
