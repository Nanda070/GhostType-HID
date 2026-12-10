"""End-to-end tests exercising live FastAPI backend <-> ESP32 Python simulator."""

from __future__ import annotations

import asyncio
import socket
import time
from typing import AsyncIterator, Callable

import pytest
import uvicorn

from app.config import Settings
from app.ide_normalizer import normalize
from app.main import create_app
from app.ws_manager import DeviceCommandError, DeviceManager
from editor_model import canon_cols
from sim_esp32 import SimulatedDevice

TEST_TOKEN = "e2e-secret-token"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def wait_until(
    predicate: Callable[[], bool],
    *,
    timeout: float = 5.0,
    interval: float = 0.02,
    message: str = "condition not met",
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval)
    raise AssertionError(f"Timed out after {timeout}s waiting for: {message}")


@pytest.fixture
async def live_server() -> AsyncIterator[tuple[str, DeviceManager]]:
    port = _free_port()
    settings = Settings(
        _env_file=None,
        telegram_bot_token="",
        anthropic_api_key="",
        device_auth_token=TEST_TOKEN,
        http_host="127.0.0.1",
        http_port=port,
        ws_path="/ws",
        ack_timeout=5.0,
        device_ping_interval=0.0,
    )
    app = create_app(settings, enable_bot=False)
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        loop="asyncio",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    await wait_until(lambda: server.started, timeout=5.0, message="uvicorn startup")
    try:
        yield f"ws://127.0.0.1:{port}/ws", app.state.manager
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=5.0)


async def test_e2e_ide_round_trip_chunked(live_server):
    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.0, quiet=True)
    sim_task = asyncio.create_task(sim.run_once())
    try:
        await wait_until(lambda: manager.is_online, message="device online")
        await wait_until(
            lambda: "free_psram" in manager.state.telemetry,
            message="initial telemetry",
        )

        code = (
            "def compute(items):\n"
            "    total = 0\n"
            "    for item in items:\n"
            "        if item > 0:\n"
            "            total += item * 2\n"
            "        else:\n"
            "            total -= 1\n"
            "\n"
            "    return total\n"
            "\n"
            "print(compute([1, -2, 3, 4]))\n"
        )
        res = normalize(code, mode="ide")
        ack = await manager.load_buffer(
            res.ops,
            profile="fast",
            wpm=80,
            fmt="ide",
            max_chunk_bytes=256,
        )
        assert ack["ok"] is True
        assert ack["ops"] == len(res.ops)
        assert ack["units"] == res.total_units

        await manager.start()
        await wait_until(
            lambda: manager.state.progress == 100 and manager.state.device_state == "done",
            message="typing complete",
        )

        assert canon_cols(sim.editor.text) == canon_cols(res.normalized_text)
        assert sim.progress_log[0] == 0
        assert sim.progress_log[-1] == 100
        assert sim.progress_log == sorted(sim.progress_log)
        assert manager.state.telemetry["free_psram"] > 0
    finally:
        await sim.stop()
        await asyncio.wait_for(sim_task, timeout=5.0)


async def test_e2e_raw_round_trip(live_server):
    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.0, quiet=True)
    sim_task = asyncio.create_task(sim.run_once())
    try:
        await wait_until(lambda: manager.is_online, message="device online")

        raw_text = "  leading spaces  \n\tindented with tab\nplain line"
        res = normalize(raw_text, mode="raw")
        await manager.load_buffer(res.ops, profile="fast", wpm=80, fmt="raw")
        await manager.start()
        await wait_until(
            lambda: manager.state.device_state == "done",
            message="raw typing done",
        )
        assert sim.editor.text == res.normalized_text
    finally:
        await sim.stop()
        await asyncio.wait_for(sim_task, timeout=5.0)


async def test_e2e_pause_and_resume(live_server):
    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.02, quiet=True)
    sim_task = asyncio.create_task(sim.run_once())
    try:
        await wait_until(lambda: manager.is_online, message="device online")

        payload = "x = '" + ("abcdef0123" * 20) + "'\nprint(x)"
        res = normalize(payload, mode="ide")
        await manager.load_buffer(res.ops, profile="smooth", wpm=40, fmt="ide")
        await manager.start()

        await wait_until(
            lambda: sim.units_done >= 15,
            timeout=5.0,
            message="typing started and progressed",
        )
        await manager.pause()
        assert manager.state.device_state == "paused"
        assert sim.state == "paused"

        frozen_units = sim.units_done
        await asyncio.sleep(0.2)
        assert sim.units_done == frozen_units

        await manager.start()
        await wait_until(
            lambda: manager.state.device_state == "done",
            timeout=5.0,
            message="resumed typing finished",
        )
        assert sim.editor.text == res.normalized_text
    finally:
        await sim.stop()
        await asyncio.wait_for(sim_task, timeout=5.0)


