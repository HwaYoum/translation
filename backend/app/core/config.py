import ipaddress
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import PositiveInt, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _validate_private_service_url(name: str, url: str) -> None:
    parsed = urlparse(url)
    try:
        host = parsed.hostname
        port = parsed.port
    except ValueError as error:
        raise ValueError(f"{name} must be a valid local URL") from error
    if (
        parsed.scheme != "http"
        or not host
        or port is None
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError(f"{name} must be an uncredentialed local HTTP endpoint")
    approved_host = host.casefold() in {"localhost", "ssh-tunnel"}
    if not approved_host:
        try:
            address = ipaddress.ip_address(host)
        except ValueError as error:
            raise ValueError(
                f"{name} must route only to localhost or ssh-tunnel"
            ) from error
        approved_host = address.is_loopback
    if not approved_host:
        raise ValueError(
            f"{name} must route only to localhost or ssh-tunnel"
        )


class Settings(BaseSettings):
    database_url: str
    registration_invite_code: str
    session_secret: str
    session_cookie_secure: bool = False
    session_lifetime_hours: int = 168
    google_client_id: str = ""
    document_storage_root: Path
    max_pdf_bytes: int = 100 * 1024 * 1024
    mineru_api_url: str = "http://127.0.0.1:18080"
    translation_api_url: str = "http://127.0.0.1:18081"
    translation_model: str = "google/translategemma-12b-it"
    context_api_url: str = "http://127.0.0.1:18083"
    context_model: str = "gemma4:12b"
    context_concurrency: PositiveInt = 1
    context_source_page_count: PositiveInt = 2
    context_substantive_page_min_letters: PositiveInt = 500
    context_source_max_chars: PositiveInt = 6000
    context_output_max_chars: PositiveInt = 500
    context_max_attempts: PositiveInt = 2
    translation_concurrency: PositiveInt = 4
    translation_core_max_chars: PositiveInt = 1200
    translation_window_max_chars: PositiveInt = 2400
    translation_max_attempts: PositiveInt = 2
    model_request_timeout_seconds: float = 120
    mineru_poll_interval_seconds: float = 2
    gpu_manager_enabled: bool = False
    gpu_manager_api_url: str = "http://127.0.0.1:18082"
    gpu_manager_token: str = ""
    gpu_manager_poll_interval_seconds: float = 5
    gpu_model_start_timeout_seconds: float = 900

    @model_validator(mode="after")
    def validate_gpu_manager(self) -> "Settings":
        if self.gpu_manager_enabled and not re.fullmatch(r"[0-9a-fA-F]{64}", self.gpu_manager_token):
            raise ValueError("GPU_MANAGER_TOKEN must be 64 hexadecimal characters when enabled")
        if self.translation_core_max_chars > self.translation_window_max_chars:
            raise ValueError("TRANSLATION_CORE_MAX_CHARS cannot exceed TRANSLATION_WINDOW_MAX_CHARS")
        if self.context_source_page_count != 2:
            raise ValueError("CONTEXT_SOURCE_PAGE_COUNT must be exactly 2")
        if self.context_max_attempts != 2:
            raise ValueError("CONTEXT_MAX_ATTEMPTS must be exactly 2")
        if self.translation_max_attempts != 2:
            raise ValueError("TRANSLATION_MAX_ATTEMPTS must be exactly 2")
        for name, url in (
            ("MINERU_API_URL", self.mineru_api_url),
            ("TRANSLATION_API_URL", self.translation_api_url),
            ("CONTEXT_API_URL", self.context_api_url),
        ):
            _validate_private_service_url(name, url)
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
