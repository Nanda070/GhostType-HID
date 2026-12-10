"""Unit tests for Telegram bot helper functions (parse_request, format_status)."""

from __future__ import annotations

from app.bot.handlers import parse_request
from app.bot.status import format_progress_bar, format_status, format_uptime
from app.ws_manager import DeviceState


def test_parse_request_raw_flag():
    assert parse_request("raw") == (None, True)
    assert parse_request("RAW hello world") == ("hello world", True)
    assert parse_request("Python boilerplate raw") == ("Python boilerplate", True)
    assert parse_request("drawer diagram") == ("drawer diagram", False)
    assert parse_request("crawl data") == ("crawl data", False)
    assert parse_request(None) == (None, False)
    assert parse_request("   ") == (None, False)


def test_format_uptime_and_progress_bar():
    assert format_uptime(3733000) == "1ч 02м 13с"
    assert format_uptime(65000) == "1м 05с"
    assert format_progress_bar(0) == "░░░░░░░░░░ 0%"
    assert format_progress_bar(50) == "▓▓▓▓▓░░░░░ 50%"
    assert format_progress_bar(100) == "▓▓▓▓▓▓▓▓▓▓ 100%"


def test_format_status_offline_and_online():
    offline_state = DeviceState(online=False, last_seen=None)
    text_off = format_status(offline_state)
    assert "Offline" in text_off

    offline_seen = DeviceState(online=False, last_seen=1700000000.0)
    assert "2023-" in format_status(offline_seen)

    online_state = DeviceState(
        online=True,
        device_state="typing",
        progress=60,
        telemetry={
            "fw": "1.0.0",
            "uptime_ms": 3733000,
            "free_psram": 7 * 1024 * 1024,
            "psram_size": 8 * 1024 * 1024,
            "rssi": -52,
            "profile": "smooth",
            "wpm": 80,
        },
    )
    text_on = format_status(online_state)
    assert "Online" in text_on
    assert "1ч 02м 13с" in text_on
    assert "7.00 / 8.00 MB" in text_on
    assert "-52 dBm" in text_on
    assert "▓▓▓▓▓▓░░░░ 60%" in text_on
