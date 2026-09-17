"""Add translation lineage and job linkage.

Revision ID: 0009
Revises: 0008
Create Date: 2026-08-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "document_translations",
        sa.Column("source_language", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "document_translations",
        sa.Column(
            "source_translation_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        "fk_document_translations_source_translation_id",
        "document_translations",
        "document_translations",
        ["source_translation_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.execute(
        "UPDATE document_translations AS translation "
        "SET source_language = document.source_language "
        "FROM documents AS document "
        "WHERE document.id = translation.document_id"
    )
    op.alter_column("document_translations", "source_language", nullable=False)
    op.create_check_constraint(
        "ck_document_translations_source_language",
        "document_translations",
        "source_language IN ('sv', 'en', 'ko')",
    )
    op.drop_constraint(
        "uq_document_translations_revision",
        "document_translations",
        type_="unique",
    )
    op.create_index(
        "uq_document_translations_direct",
        "document_translations",
        ["document_id", "target_language", "source_revision"],
        unique=True,
        postgresql_where=sa.text("source_translation_id IS NULL"),
    )
    op.create_index(
        "uq_document_translations_chained",
        "document_translations",
        ["source_translation_id", "target_language"],
        unique=True,
        postgresql_where=sa.text("source_translation_id IS NOT NULL"),
    )

    op.add_column(
        "processing_jobs",
        sa.Column("translation_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_processing_jobs_translation_id",
        "processing_jobs",
        "document_translations",
        ["translation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_processing_jobs_translation_id",
        "processing_jobs",
        ["translation_id"],
    )
    op.execute(
        "UPDATE processing_jobs AS job "
        "SET translation_id = ("
        "SELECT translation.id FROM document_translations AS translation "
        "WHERE translation.document_id = job.document_id "
        "AND translation.target_language = replace(job.job_type, 'translate_', '') "
        "ORDER BY translation.created_at DESC LIMIT 1"
        ") WHERE job.status IN ('queued', 'running') "
        "AND job.job_type LIKE 'translate_%'"
    )


def downgrade() -> None:
    op.drop_index("ix_processing_jobs_translation_id", table_name="processing_jobs")
    op.drop_constraint(
        "fk_processing_jobs_translation_id",
        "processing_jobs",
        type_="foreignkey",
    )
    op.drop_column("processing_jobs", "translation_id")

    op.drop_index(
        "uq_document_translations_chained",
        table_name="document_translations",
    )
    op.drop_index(
        "uq_document_translations_direct",
        table_name="document_translations",
    )
    op.create_unique_constraint(
        "uq_document_translations_revision",
        "document_translations",
        ["document_id", "target_language", "source_revision"],
    )
    op.drop_constraint(
        "ck_document_translations_source_language",
        "document_translations",
        type_="check",
    )
    op.drop_constraint(
        "fk_document_translations_source_translation_id",
        "document_translations",
        type_="foreignkey",
    )
    op.drop_column("document_translations", "source_translation_id")
    op.drop_column("document_translations", "source_language")
