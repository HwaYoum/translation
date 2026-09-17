from uuid import UUID, uuid4

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base


class BlockFragment(Base):
    __tablename__ = "block_fragments"
    __table_args__ = (
        CheckConstraint("page_index >= 0", name="ck_block_fragments_page"),
        CheckConstraint("fragment_index >= 0", name="ck_block_fragments_index"),
        UniqueConstraint(
            "document_block_id",
            "fragment_index",
            name="uq_block_fragments_order",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), primary_key=True, default=uuid4
    )
    document_block_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("document_blocks.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    page_index: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    fragment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    needs_review: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
