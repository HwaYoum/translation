"""Add direct document ownership and optional project grouping.

Revision ID: 0005
Revises: 0004
Create Date: 2026-08-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.execute(
        """
        UPDATE documents
        SET owner_id = projects.owner_id
        FROM projects
        WHERE documents.project_id = projects.id
        """
    )
    op.alter_column("documents", "owner_id", nullable=False)
    op.create_foreign_key(
        "fk_documents_owner_id_users",
        "documents",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_documents_owner_id", "documents", ["owner_id"])

    op.drop_constraint(
        "fk_documents_project_id_projects",
        "documents",
        type_="foreignkey",
    )
    op.alter_column("documents", "project_id", nullable=True)
    op.create_foreign_key(
        "fk_documents_project_id_projects",
        "documents",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    connection = op.get_bind()
    unassigned_count = connection.scalar(
        sa.text("SELECT count(*) FROM documents WHERE project_id IS NULL")
    )
    if unassigned_count:
        raise RuntimeError("Assign every document to a project before downgrading 0005")

    op.drop_constraint(
        "fk_documents_project_id_projects",
        "documents",
        type_="foreignkey",
    )
    op.alter_column("documents", "project_id", nullable=False)
    op.create_foreign_key(
        "fk_documents_project_id_projects",
        "documents",
        "projects",
        ["project_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.drop_index("ix_documents_owner_id", table_name="documents")
    op.drop_constraint(
        "fk_documents_owner_id_users",
        "documents",
        type_="foreignkey",
    )
    op.drop_column("documents", "owner_id")
