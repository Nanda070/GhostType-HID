"""Unit tests for DeviceManager WebSocket session handling."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from app.ws_manager import (
    DeviceCommandError,
    DeviceManager,
    DeviceOfflineError,
    DeviceTimeoutError,
)


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: asyncio.Queue[str] = asyncio.Queue()
        self.closed: tuple[int, str] | None = None

    async def send_text(self, data: str) -> None:
        await self.sent.put(data)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = (code, reason)


async def test_send_command_and_ack():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    ws = FakeWebSocket()
    await mgr.attach(ws)
    assert mgr.is_online

    async def respond() -> None:
        raw = await ws.sent.get()
        cmd = json.loads(raw)
        assert cmd["type"] == "start"
        await mgr.handle_message(
            json.dumps(
                {
                    "type": "ack",
                    "ref": cmd["id"],
                    "cmd": "start",
                    "ok": True,
                    "error": None,
                    "state": "typing",
                }
            )
        )

    responder = asyncio.create_task(respond())
    ack = await mgr.start()
    await responder

    assert ack["ok"] is True
    assert mgr.state.device_state == "typing"
    await mgr.detach(ws)


async def test_ack_error_raises_device_command_error():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    ws = FakeWebSocket()
    await mgr.attach(ws)

    async def respond() -> None:
        cmd = json.loads(await ws.sent.get())
        await mgr.handle_message(
            json.dumps(
                {
                    "type": "ack",
                    "ref": cmd["id"],
                    "cmd": "start",
                    "ok": False,
                    "error": "empty",
                    "state": "idle",
                }
            )
        )

    responder = asyncio.create_task(respond())
    with pytest.raises(DeviceCommandError) as exc_info:
        await mgr.start()
    await responder
    assert exc_info.value.error == "empty"
    await mgr.detach(ws)


async def test_send_command_timeout():
    mgr = DeviceManager(ack_timeout=0.05, ping_interval=0.0)
    ws = FakeWebSocket()
    await mgr.attach(ws)
    with pytest.raises(DeviceTimeoutError):
        await mgr.ping()
    await mgr.detach(ws)


async def test_send_command_when_offline():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    with pytest.raises(DeviceOfflineError):
        await mgr.start()


async def test_attach_replaces_previous_connection():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    ws1 = FakeWebSocket()
    ws2 = FakeWebSocket()

    await mgr.attach(ws1)
    pending_task = asyncio.create_task(mgr.start())
    await ws1.sent.get()  # ensure command was dispatched

    await mgr.attach(ws2)
    assert ws1.closed == (4000, "replaced")
    with pytest.raises(DeviceOfflineError):
        await pending_task

    # Detaching the stale ws1 must not affect ws2
    await mgr.detach(ws1)
    assert mgr.is_online
    await mgr.detach(ws2)
    assert not mgr.is_online


async def test_telemetry_and_progress_update_state_and_notify():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    events: list[tuple[str, dict[str, Any]]] = []
    mgr.subscribe(lambda et, data: events.append((et, data)))

    ws = FakeWebSocket()
    await mgr.attach(ws)

    await mgr.handle_message(
        json.dumps(
            {
                "type": "telemetry",
                "fw": "1.0.0",
                "uptime_ms": 5000,
                "free_psram": 7000000,
                "psram_size": 8388608,
                "rssi": -55,
                "state": "loaded",
                "buffer_id": "buf-abc",
                "profile": "smooth",
                "wpm": 90,
            }
        )
    )
    assert mgr.state.device_state == "loaded"
    assert mgr.state.loaded_buffer_id == "buf-abc"
    assert mgr.state.telemetry["free_psram"] == 7000000

    await mgr.handle_message(
        json.dumps(
            {
                "type": "progress",
                "buffer_id": "buf-abc",
                "percent": 40,
                "state": "typing",
            }
        )
    )
    assert mgr.state.progress == 40
    assert mgr.state.device_state == "typing"

    # Malformed JSON must not crash
    await mgr.handle_message("{broken-json")

    await asyncio.sleep(0)
    event_types = [e[0] for e in events]
    assert "connected" in event_types
    assert "telemetry" in event_types
    assert "progress" in event_types
    await mgr.detach(ws)


async def test_partial_keepalive_telemetry_merges_without_overwriting_metadata():
    from app.bot.status import format_status

    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    ws = FakeWebSocket()
    await mgr.attach(ws)

    # Full telemetry frame
    await mgr.handle_message(
        json.dumps(
            {
                "type": "telemetry",
                "fw": "1.0.0",
                "uptime_ms": 15000,
                "free_psram": 8000000,
                "psram_size": 8388608,
                "rssi": -50,
                "state": "loaded",
                "buffer_id": "buf-keepalive",
                "profile": "smooth",
                "wpm": 90,
            }
        )
    )
    assert mgr.state.device_state == "loaded"
    assert mgr.state.loaded_buffer_id == "buf-keepalive"

    # Minimal keep-alive frame without state/buffer_id/fw/psram_size
    await mgr.handle_message(
        json.dumps(
            {
                "type": "telemetry",
                "free_psram": 7900000,
                "rssi": -63,
                "uptime_ms": 30000,
            }
        )
    )

    assert mgr.state.telemetry["uptime_ms"] == 30000
    assert mgr.state.telemetry["rssi"] == -63
    assert mgr.state.telemetry["free_psram"] == 7900000
    assert mgr.state.telemetry["fw"] == "1.0.0"
    assert mgr.state.telemetry["psram_size"] == 8388608
    assert mgr.state.device_state == "loaded"
    assert mgr.state.loaded_buffer_id == "buf-keepalive"

    rendered = format_status(mgr.state)
    assert "-63 dBm" in rendered
    assert "1.0.0" in rendered
    await mgr.detach(ws)
