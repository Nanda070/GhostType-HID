"""Application settings loaded from environment variables or backend/.env."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILE,
        extra="ignore",
        case_sensitive=False,
    )

    telegram_bot_token: str = ""
    allowed_user_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)

    anthropic_api_key: str = ""
    claude_model: str = "claude-sonnet-4-20250514"
    claude_max_tokens: int = 4096

    device_auth_token: str = "change-me"
    http_host: str = "0.0.0.0"
    http_port: int = 8080
    ws_path: str = "/ws"

    max_chunk_bytes: int = 8192
    ack_timeout: float = 10.0
    device_ping_interval: float = 20.0
    default_wpm: int = 80
    auto_push_to_device: bool = True
    require_online_for_ai: bool = True
    log_level: str = "INFO"

    @field_validator("telegram_bot_token", "anthropic_api_key", mode="before")
    @classmethod
    def _strip_placeholders(cls, value: Any) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        if len(text) >= 2 and text.startswith("<") and text.endswith(">"):
            return ""
        return text

    @field_validator("allowed_user_ids", mode="before")
    @classmethod
    def _parse_allowed_user_ids(cls, value: Any) -> list[int]:
        if value is None:
            return []
        if isinstance(value, int):
            return [value]
        if isinstance(value, (list, tuple, set)):
            return [int(item) for item in value]
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return []
            if text.startswith("["):
                parsed = json.loads(text)
                if not isinstance(parsed, list):
                    raise ValueError("ALLOWED_USER_IDS JSON value must be a list")
                return [int(item) for item in parsed]
            return [int(part.strip()) for part in text.split(",") if part.strip()]
        raise ValueError(f"Unsupported ALLOWED_USER_IDS value: {value!r}")

    @field_validator("ws_path")
    @classmethod
    def _normalize_ws_path(cls, value: str) -> str:
        path = value.strip() or "/ws"
        if not path.startswith("/"):
            path = "/" + path
        return path


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
