from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from backend.app.services.translation_units import PlannerItem, needs_translation

PROMPT_VERSION = "official-template-numeric-sentinel-v1"
CONTEXT_SEPARATOR = "9034782648672"
PROTECTED_TOKEN = re.compile(
    r"\b(?:ECLI:[A-Z0-9:]+|CELEX[:\s]?[A-Z0-9]+|[A-Z]-\d+/\d+|\d+(?:[.,]\d+)*)\b",
    re.IGNORECASE,
)
OBSOLETE_MARKER = re.compile(r"\[/?T\]|\[B\d{6}\]")
SEPARATOR_TOKEN = re.compile(rf"(?<!\S){re.escape(CONTEXT_SEPARATOR)}(?!\S)")


class WindowValidationError(ValueError):
    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class ContextWindowPlan:
    key: str
    order: int
    part_key: str
    block_key: str
    source_text: str
    needs_translation: bool
    section_key: str | None = None
    section_context: str = ""
    warnings: tuple[dict[str, str], ...] = ()

    @property
    def character_count(self) -> int:
        separator = len(f"\n\n{CONTEXT_SEPARATOR}\n\n") if self.section_context else 0
        return len(self.source_text) + len(self.section_context) + separator

    @property
    def estimated_tokens(self) -> int:
        return max(1, (self.character_count + 2) // 3)


@dataclass(frozen=True)
class WindowParseResult:
    parts: dict[str, str]
    model_parts: dict[str, str]
    warnings: tuple[dict[str, str], ...]


def _split_points(text: str, limit: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    sentence_ends = {match.end() for match in re.finditer(r"[.!?…](?=\s|$)", text)}
    while len(text) - start > limit:
        ceiling = start + limit
        sentence_candidates = [point for point in sentence_ends if start < point <= ceiling]
        if sentence_candidates:
            end = max(sentence_candidates)
        else:
            whitespace = [match.start() for match in re.finditer(r"\s+", text[start:ceiling])]
            end = start + max(whitespace) if whitespace else ceiling
        if end <= start:
            end = ceiling
        spans.append((start, end))
        start = end
    spans.append((start, len(text)))
    return spans


def plan_context_windows(
    items: Sequence[PlannerItem],
    *,
    core_max_chars: int,
    window_max_chars: int,
    section_keys_by_item: Mapping[str, str] | None = None,
    contexts_by_section: Mapping[str, str] | None = None,
) -> tuple[ContextWindowPlan, ...]:
    if min(core_max_chars, window_max_chars) <= 0:
        raise ValueError("Translation limits must be positive")
    if core_max_chars > window_max_chars:
        raise ValueError("Core limit cannot exceed window limit")
    section_keys = section_keys_by_item or {}
    contexts = contexts_by_section or {}

    ordered = tuple(
        item
        for item in sorted(items, key=lambda value: (value.sort_order, value.key))
        if item.block_type != "page_number" and item.source_text.strip()
    )

    windows: list[ContextWindowPlan] = []
    part_number = 1
    for item in ordered:
        translate = needs_translation(item)
        if not translate:
            continue
        section_key = section_keys.get(item.key)
        section_context = contexts.get(section_key, "").strip() if section_key else ""
        spans = (
            _split_points(item.source_text, core_max_chars)
            if len(item.source_text) > core_max_chars
            else [(0, len(item.source_text))]
        )
        for start, end in spans:
            chunk = item.source_text[start:end]
            windows.append(
                ContextWindowPlan(
                    key=f"W{len(windows) + 1:06d}",
                    order=len(windows),
                    part_key=f"B{part_number:06d}",
                    block_key=item.key,
                    source_text=chunk,
                    needs_translation=translate,
                    section_key=section_key,
                    section_context=section_context,
                )
            )
            part_number += 1
            if windows[-1].character_count > window_max_chars:
                raise ValueError("Translation unit exceeds target limit")
    return tuple(windows)


def serialize_window(window: ContextWindowPlan) -> str:
    target = window.source_text
    if not window.section_context:
        return target
    if CONTEXT_SEPARATOR in window.section_context or CONTEXT_SEPARATOR in target:
        raise ValueError("Translation input contains the reserved separator")
    return f"{window.section_context}\n\n{CONTEXT_SEPARATOR}\n\n{target}"


HARD_RATIO_BOUNDS = (1 / 8, 8.0)


def _length_ratio(source: str, target: str) -> float:
    source_length = max(1, len(source.strip()))
    return len(target.strip()) / source_length


def _soft_warnings(source: str, target: str, part_key: str) -> list[dict[str, str]]:
    warnings: list[dict[str, str]] = []
    source_tokens = set(PROTECTED_TOKEN.findall(source))
    target_tokens = set(PROTECTED_TOKEN.findall(target))
    if source_tokens != target_tokens:
        warnings.append(
            {
                "code": "protected_token_changed",
                "partKey": part_key,
                "source": ", ".join(sorted(source_tokens)),
                "target": ", ".join(sorted(target_tokens)),
            }
        )
    ratio = _length_ratio(source, target)
    if ratio < 0.25 or ratio > 4:
        warnings.append(
            {
                "code": "unusual_length_ratio",
                "partKey": part_key,
                "ratio": f"{ratio:.2f}",
            }
        )
    return warnings


def parse_window_response(window: ContextWindowPlan, response: str) -> WindowParseResult:
    model_text = response.strip()
    if not model_text:
        raise WindowValidationError(("Translation response is empty",))
    if OBSOLETE_MARKER.search(model_text):
        raise WindowValidationError(("Response contains an obsolete block marker",))
    separator_matches = list(SEPARATOR_TOKEN.finditer(model_text))
    if window.section_context:
        if len(separator_matches) != 1:
            raise WindowValidationError(
                ("Response must contain exactly one standalone context separator",)
            )
        model_text = model_text[separator_matches[0].end() :].strip()
        if not model_text:
            raise WindowValidationError(("Translation after separator is empty",))
    elif separator_matches:
        raise WindowValidationError(("Response contains an unexpected context separator",))

    restored = model_text

    if window.needs_translation:
        lower, upper = HARD_RATIO_BOUNDS
        ratio = _length_ratio(window.source_text, restored)
        if not lower <= ratio <= upper:
            raise WindowValidationError(
                (f"Translation length ratio {ratio:.2f} is implausible",)
            )

    warnings: list[dict[str, str]] = list(window.warnings)
    if window.needs_translation:
        warnings.extend(_soft_warnings(window.source_text, restored, window.part_key))
    return WindowParseResult(
        parts={window.part_key: restored} if window.needs_translation else {},
        model_parts={window.part_key: model_text},
        warnings=tuple(warnings),
    )