async def test_e2e_clear_buffer(live_server):
    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.0, quiet=True)
    sim_task = asyncio.create_task(sim.run_once())
    try:
        await wait_until(lambda: manager.is_online, message="device online")
        res = normalize("a = 1", mode="ide")
        await manager.load_buffer(res.ops, profile="fast", wpm=80, fmt="ide")
        assert sim.state == "loaded"

        ack = await manager.clear()
        assert ack["ok"] is True
        assert sim.state == "idle"
        assert sim.buffer_id == ""
        assert manager.state.loaded_buffer_id is None
    finally:
        await sim.stop()
        await asyncio.wait_for(sim_task, timeout=5.0)


async def test_e2e_set_speed(live_server):
    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.0, quiet=True)
    sim_task = asyncio.create_task(sim.run_once())
    try:
        await wait_until(lambda: manager.is_online, message="device online")
        ack = await manager.set_speed("smooth", 120)
        assert ack["ok"] is True
        assert ack["profile"] == "smooth"
        assert ack["wpm"] == 120
        await wait_until(
            lambda: manager.state.telemetry.get("wpm") == 120
            and manager.state.telemetry.get("profile") == "smooth",
            message="telemetry updated after set_speed",
        )
    finally:
        await sim.stop()
        await asyncio.wait_for(sim_task, timeout=5.0)


async def test_e2e_ping_echoes_ts(live_server):
    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.0, quiet=True)
    sim_task = asyncio.create_task(sim.run_once())
    try:
        await wait_until(lambda: manager.is_online, message="device online")
        ack = await manager.ping(ts=1733840000999)
        assert ack["ok"] is True
        assert ack["ts"] == 1733840000999
    finally:
        await sim.stop()
        await asyncio.wait_for(sim_task, timeout=5.0)


async def test_e2e_load_buffer_while_typing_returns_busy(live_server):
    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.05, quiet=True)
    sim_task = asyncio.create_task(sim.run_once())
    try:
        await wait_until(lambda: manager.is_online, message="device online")
        long_res = normalize("print('" + "z" * 120 + "')", mode="ide")
        await manager.load_buffer(long_res.ops, profile="smooth", wpm=40, fmt="ide")
        await manager.start()
        await wait_until(lambda: sim.state == "typing", message="typing state")

        other = normalize("x = 2", mode="ide")
        with pytest.raises(DeviceCommandError) as exc_info:
            await manager.load_buffer(other.ops, profile="fast", wpm=80, fmt="ide")
        assert exc_info.value.error == "busy"
        await manager.clear()
    finally:
        await sim.stop()
        await asyncio.wait_for(sim_task, timeout=5.0)


async def test_e2e_wrong_token_rejected(live_server):
    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, "bad-token", time_scale=0.0, quiet=True)
    await asyncio.wait_for(sim.run_once(), timeout=5.0)
    assert sim.auth_failed is True
    assert manager.is_online is False


async def test_e2e_second_connection_replaces_first(live_server):
    ws_url, manager = live_server
    sim1 = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.0, quiet=True)
    sim2 = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.0, quiet=True)
    task1 = asyncio.create_task(sim1.run_once())
    task2 = None
    try:
        await wait_until(lambda: sim1.connected.is_set(), message="sim1 connected")
        task2 = asyncio.create_task(sim2.run_once())
        await wait_until(lambda: sim2.connected.is_set(), message="sim2 connected")
        await wait_until(lambda: sim1.replaced, message="sim1 replaced with code 4000")

        ack = await manager.ping(ts=42)
        assert ack["ok"] is True
        assert ack["ts"] == 42
    finally:
        await sim1.stop()
        await sim2.stop()
        await asyncio.wait_for(task1, timeout=5.0)
        if task2 is not None:
            await asyncio.wait_for(task2, timeout=5.0)


