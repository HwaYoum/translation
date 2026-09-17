from typing import Any

import httpx

LANGUAGE_NAMES = {"sv": "Swedish", "en": "English", "ko": "Korean"}


class TranslateGemmaResponseError(ValueError):
    pass


class TranslateGemmaClient:
    def __init__(
        self,
        base_url: str,
        model: str = "google/translategemma-12b-it",
        timeout: float = 60,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.transport = transport

    async def translate(
        self,
        text: str,
        source_language: str,
        target_language: str,
    ) -> str:
        if source_language not in LANGUAGE_NAMES:
            raise ValueError("Unsupported source language")
        if target_language not in LANGUAGE_NAMES:
            raise ValueError("Unsupported target language")
        if source_language == target_language:
            raise ValueError("Source and target languages must differ")
        source_name = LANGUAGE_NAMES[source_language]
        target_name = LANGUAGE_NAMES[target_language]
        # Mirrors TranslateGemma's cached official text template. vLLM's chat
        # endpoint does not preserve the template's custom language fields.
        prompt = (
            "<bos><start_of_turn>user\n"
            f"You are a professional {source_name} ({source_language}) to "
            f"{target_name} ({target_language}) translator. Your goal is to "
            f"accurately convey the meaning and nuances of the original {source_name} "
            f"text while adhering to {target_name} grammar, vocabulary, and cultural "
            "sensitivities.\n"
            f"Produce only the {target_name} translation, without any additional "
            f"explanations or commentary. Please translate the following {source_name} "
            f"text into {target_name}:\n\n\n"
            f"{text}<end_of_turn>\n"
            "<start_of_turn>model\n"
        )
        payload = {
            "model": self.model,
            "prompt": prompt,
            "temperature": 0,
            "max_tokens": 4096,
        }
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            transport=self.transport,
        ) as client:
            response = await client.post("/v1/completions", json=payload)
        response.raise_for_status()
        response_payload = self._payload(response)
        choices = response_payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise TranslateGemmaResponseError("Translation response has no choices")
        choice = choices[0]
        if not isinstance(choice, dict):
            raise TranslateGemmaResponseError("Translation response has invalid choice")
        finish_reason = choice.get("finish_reason")
        if finish_reason == "length":
            raise TranslateGemmaResponseError("Translation response was truncated")
        if finish_reason != "stop":
            raise TranslateGemmaResponseError(
                f"Translation response did not stop normally: {finish_reason!r}"
            )
        content = choice.get("text")
        if not isinstance(content, str) or not content.strip():
            raise TranslateGemmaResponseError("Translation response has no text")
        return content.strip()

    @staticmethod
    def _payload(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as error:
            raise TranslateGemmaResponseError(
                "TranslateGemma returned invalid JSON"
            ) from error
        if not isinstance(payload, dict):
            raise TranslateGemmaResponseError(
                "TranslateGemma returned a non-object response"
            )
        return payload
