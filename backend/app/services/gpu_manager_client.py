import asyncio
import time

import httpx

from backend.app.core.config import Settings, get_settings


class GpuReservedError(RuntimeError):
    pass


class GpuManagerUnavailableError(RuntimeError):
    pass


class GpuModelStartError(RuntimeError):
    pass


class GpuManagerClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        poll_interval: float = 5,
        start_timeout: float = 900,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.poll_interval = poll_interval
        self.start_timeout = start_timeout
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
            transport=transport,
        )

    async def _request(self, method: str, path: str, **kwargs: object) -> dict[str, object]:
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise GpuManagerUnavailableError("GPU manager is unavailable") from error
        if response.status_code == 423:
            raise GpuReservedError("GPU is reserved")
        if response.status_code >= 500:
            raise GpuModelStartError("GPU manager reported an error")
        try:
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise GpuManagerUnavailableError("Invalid GPU manager response") from error

    async def acquire(self, job_id: str, service: str) -> dict[str, object]:
        return await self._request("POST", "/leases", json={"job_id": job_id, "service": service})

    async def heartbeat(self, job_id: str) -> dict[str, object]:
        return await self._request("POST", f"/leases/{job_id}/heartbeat")

    async def release(self, job_id: str) -> dict[str, object]:
        return await self._request("DELETE", f"/leases/{job_id}")

    async def status(self) -> dict[str, object]:
        return await self._request("GET", "/status")

    async def wait_ready(self, service: str) -> None:
        deadline = time.monotonic() + self.start_timeout
        while True:
            status = await self.status()
            services = status.get("services", {})
            state = services.get(service) if isinstance(services, dict) else None
            if state == "ready":
                return
            if state == "error":
                raise GpuModelStartError(f"{service} model failed to start")
            if time.monotonic() >= deadline:
                raise GpuModelStartError(f"{service} model start timed out")
            await asyncio.sleep(self.poll_interval)

    async def close(self) -> None:
        await self._client.aclose()


def manager_client(settings: Settings | None = None) -> GpuManagerClient:
    settings = settings or get_settings()
    return GpuManagerClient(
        settings.gpu_manager_api_url,
        settings.gpu_manager_token,
        poll_interval=settings.gpu_manager_poll_interval_seconds,
        start_timeout=settings.gpu_model_start_timeout_seconds,
    )