async def test_e2e_bot_auto_push_and_4btn_flow(live_server):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.bot.handlers import _handle_generation, on_snippet_callback
    from app.bot.keyboards import SnippetCb
    from app.snippets import SnippetStore

    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.0, quiet=True)
    sim_task = asyncio.create_task(sim.run_once())
    try:
        await wait_until(lambda: manager.is_online, message="device online")

        store = SnippetStore()
        settings = Settings(_env_file=None, auto_push_to_device=True)
        bot = SimpleNamespace(send_chat_action=AsyncMock())
        generator = SimpleNamespace(
            generate=AsyncMock(return_value="def hi():\n    return 7")
        )
        progress_msg = SimpleNamespace(delete=AsyncMock())
        sent_msg = SimpleNamespace(message_id=10, chat=SimpleNamespace(id=1))

        async def _ans(text: str, **kwargs):
            return progress_msg if "Генерирую" in text else sent_msg

        msg = SimpleNamespace(
            chat=SimpleNamespace(id=1),
            answer=AsyncMock(side_effect=_ans),
            answer_document=AsyncMock(),
        )

        # Auto-push right after generation
        await _handle_generation(
            msg,
            bot,
            generator,
            store,
            manager,
            settings,
            prompt="hi",
            raw=False,
        )
        assert sim.state == "loaded"
        snippet = next(iter(store._items.values()))
        assert snippet.buffer_id == sim.buffer_id

        cb_msg = SimpleNamespace(edit_reply_markup=AsyncMock())
        cb = SimpleNamespace(message=cb_msg, answer=AsyncMock())

        # Toggle mode 💻 IDE -> 📝 Raw re-pushes automatically
        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="mode"), manager, store
        )
        assert snippet.mode == "raw"
        assert sim.fmt == "raw"
        assert sim.state == "loaded"

        # Start typing via ▶️ Старт
        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="toggle"), manager, store
        )
        await wait_until(lambda: manager.state.device_state == "done", message="done")
        assert sim.editor.text == "def hi():\n    return 7"

        # Clear via 🗑 Сброс
        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="clear"), manager, store
        )
        assert sim.state == "idle"
    finally:
        await sim.stop()
        await asyncio.wait_for(sim_task, timeout=5.0)


async def test_e2e_clear_push_and_mode_while_typing_no_busy(live_server):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.bot.handlers import _handle_generation, on_snippet_callback
    from app.bot.keyboards import SnippetCb
    from app.snippets import SnippetStore

    ws_url, manager = live_server
    sim = SimulatedDevice(ws_url, TEST_TOKEN, time_scale=0.05, quiet=True)
    sim_task = asyncio.create_task(sim.run_once())
    try:
        await wait_until(lambda: manager.is_online, message="device online")

        store = SnippetStore()
        settings = Settings(_env_file=None, auto_push_to_device=True)
        bot = SimpleNamespace(send_chat_action=AsyncMock())
        long_code = "val = '" + ("0123456789" * 25) + "'\nprint(val)"
        generator = SimpleNamespace(generate=AsyncMock(return_value=long_code))
        progress_msg = SimpleNamespace(delete=AsyncMock())
        sent_msg = SimpleNamespace(message_id=20, chat=SimpleNamespace(id=1))

        async def _ans(text: str, **kwargs):
            return progress_msg if "Генерирую" in text else sent_msg

        msg = SimpleNamespace(
            chat=SimpleNamespace(id=1),
            answer=AsyncMock(side_effect=_ans),
            answer_document=AsyncMock(),
        )

        await _handle_generation(
            msg,
            bot,
            generator,
            store,
            manager,
            settings,
            prompt="long code",
            raw=False,
        )
        snippet = next(iter(store._items.values()))
        cb_msg = SimpleNamespace(edit_reply_markup=AsyncMock())
        cb = SimpleNamespace(message=cb_msg, answer=AsyncMock())

        # Start typing -> active typing state
        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="toggle"), manager, store
        )
        await wait_until(lambda: sim.state == "typing", message="typing active")

        # Mode switch WHILE typing -> forces clear + load_buffer, resets button to ▶️ Старт
        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="mode"), manager, store
        )
        assert sim.state == "loaded"
        assert sim.fmt == "raw"
        assert (
            cb_msg.edit_reply_markup.await_args.kwargs["reply_markup"]
            .inline_keyboard[0][1]
            .text
            == "▶️ Старт"
        )

        # Start again -> pause -> force 🔄 Буфер while paused -> no busy error
        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="toggle"), manager, store
        )
        await wait_until(lambda: sim.state == "typing", message="typing again")
        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="toggle"), manager, store
        )
        assert sim.state == "paused"

        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="push"), manager, store
        )
        assert sim.state == "loaded"

        # Start and then 🗑 Сброс while typing -> immediately idle & button resets to ▶️ Старт
        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="toggle"), manager, store
        )
        await wait_until(lambda: sim.state == "typing", message="typing 3rd")
        await on_snippet_callback(
            cb, SnippetCb(sid=snippet.sid, action="clear"), manager, store
        )
        assert sim.state == "idle"
        assert (
            cb_msg.edit_reply_markup.await_args.kwargs["reply_markup"]
            .inline_keyboard[0][1]
            .text
            == "▶️ Старт"
        )
    finally:
        await sim.stop()
        await asyncio.wait_for(sim_task, timeout=5.0)
