"""Create translation tables.

Revision ID: 0008
Revises: 0007
Create Date: 2026-08-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_translations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_language", sa.String(length=16), nullable=False),
        sa.Column("source_revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="queued", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "target_language IN ('sv', 'en', 'ko')",
            name="ck_document_translations_language",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'review_required', 'completed', 'failed', 'stale')",
            name="ck_document_translations_status",
        ),
        sa.CheckConstraint(
            "source_revision >= 1", name="ck_document_translations_revision"
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "document_id",
            "target_language",
            "source_revision",
            name="uq_document_translations_revision",
        ),
    )
    op.create_index(
        "ix_document_translations_document_id",
        "document_translations",
        ["document_id"],
    )

    op.create_table(
        "translation_blocks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("translation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_block_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_revision", sa.Integer(), nullable=False),
        sa.Column("source_text", sa.Text(), nullable=False),
        sa.Column("translated_text", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "is_user_edited", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'stale')",
            name="ck_translation_blocks_status",
        ),
        sa.CheckConstraint(
            "source_revision >= 1", name="ck_translation_blocks_revision"
        ),
        sa.CheckConstraint(
            "attempt_count >= 0", name="ck_translation_blocks_attempts"
        ),
        sa.ForeignKeyConstraint(
            ["source_block_id"], ["document_blocks.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["translation_id"], ["document_translations.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "translation_id",
            "source_block_id",
            name="uq_translation_blocks_source",
        ),
    )
    op.create_index(
        "ix_translation_blocks_source_block_id",
        "translation_blocks",
        ["source_block_id"],
    )
    op.create_index(
        "ix_translation_blocks_translation_id",
        "translation_blocks",
        ["translation_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_translation_blocks_translation_id", table_name="translation_blocks")
    op.drop_index("ix_translation_blocks_source_block_id", table_name="translation_blocks")
    op.drop_table("translation_blocks")
    op.drop_index(
        "ix_document_translations_document_id", table_name="document_translations"
    )
    op.drop_table("document_translations")
