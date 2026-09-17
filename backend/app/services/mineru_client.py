import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from backend.app.services.extraction_importer import MinerUResult


class MinerUResponseError(ValueError):
    pass


@dataclass(frozen=True)
class MinerUTaskStatus:
    status: str
    progress: int


class MinerUClient:
    def __init__(
        self,
        base_url: str,
        timeout: float = 60,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            transport=self.transport,
        )

    async def create_task(self, pdf_path: Path) -> str:
        data = {
            "backend": "hybrid-engine",
            "effort": "medium",
            "parse_method": "ocr",
            "return_md": "true",
            "return_middle_json": "true",
            "return_content_list": "true",
            "return_images": "false",
            "response_format_zip": "false",
            "return_original_file": "false",
        }
        with pdf_path.open("rb") as source:
            async with self._client() as client:
                response = await client.post(
                    "/tasks",
                    data=data,
                    files={"files": (pdf_path.name, source, "application/pdf")},
                )
        response.raise_for_status()
        payload = self._payload(response)
        task_id = payload.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise MinerUResponseError("MinerU response is missing task_id")
        return task_id

    async def get_task(self, task_id: str) -> MinerUTaskStatus:
        async with self._client() as client:
            response = await client.get(f"/tasks/{task_id}")
        response.raise_for_status()
        payload = self._payload(response)
        task_status = payload.get("status")
        progress = payload.get("progress", 0)
        if not isinstance(task_status, str) or not isinstance(progress, int):
            raise MinerUResponseError("Invalid MinerU task status")
        return MinerUTaskStatus(status=task_status, progress=progress)

    async def get_result(self, task_id: str) -> MinerUResult:
        async with self._client() as client:
            response = await client.get(f"/tasks/{task_id}/result")
        response.raise_for_status()
        payload = self._payload(response)
        results = payload.get("results")
        if not isinstance(results, dict) or not results:
            raise MinerUResponseError("MinerU response is missing results")
        document_result = next(iter(results.values()))
        if not isinstance(document_result, dict):
            raise MinerUResponseError("Invalid MinerU document result")
        md_content = document_result.get("md_content")
        middle_json = self._structured_value(document_result.get("middle_json"))
        content_list = self._structured_value(document_result.get("content_list"))
        if (
            not isinstance(md_content, str)
            or not isinstance(middle_json, dict)
            or not isinstance(content_list, list)
        ):
            raise MinerUResponseError("Incomplete MinerU document result")
        return MinerUResult(
            md_content=md_content,
            middle_json=middle_json,
            content_list=content_list,
        )

    @staticmethod
    def _payload(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
        except ValueError as error:
            raise MinerUResponseError("MinerU returned invalid JSON") from error
        if not isinstance(payload, dict):
            raise MinerUResponseError("MinerU returned a non-object response")
        return payload

    @staticmethod
    def _structured_value(value: Any) -> Any:
        if isinstance(value, str):
            try:
                return json.loads(value)
            except ValueError as error:
                raise MinerUResponseError("MinerU embedded invalid JSON") from error
        return value
