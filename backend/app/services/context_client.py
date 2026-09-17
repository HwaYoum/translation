import json
from dataclasses import dataclass
from typing import Any, Literal, cast

import httpx

from backend.app.services.translation_sections import MaterialType

MATERIAL_TYPES = (
    "judgment",
    "prior_judgment",
    "defence_submission",
    "prosecution_submission",
    "evidence",
    "instructions",
    "correspondence",
    "other",
    "unknown",
)
LANGUAGE_CODES = ("sv", "en", "ko")
LANGUAGE_NAMES = {"sv": "Swedish", "en": "English", "ko": "Korean"}
OLLAMA_CONTEXT_LENGTH = 8192
OLLAMA_KEEP_ALIVE = "5m"


class GemmaContextResponseError(ValueError):
    pass


@dataclass(frozen=True)
class GeneratedSectionContext:
    material_type: MaterialType
    material_type_confidence: float
    context_language: str
    context_text: str
    warnings: tuple[str, ...]
    raw_response: str


class GemmaContextClient:
    def __init__(
        self,
        base_url: str,
        model: str = "gemma4:12b",
        timeout: float = 120,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.transport = transport

    async def generate(
        self,
        *,
        section_type: Literal["body", "appendix"],
        heading: str | None,
        source_text: str,
        source_language: str,
    ) -> GeneratedSectionContext:
        if source_language not in LANGUAGE_CODES:
            raise ValueError("Unsupported source language")
        schema = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "material_type": {
                    "type": "string",
                    "enum": list(MATERIAL_TYPES),
                },
                "material_type_confidence": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                },
                "context_language": {
                    "type": "string",
                    "enum": list(LANGUAGE_CODES),
                },
                "context_text": {"type": "string"},
                "warnings": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": [
                "material_type",
                "material_type_confidence",
                "context_language",
                "context_text",
                "warnings",
            ],
        }
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Summarize the supplied legal-document sample as neutral context "
                        "in one or two sentences, using the same language as the supplied "
                        f"source text ({source_language}). State only facts useful for "
                        "disambiguating a later translation. Do not include any person "
                        "name. Return only the requested JSON object."
                    ),
                },
                {
                    "role": "user",
                    "content": self._user_message(section_type, heading, source_text),
                },
            ],
            "stream": False,
            "think": False,
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "format": schema,
            "options": {
                "temperature": 0,
                "num_ctx": OLLAMA_CONTEXT_LENGTH,
                "num_predict": 160,
            },
        }
        content = await self._chat_content(payload)
        parsed = self._content_payload(content)
        generated = self._generated_context(parsed, content)
        if generated.context_language != source_language:
            raise GemmaContextResponseError(
                "Gemma 4 context_language does not match source language"
            )
        return generated

    async def translate_fallback(
        self,
        *,
        context_text: str,
        source_text: str,
        source_language: str,
        target_language: str,
    ) -> str:
        if source_language not in LANGUAGE_CODES:
            raise ValueError("Unsupported source language")
        if target_language not in LANGUAGE_CODES:
            raise ValueError("Unsupported target language")
        if source_language == target_language:
            raise ValueError("Source and target languages must differ")
        source_name = LANGUAGE_NAMES[source_language]
        target_name = LANGUAGE_NAMES[target_language]
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        f"Translate the target sentence from {source_name} "
                        f"({source_language}) to {target_name} ({target_language}). "
                        "Use the context only to interpret meaning and never include it "
                        "in the output. If the target sentence cannot be interpreted, "
                        "return the target sentence unchanged. Output only the translated "
                        "sentence, without explanations, prefixes, or quotation marks."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Context:\n{context_text.strip() or '(none)'}\n\n"
                        f"Target sentence:\n{source_text}"
                    ),
                },
            ],
            "stream": False,
            "think": False,
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": {
                "temperature": 0,
                "num_ctx": OLLAMA_CONTEXT_LENGTH,
                "num_predict": 2048,
            },
        }
        return (await self._chat_content(payload)).strip()

    async def _chat_content(self, payload: dict[str, Any]) -> str:
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            transport=self.transport,
        ) as client:
            response = await client.post("/api/chat", json=payload)
        response.raise_for_status()
        response_payload = self._response_payload(response)
        if response_payload.get("done") is not True:
            raise GemmaContextResponseError("Gemma 4 response did not complete")
        done_reason = response_payload.get("done_reason")
        if done_reason == "length":
            raise GemmaContextResponseError("Gemma 4 response was truncated")
        if done_reason != "stop":
            raise GemmaContextResponseError(
                f"Gemma 4 response stopped unexpectedly: {done_reason!r}"
            )
        message = response_payload.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise GemmaContextResponseError("Gemma 4 response has no content")
        return content

    @staticmethod
    def _user_message(
        section_type: Literal["body", "appendix"],
        heading: str | None,
        source_text: str,
    ) -> str:
        heading_line = heading if heading is not None else "(none)"
        return (
            f"Section type: {section_type}\n"
            f"Heading: {heading_line}\n"
            "Filtered sample follows:\n"
            f"{source_text}"
        )

    @staticmethod
    def _response_payload(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as error:
            raise GemmaContextResponseError(
                "Gemma 4 returned invalid JSON"
            ) from error
        if not isinstance(payload, dict):
            raise GemmaContextResponseError(
                "Gemma 4 returned a non-object response"
            )
        return payload

    @staticmethod
    def _content_payload(content: str) -> dict[str, Any]:
        try:
            payload = json.loads(content)
        except (TypeError, ValueError) as error:
            raise GemmaContextResponseError(
                "Gemma 4 content is invalid JSON"
            ) from error
        if not isinstance(payload, dict):
            raise GemmaContextResponseError(
                "Gemma 4 returned non-object content"
            )
        return payload

    @staticmethod
    def _generated_context(
        payload: dict[str, Any],
        raw_response: str,
    ) -> GeneratedSectionContext:
        material_type = payload.get("material_type")
        if material_type not in MATERIAL_TYPES:
            raise GemmaContextResponseError("Invalid material_type")
        confidence = payload.get("material_type_confidence")
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not 0 <= confidence <= 1
        ):
            raise GemmaContextResponseError("Invalid material_type confidence")
        context_language = payload.get("context_language")
        if context_language not in LANGUAGE_CODES:
            raise GemmaContextResponseError("Invalid context_language")
        context = payload.get("context_text")
        if not isinstance(context, str):
            raise GemmaContextResponseError("Invalid context_text")
        warnings = payload.get("warnings")
        if not isinstance(warnings, list) or not all(
            isinstance(item, str) for item in warnings
        ):
            raise GemmaContextResponseError("Invalid warnings")
        return GeneratedSectionContext(
            material_type=cast(MaterialType, material_type),
            material_type_confidence=float(confidence),
            context_language=context_language,
            context_text=context,
            warnings=tuple(warnings),
            raw_response=raw_response,
        )
