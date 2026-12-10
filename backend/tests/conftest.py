"""Shared pytest fixtures for backend unit tests."""

from __future__ import annotations

import pytest

from app.config import Settings


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        _env_file=None,
        telegram_bot_token="",
        allowed_user_ids=[111, 222],
        anthropic_api_key="test-anthropic-key",
        claude_model="claude-sonnet-4-20250514",
        device_auth_token="secret-device-token",
        http_port=8080,
        ws_path="/ws",
        ack_timeout=2.0,
        device_ping_interval=0.0,
    )
