from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class PlannerItem:
    key: str
    source_block_id: str
    sort_order: int
    source_text: str
    source_revision: int
    block_type: str
    role: str
    page_index: int
    status: str
    is_user_edited: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_symbol_or_number_only(text: str) -> bool:
    stripped = text.strip()
    return bool(stripped) and not any(character.isalpha() for character in stripped)


def needs_translation(item: PlannerItem) -> bool:
    return (
        item.status in {"queued", "failed", "running"}
        and not item.is_user_edited
        and item.block_type != "page_number"
    )
