"""Add GPU wait detail to processing jobs.

Revision ID: 0012
Revises: 0011
Create Date: 2026-08-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("processing_jobs", sa.Column("status_detail", sa.String(40), nullable=True))
    op.create_check_constraint(
        "ck_processing_jobs_status_detail",
        "processing_jobs",
        "status_detail IS NULL OR status_detail IN ('gpu_reserved', 'model_starting', 'gpu_manager_unavailable')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_processing_jobs_status_detail", "processing_jobs", type_="check")
    op.drop_column("processing_jobs", "status_detail")
