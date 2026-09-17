"""Include source language in direct translation identity.

Revision ID: 0010
Revises: 0009
Create Date: 2026-08-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index(
        "uq_document_translations_direct",
        table_name="document_translations",
    )
    op.create_index(
        "uq_document_translations_direct",
        "document_translations",
        ["document_id", "source_language", "target_language", "source_revision"],
        unique=True,
        postgresql_where=sa.text("source_translation_id IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_document_translations_direct",
        table_name="document_translations",
    )
    op.create_index(
        "uq_document_translations_direct",
        "document_translations",
        ["document_id", "target_language", "source_revision"],
        unique=True,
        postgresql_where=sa.text("source_translation_id IS NULL"),
    )
