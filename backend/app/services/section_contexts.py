from __future__ import annotations

import re
from dataclasses import dataclass
from time import monotonic
from typing import Literal, Protocol

from backend.app.services.context_client import (
    MATERIAL_TYPES,
    GeneratedSectionContext,
)
from backend.app.services.translation_sections import (
    ContextSourceSelection,
    MaterialType,
    SectionPlan,
)

ENGLISH_CONTEXT_TERMS = {
    "a",
    "administrative",
    "an",
    "and",
    "appeal",
    "appellant",
    "appendix",
    "arising",
    "authority",
    "by",
    "case",
    "civil",
    "concern",
    "concerns",
    "concerning",
    "contains",
    "correspondence",
    "court",
    "criminal",
    "cross",
    "data",
    "decision",
    "defence",
    "defense",
    "describes",
    "discusses",
    "dispute",
    "document",
    "evidence",
    "facts",
    "filed",
    "from",
    "in",
    "information",
    "instructions",
    "involves",
    "is",
    "issues",
    "judgment",
    "jurisdictional",
    "law",
    "legal",
    "lodged",
    "materials",
    "matter",
    "objections",
    "of",
    "outlines",
    "prior",
    "procedure",
    "procedural",
    "processing",
    "privacy",
    "proceedings",
    "prosecution",
    "protection",
    "questions",
    "regarding",
    "relating",
    "respondent",
    "rights",
    "ruling",
    "sample",
    "submission",
    "submissions",
    "submitted",
    "the",
    "this",
    "to",
}
SWEDISH_CONTEXT_TERMS = {
    "beslut",
    "bevisning",
    "denna",
    "detta",
    "dom",
    "domstolen",
    "gäller",
    "i",
    "innehåller",
    "målet",
    "och",
    "överklagande",
}


class ContextGenerator(Protocol):
    async def generate(
        self,
        *,
        section_type: Literal["body", "appendix"],
        heading: str | None,
        source_text: str,
        source_language: str,
    ) -> GeneratedSectionContext: ...


@dataclass(frozen=True)
class ContextAttemptRecord:
    attempt_number: int
    request_text: str
    raw_response: str | None
    parsed_output: dict[str, object]
    validation: dict[str, object]
    elapsed_ms: int
    error: str | None


@dataclass(frozen=True)
class SectionContextResult:
    section_key: str
    context_language: str
    context_text: str
    material_type: MaterialType
    material_type_confidence: float
    status: Literal["completed", "fallback_empty"]
    attempts: tuple[ContextAttemptRecord, ...]
    warnings: tuple[dict[str, object], ...]


def _validation_errors(
    generated: GeneratedSectionContext,
    output_max_chars: int,
    source_language: str,
) -> list[str]:
    context = generated.context_text.strip()
    errors: list[str] = []
    if not context:
        errors.append("context_empty")
    if len(context) > output_max_chars:
        errors.append("context_too_long")
    language_tokens = [
        token.casefold()
        for token in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]+", context)
    ]
    english_count = sum(token in ENGLISH_CONTEXT_TERMS for token in language_tokens)
    swedish_count = sum(token in SWEDISH_CONTEXT_TERMS for token in language_tokens)
    english_ratio = english_count / max(1, len(language_tokens))
    if source_language == "en" and context and (
        english_count < 2 or english_ratio < 0.45 or swedish_count >= 2
    ):
        errors.append("context_not_english")
    if generated.context_language != source_language:
        errors.append("context_language_mismatch")
    sentence_endings = re.findall(r"[.!?]+(?=\s|$)", context)
    if context and (len(sentence_endings) not in {1, 2} or not re.search(r"[.!?]\s*$", context)):
        errors.append("sentence_count")
    if generated.material_type not in MATERIAL_TYPES:
        errors.append("invalid_material_type")
    return errors


def _parsed_output(generated: GeneratedSectionContext) -> dict[str, object]:
    return {
        "materialType": generated.material_type,
        "materialTypeConfidence": generated.material_type_confidence,
        "contextLanguage": generated.context_language,
        "contextText": generated.context_text,
        "warnings": list(generated.warnings),
    }


async def generate_section_context(
    client: ContextGenerator,
    section: SectionPlan,
    selection: ContextSourceSelection,
    *,
    source_language: str,
    max_attempts: int,
    output_max_chars: int,
) -> SectionContextResult:
    if output_max_chars <= 0:
        raise ValueError("Context generation limits must be positive")
    if max_attempts != 2:
        raise ValueError("Context generation requires exactly two attempts")

    request_text = selection.source_text
    request = {
        "section_type": section.section_type,
        "heading": section.heading,
        "source_text": request_text,
        "source_language": source_language,
    }
    attempts: list[ContextAttemptRecord] = []
    result_warnings = list(selection.warnings)

    for attempt_number in range(1, max_attempts + 1):
        started = monotonic()
        try:
            generated = await client.generate(**request)
            errors = _validation_errors(
                generated,
                output_max_chars,
                source_language,
            )
            validation = {"valid": not errors, "errors": errors}
            attempts.append(
                ContextAttemptRecord(
                    attempt_number=attempt_number,
                    request_text=request_text,
                    raw_response=generated.raw_response,
                    parsed_output=_parsed_output(generated),
                    validation=validation,
                    elapsed_ms=int((monotonic() - started) * 1000),
                    error=None,
                )
            )
            if errors:
                continue

            material_type = generated.material_type
            confidence = generated.material_type_confidence
            if section.section_type == "body" and material_type != "judgment":
                result_warnings.append(
                    {
                        "code": "body_material_type_normalized",
                        "modelMaterialType": material_type,
                    }
                )
                material_type = "judgment"
            for warning in generated.warnings:
                result_warnings.append(
                    {"code": "model_warning", "message": warning}
                )
            return SectionContextResult(
                section_key=section.key,
                context_language=generated.context_language,
                context_text=generated.context_text.strip(),
                material_type=material_type,
                material_type_confidence=confidence,
                status="completed",
                attempts=tuple(attempts),
                warnings=tuple(result_warnings),
            )
        # ContextGenerator is an injected boundary and may expose transport-specific
        # exceptions. Every failed attempt is deliberately recorded before fallback.
        except Exception as error:  # noqa: BLE001
            attempts.append(
                ContextAttemptRecord(
                    attempt_number=attempt_number,
                    request_text=request_text,
                    raw_response=None,
                    parsed_output={},
                    validation={"valid": False, "errors": ["request_error"]},
                    elapsed_ms=int((monotonic() - started) * 1000),
                    error=str(error),
                )
            )

    result_warnings.append(
        {"code": "context_fallback_empty", "attemptCount": len(attempts)}
    )
    return SectionContextResult(
        section_key=section.key,
        context_language=source_language,
        context_text="",
        material_type="judgment" if section.section_type == "body" else "unknown",
        material_type_confidence=0,
        status="fallback_empty",
        attempts=tuple(attempts),
        warnings=tuple(result_warnings),
    )
