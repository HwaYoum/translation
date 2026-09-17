from typing import Annotated

from fastapi import APIRouter, Depends

from backend.app.api.auth import get_current_user
from backend.app.core.config import get_settings
from backend.app.models import User
from backend.app.services.gpu_manager_client import (
    GpuManagerUnavailableError,
    manager_client,
)

router = APIRouter(tags=["system"])


def _response(enabled: bool, reservation: str, raw: dict[str, object] | None = None) -> dict[str, object]:
    raw = raw or {}
    states = raw.get("services") if isinstance(raw.get("services"), dict) else {}
    errors = raw.get("errors") if isinstance(raw.get("errors"), dict) else {}
    leases = raw.get("leases") if isinstance(raw.get("leases"), dict) else {}
    return {
        "enabled": enabled,
        "reservation": reservation,
        "active_leases": len(leases),
        "services": {
            service: {"state": states.get(service, "stopped"), "error": errors.get(service)}
            for service in ("translation", "extraction")
        },
    }


@router.get("/api/system/gpu-status")
async def gpu_status(
    _current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, object]:
    settings = get_settings()
    if not settings.gpu_manager_enabled:
        return _response(False, "disabled")
    client = manager_client(settings)
    try:
        status = await client.status()
        return _response(True, str(status.get("reservation", "unavailable")), status)
    except GpuManagerUnavailableError:
        return _response(True, "unavailable")
    finally:
        await client.close()
