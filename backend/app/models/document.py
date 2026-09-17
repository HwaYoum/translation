from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint(
            "source_language IN ('sv', 'en', 'ko')",
            name="ck_documents_source_language",
        ),
        CheckConstraint(
            "processing_mode IN ('review_first', 'automatic')",
            name="ck_documents_processing_mode",
        ),
        CheckConstraint(
            "target_language IS NULL OR target_language IN ('sv', 'en', 'ko')",
            name="ck_documents_target_language",
        ),
        CheckConstraint(
            "processing_mode != 'automatic' OR target_language IS NOT NULL",
            name="ck_documents_automatic_target_language",
        ),
        CheckConstraint(
            "target_language IS NULL OR target_language != source_language",
            name="ck_documents_distinct_languages",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    owner_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    project_id: Mapped[UUID | None] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_language: Mapped[str] = mapped_column(
        String(16),
        default="sv",
        server_default="sv",
        nullable=False,
    )
    processing_mode: Mapped[str] = mapped_column(
        String(32),
        default="review_first",
        server_default="review_first",
        nullable=False,
    )
    target_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        default="uploaded",
        server_default="uploaded",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        index=True,
        nullable=True,
    )
