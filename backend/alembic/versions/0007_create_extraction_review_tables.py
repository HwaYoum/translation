"""Create extraction review tables.

Revision ID: 0007
Revises: 0006
Create Date: 2026-08-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_blocks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("block_key", sa.String(length=64), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("anchor_page_index", sa.Integer(), nullable=False),
        sa.Column("block_type", sa.String(length=32), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("original_text", sa.Text(), nullable=False),
        sa.Column("current_text", sa.Text(), nullable=False),
        sa.Column("editable", sa.Boolean(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=True),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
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
        sa.CheckConstraint("anchor_page_index >= 0", name="ck_document_blocks_page"),
        sa.CheckConstraint("sort_order >= 0", name="ck_document_blocks_sort_order"),
        sa.CheckConstraint("revision >= 1", name="ck_document_blocks_revision"),
        sa.CheckConstraint(
            "role IN ('content', 'discarded')", name="ck_document_blocks_role"
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["source_job_id"], ["processing_jobs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id", "block_key", name="uq_document_blocks_key"),
    )
    op.create_index(
        "ix_document_blocks_document_id", "document_blocks", ["document_id"]
    )
    op.create_index(
        "ix_document_blocks_source_job_id", "document_blocks", ["source_job_id"]
    )
    op.create_index(
        "ix_document_blocks_document_sort",
        "document_blocks",
        ["document_id", "sort_order"],
    )

    op.create_table(
        "block_fragments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "document_block_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column("page_index", sa.Integer(), nullable=False),
        sa.Column("fragment_index", sa.Integer(), nullable=False),
        sa.Column("bbox", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "needs_review", sa.Boolean(), server_default="false", nullable=False
        ),
        sa.CheckConstraint("page_index >= 0", name="ck_block_fragments_page"),
        sa.CheckConstraint("fragment_index >= 0", name="ck_block_fragments_index"),
        sa.ForeignKeyConstraint(
            ["document_block_id"], ["document_blocks.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "document_block_id", "fragment_index", name="uq_block_fragments_order"
        ),
    )
    op.create_index(
        "ix_block_fragments_document_block_id",
        "block_fragments",
        ["document_block_id"],
    )
    op.create_index("ix_block_fragments_page_index", "block_fragments", ["page_index"])

    op.create_table(
        "block_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "document_block_id", postgresql.UUID(as_uuid=True), nullable=False
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("before_text", sa.Text(), nullable=True),
        sa.Column("after_text", sa.Text(), nullable=True),
        sa.Column("before_type", sa.String(length=32), nullable=True),
        sa.Column("after_type", sa.String(length=32), nullable=True),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["document_block_id"], ["document_blocks.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_block_revisions_document_block_id",
        "block_revisions",
        ["document_block_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_block_revisions_document_block_id", table_name="block_revisions")
    op.drop_table("block_revisions")
    op.drop_index("ix_block_fragments_page_index", table_name="block_fragments")
    op.drop_index(
        "ix_block_fragments_document_block_id", table_name="block_fragments"
    )
    op.drop_table("block_fragments")
    op.drop_index("ix_document_blocks_document_sort", table_name="document_blocks")
    op.drop_index("ix_document_blocks_source_job_id", table_name="document_blocks")
    op.drop_index("ix_document_blocks_document_id", table_name="document_blocks")
    op.drop_table("document_blocks")
