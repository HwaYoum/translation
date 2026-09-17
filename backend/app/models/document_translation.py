from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class DocumentTranslation(Base):
    __tablename__ = "document_translations"
    __table_args__ = (
        CheckConstraint(
            "target_language IN ('sv', 'en', 'ko')",
            name="ck_document_translations_language",
        ),
        CheckConstraint(
            "source_language IN ('sv', 'en', 'ko')",
            name="ck_document_translations_source_language",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'review_required', 'completed', 'failed', 'stale')",
            name="ck_document_translations_status",
        ),
        CheckConstraint(
            "source_revision >= 1", name="ck_document_translations_revision"
        ),
        Index(
            "uq_document_translations_direct",
            "document_id",
            "source_language",
            "target_language",
            "source_revision",
            unique=True,
            postgresql_where=text("source_translation_id IS NULL"),
        ),
        Index(
            "uq_document_translations_chained",
            "source_translation_id",
            "target_language",
            unique=True,
            postgresql_where=text("source_translation_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    document_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    source_language: Mapped[str] = mapped_column(String(16), nullable=False)
    source_translation_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("document_translations.id", ondelete="CASCADE"),
        nullable=True,
    )
    target_language: Mapped[str] = mapped_column(String(16), nullable=False)
    source_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default="queued", server_default="queued", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
