"""Unit tests for pydantic-settings configuration."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from app.config import Settings


def test_settings_defaults():
    cfg = Settings(_env_file=None)
    assert cfg.allowed_user_ids == []
    assert cfg.claude_model == "claude-sonnet-4-20250514"
    assert cfg.http_port == 8080
    assert cfg.ws_path == "/ws"
    assert cfg.max_chunk_bytes == 8192
    assert cfg.auto_push_to_device is True
    assert cfg.require_online_for_ai is True


def test_allowed_user_ids_csv_from_env(monkeypatch):
    monkeypatch.setenv("ALLOWED_USER_IDS", "101, 202,303")
    monkeypatch.setenv("HTTP_PORT", "9090")
    monkeypatch.setenv("WS_PATH", "bridge")
    cfg = Settings(_env_file=None)
    assert cfg.allowed_user_ids == [101, 202, 303]
    assert cfg.http_port == 9090
    assert cfg.ws_path == "/bridge"


def test_allowed_user_ids_json_array_from_env(monkeypatch):
    monkeypatch.setenv("ALLOWED_USER_IDS", "[42, 99]")
    cfg = Settings(_env_file=None)
    assert cfg.allowed_user_ids == [42, 99]


def test_allowed_user_ids_empty_string(monkeypatch):
    monkeypatch.setenv("ALLOWED_USER_IDS", "   ")
    cfg = Settings(_env_file=None)
    assert cfg.allowed_user_ids == []


def test_placeholder_tokens_treated_as_empty(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "<PASTE_TELEGRAM_BOT_TOKEN>")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "<PASTE_ANTHROPIC_API_KEY>")
    cfg = Settings(_env_file=None)
    assert cfg.telegram_bot_token == ""
    assert cfg.anthropic_api_key == ""


def test_backend_env_file_parsed():
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        pytest.skip("backend/.env not present")
    cfg = Settings(_env_file=env_path)
    assert 7272157360 in cfg.allowed_user_ids
    assert 1819776634 in cfg.allowed_user_ids
    assert 1013070928 in cfg.allowed_user_ids
    assert 973514987 in cfg.allowed_user_ids
    assert 6110542413 in cfg.allowed_user_ids
    assert bool(cfg.claude_model)
    assert cfg.http_port == 8080
    assert cfg.ws_path == "/ws"
    assert re.fullmatch(r"[0-9a-f]{64}", cfg.device_auth_token)
    assert cfg.telegram_bot_token == "" or not cfg.telegram_bot_token.startswith("<")
    assert cfg.anthropic_api_key == "" or not cfg.anthropic_api_key.startswith("<")
