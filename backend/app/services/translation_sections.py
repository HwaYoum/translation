from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Literal

from backend.app.services.translation_units import (
    PlannerItem,
    is_symbol_or_number_only,
)

MaterialType = Literal[
    "judgment",
    "prior_judgment",
    "defence_submission",
    "prosecution_submission",
    "evidence",
    "instructions",
    "correspondence",
    "other",
    "unknown",
]
SectionType = Literal["body", "appendix"]

_HEADING = re.compile(
    r"(?:bilaga|bilage|bilagor|appendix|appendices)"
    r"(?:\s*[-.:]?\s*(?:[A-ZÅÄÖ]|\d+|[IVXLCDM]+))?",
    re.IGNORECASE,
)
_CONTEXT_EXCLUDED_TYPES = {"page_header", "page_footer", "page_number"}


@dataclass(frozen=True)
class SectionPlan:
    key: str
    order: int
    section_type: SectionType
    heading: str | None
    items: tuple[PlannerItem, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "order": self.order,
            "sectionType": self.section_type,
            "heading": self.heading,
            "itemKeys": [item.key for item in self.items],
            "pageIndices": sorted({item.page_index for item in self.items}),
        }


@dataclass(frozen=True)
class ContextSourceSelection:
    section_key: str
    selected_page_indices: tuple[int, ...]
    selected_block_keys: tuple[str, ...]
    rejected_pages: tuple[dict[str, object], ...]
    source_text: str
    truncated: bool
    warnings: tuple[dict[str, object], ...]
    page_decisions: tuple[dict[str, object], ...] = ()

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def _normalize_heading(text: str) -> str:
    normalized = text.replace("\xa0", " ").strip()
    normalized = re.sub(r"^#{1,6}\s*", "", normalized)
    for marker in ("**", "__", "*", "_"):
        if normalized.startswith(marker) and normalized.endswith(marker):
            normalized = normalized[len(marker) : -len(marker)].strip()
            break
    return re.sub(r"\s+", " ", normalized).strip()


def appendix_heading(text: str) -> str | None:
    normalized = _normalize_heading(text)
    if not normalized:
        return None
    if _HEADING.fullmatch(normalized):
        return normalized
    # MinerU sometimes merges an appendix cover stamp ("Bilaga 1") with the
    # unrelated administrative lines below it (page/case/handler stamps)
    # into a single block. Fall back to matching the first line alone.
    first_line = _normalize_heading(text.splitlines()[0])
    return first_line if first_line and _HEADING.fullmatch(first_line) else None


def plan_sections(items: Sequence[PlannerItem]) -> tuple[SectionPlan, ...]:
    ordered = tuple(
        item
        for item in sorted(items, key=lambda value: (value.sort_order, value.key))
        if item.source_text.strip()
    )
    sections: list[SectionPlan] = []
    current_items: list[PlannerItem] = []
    current_heading: str | None = None
    current_type: SectionType = "body"
    appendix_number = 0

    def finish() -> None:
        if not current_items:
            return
        key = "BODY_0001" if current_type == "body" else f"APPENDIX_{appendix_number:04d}"
        sections.append(
            SectionPlan(key, len(sections), current_type, current_heading, tuple(current_items))
        )

    for item in ordered:
        heading = appendix_heading(item.source_text)
        if heading is not None:
            finish()
            current_items = []
            appendix_number += 1
            current_type = "appendix"
            current_heading = heading
        current_items.append(item)
    finish()
    return tuple(sections)


def _context_item(item: PlannerItem) -> bool:
    return (
        item.role != "discarded"
        and item.block_type not in _CONTEXT_EXCLUDED_TYPES
        and bool(item.source_text.strip())
        and appendix_heading(item.source_text) is None
        and not is_symbol_or_number_only(item.source_text)
    )


def select_context_source(
    section: SectionPlan,
    *,
    page_count: int,
    substantive_page_min_letters: int,
    source_max_chars: int,
) -> ContextSourceSelection:
    if min(page_count, substantive_page_min_letters, source_max_chars) <= 0:
        raise ValueError("Context source limits must be positive")

    pages: dict[int, list[PlannerItem]] = {}
    for item in section.items:
        pages.setdefault(item.page_index, []).append(item)

    usable: dict[int, tuple[PlannerItem, ...]] = {}
    letter_counts: dict[int, int] = {}
    rejected: list[dict[str, object]] = []
    for page_index in sorted(pages):
        selected = tuple(item for item in pages[page_index] if _context_item(item))
        if not selected:
            rejected.append({"pageIndex": page_index, "reason": "no_translatable_text"})
            continue
        usable[page_index] = selected
        letter_counts[page_index] = sum(
            character.isalpha() for item in selected for character in item.source_text
        )

    selected_pages = [
        page_index
        for page_index in usable
        if letter_counts[page_index] >= substantive_page_min_letters
    ][:page_count]
    for page_index in usable:
        if len(selected_pages) >= page_count:
            break
        if page_index not in selected_pages:
            selected_pages.append(page_index)

    for page_index in usable:
        if page_index in selected_pages:
            continue
        rejected.append(
            {
                "pageIndex": page_index,
                "reason": "page_limit",
                "letterCount": letter_counts[page_index],
            }
        )

    page_decisions: list[dict[str, object]] = []
    for page_index in sorted(pages):
        candidates = usable.get(page_index, ())
        selected = page_index in selected_pages
        letter_count = letter_counts.get(page_index, 0)
        if not candidates:
            reason = "no_translatable_text"
        elif selected and letter_count >= substantive_page_min_letters:
            reason = "substantive_threshold"
        elif selected:
            reason = "threshold_fallback"
        else:
            reason = "page_limit"
        page_decisions.append(
            {
                "pageIndex": page_index,
                "selected": selected,
                "selectionReason": reason,
                "letterCount": letter_count,
                "candidateBlockKeys": [item.key for item in candidates],
            }
        )

    block_keys: list[str] = []
    chunks: list[str] = []
    used = 0
    truncated = False
    warnings: list[dict[str, object]] = []
    for page_index in selected_pages:
        for item in usable[page_index]:
            separator = 1 if chunks else 0
            remaining = source_max_chars - used - separator
            if remaining <= 0:
                truncated = True
                break
            text = item.source_text.strip()
            block_keys.append(item.key)
            if separator:
                chunks.append("\n")
                used += 1
            chunks.append(text[:remaining])
            used += min(len(text), remaining)
            if len(text) > remaining:
                truncated = True
                warnings.append(
                    {
                        "code": "context_source_truncated",
                        "blockKey": item.key,
                        "sourceOffset": remaining,
                    }
                )
                break
        if truncated:
            break

    return ContextSourceSelection(
        section.key,
        tuple(selected_pages),
        tuple(block_keys),
        tuple(rejected),
        "".join(chunks),
        truncated,
        tuple(warnings),
        tuple(page_decisions),
    )
