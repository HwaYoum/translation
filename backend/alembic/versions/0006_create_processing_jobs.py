"""Add document processing options and processing jobs.

Revision ID: 0006
Revises: 0005
Create Date: 2026-08-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "processing_mode",
            sa.String(length=32),
            server_default="review_first",
            nullable=False,
        ),
    )
    op.add_column(
        "documents",
        sa.Column("target_language", sa.String(length=16), nullable=True),
    )
    op.create_check_constraint(
        "ck_documents_source_language",
        "documents",
        "source_language IN ('sv', 'en', 'ko')",
    )
    op.create_check_constraint(
        "ck_documents_processing_mode",
        "documents",
        "processing_mode IN ('review_first', 'automatic')",
    )
    op.create_check_constraint(
        "ck_documents_target_language",
        "documents",
        "target_language IS NULL OR target_language IN ('sv', 'en', 'ko')",
    )
    op.create_check_constraint(
        "ck_documents_automatic_target_language",
        "documents",
        "processing_mode != 'automatic' OR target_language IS NOT NULL",
    )
    op.create_check_constraint(
        "ck_documents_distinct_languages",
        "documents",
        "target_language IS NULL OR target_language != source_language",
    )

    op.create_table(
        "processing_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default="queued",
            nullable=False,
        ),
        sa.Column("external_task_id", sa.String(length=255), nullable=True),
        sa.Column("progress", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "job_type IN ('extract', 'translate_sv', 'translate_en', 'translate_ko')",
            name="ck_processing_jobs_job_type",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="ck_processing_jobs_status",
        ),
        sa.CheckConstraint(
            "progress BETWEEN 0 AND 100",
            name="ck_processing_jobs_progress",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0",
            name="ck_processing_jobs_attempt_count",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_processing_jobs_document_id",
        "processing_jobs",
        ["document_id"],
    )
    op.create_index(
        "ix_processing_jobs_status_created_at",
        "processing_jobs",
        ["status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_processing_jobs_status_created_at", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_document_id", table_name="processing_jobs")
    op.drop_table("processing_jobs")

    op.drop_constraint("ck_documents_distinct_languages", "documents", type_="check")
    op.drop_constraint(
        "ck_documents_automatic_target_language",
        "documents",
        type_="check",
    )
    op.drop_constraint("ck_documents_target_language", "documents", type_="check")
    op.drop_constraint("ck_documents_processing_mode", "documents", type_="check")
    op.drop_constraint("ck_documents_source_language", "documents", type_="check")
    op.drop_column("documents", "target_language")
    op.drop_column("documents", "processing_mode")
