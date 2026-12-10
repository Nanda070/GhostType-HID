"""Unit tests for Telegram bot auto-push, 4-button callbacks, and /speed."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.filters import CommandObject

from app.bot.handlers import (
    _handle_generation,
    cmd_help,
    cmd_speed,
    cmd_status,
    cmd_type,
    on_image_document,
    on_photo,
    on_snippet_callback,
    on_text,
)
from app.bot.keyboards import SnippetCb
from app.config import Settings
from app.snippets import SnippetStore
from app.ws_manager import DeviceManager


class _FakeWs:
    def __init__(self, auto_state_map: dict[str, str] | None = None) -> None:
        self.commands: list[dict] = []
        self.mgr: DeviceManager | None = None
        self.auto_state_map = auto_state_map or {
            "load_buffer": "loaded",
            "start": "typing",
            "pause": "paused",
            "clear": "idle",
            "set_speed": "loaded",
        }

    async def send_text(self, data: str) -> None:
        msg = json.loads(data)
        self.commands.append(msg)
        cmd_type_name = msg["type"]
        next_state = self.auto_state_map.get(cmd_type_name, "idle")
        ack = {
            "type": "ack",
            "ref": msg["id"],
            "cmd": cmd_type_name,
            "ok": True,
            "error": None,
            "state": next_state,
        }
        if cmd_type_name == "load_buffer":
            ack["ops"] = len(msg.get("commands", []))
            ack["units"] = msg.get("total_units", 0)
        assert self.mgr is not None
        asyncio.get_running_loop().call_soon(
            lambda: asyncio.create_task(self.mgr.handle_message(json.dumps(ack)))
        )

    async def close(self, code: int = 1000, reason: str = "") -> None:
        return None


def _make_message() -> SimpleNamespace:
    progress_msg = SimpleNamespace(delete=AsyncMock())
    sent_msg = SimpleNamespace(message_id=777, chat=SimpleNamespace(id=555))

    async def _answer(text: str, **kwargs):
        if "Генерирую" in text:
            return progress_msg
        return sent_msg

    return SimpleNamespace(
        chat=SimpleNamespace(id=555),
        answer=AsyncMock(side_effect=_answer),
        answer_document=AsyncMock(),
    )


async def test_auto_push_on_generation_online_and_offline():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    ws = _FakeWs()
    ws.mgr = mgr
    await mgr.attach(ws)

    store = SnippetStore()
    settings = Settings(_env_file=None, auto_push_to_device=True)
    bot = SimpleNamespace(send_chat_action=AsyncMock())
    generator = SimpleNamespace(generate=AsyncMock(return_value="print(42)"))
    msg = _make_message()

    await _handle_generation(
        msg,
        bot,
        generator,
        store,
        mgr,
        settings,
        prompt="print 42",
        raw=False,
    )

    assert len(ws.commands) == 1
    assert ws.commands[0]["type"] == "load_buffer"
    assert ws.commands[0]["profile"] == "fast"
    assert ws.commands[0]["format"] == "ide"
    assert len(store) == 1
    snippet = next(iter(store._items.values()))
    assert snippet.buffer_id is not None

    # Last answer call contains the snippet + buffer confirmation and 1-row 4-button markup
    last_call = msg.answer.await_args_list[-1]
    assert "✅ В буфере ESP32" in last_call.args[0]
    markup = last_call.kwargs["reply_markup"]
    assert len(markup.inline_keyboard) == 1
    assert len(markup.inline_keyboard[0]) == 4

    await mgr.detach(ws)

    # Now offline with require_online_for_ai=False -> generates and warns ESP32 Offline
    settings_allow_offline = Settings(
        _env_file=None, auto_push_to_device=True, require_online_for_ai=False
    )
    msg_off = _make_message()
    await _handle_generation(
        msg_off,
        bot,
        generator,
        store,
        mgr,
        settings_allow_offline,
        prompt="print 42",
        raw=False,
    )
    last_off = msg_off.answer.await_args_list[-1]
    assert "ESP32 Offline" in last_off.args[0]
    assert "🔄 Буфер" in last_off.args[0]


async def test_offline_blocks_ai_and_type_immediately():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    assert mgr.is_device_online() is False

    store = SnippetStore()
    settings = Settings(_env_file=None)
    assert settings.require_online_for_ai is True

    bot = SimpleNamespace(
        send_chat_action=AsyncMock(),
        download=AsyncMock(),
    )
    generator = SimpleNamespace(generate=AsyncMock(return_value="should not run"))

    # Text (regular & raw)
    for text_val in ("write quicksort", "explain this raw"):
        msg = _make_message()
        msg.text = text_val
        await on_text(msg, bot, generator, store, mgr, settings)
        msg.answer.assert_awaited_once_with("device offline")

    # Photo
    photo_msg = _make_message()
    photo_msg.photo = [SimpleNamespace(file_id="p1")]
    photo_msg.caption = "solve"
    await on_photo(photo_msg, bot, generator, store, mgr, settings)
    photo_msg.answer.assert_awaited_once_with("device offline")

    # Image document
    doc_msg = _make_message()
    doc_msg.document = SimpleNamespace(file_id="d1", mime_type="image/png")
    doc_msg.caption = "raw"
    await on_image_document(doc_msg, bot, generator, store, mgr, settings)
    doc_msg.answer.assert_awaited_once_with("device offline")

    # /type
    type_msg = _make_message()
    await cmd_type(
        type_msg,
        CommandObject(prefix="/", command="type", args="hello"),
        store,
        mgr,
        settings,
    )
    type_msg.answer.assert_awaited_once_with("device offline")

    generator.generate.assert_not_awaited()
    bot.download.assert_not_awaited()
    bot.send_chat_action.assert_not_awaited()

    # /start and /status still work when offline
    help_msg = _make_message()
    await cmd_help(help_msg)
    assert "ESP32-HID-Bridge" in help_msg.answer.await_args.args[0]

    tracker = SimpleNamespace(register=lambda cid, mid: None)
    status_msg = _make_message()
    await cmd_status(status_msg, mgr, tracker)
    assert "Offline" in status_msg.answer.await_args.args[0]


async def test_raw_mode_skips_auto_push_even_when_online():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    ws = _FakeWs()
    ws.mgr = mgr
    await mgr.attach(ws)

    store = SnippetStore()
    settings = Settings(_env_file=None, auto_push_to_device=True)
    bot = SimpleNamespace(send_chat_action=AsyncMock())
    generator = SimpleNamespace(generate=AsyncMock(return_value="Краткий ответ на русском."))
    msg = _make_message()

    await _handle_generation(
        msg,
        bot,
        generator,
        store,
        mgr,
        settings,
        prompt="что это",
        raw=True,
    )

    assert ws.commands == []
    last_call = msg.answer.await_args_list[-1]
    assert last_call.args[0] == "Краткий ответ на русском."
    assert "<pre><code>" not in last_call.args[0]
    await mgr.detach(ws)


async def test_auto_push_on_cmd_type_respects_setting():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    ws = _FakeWs()
    ws.mgr = mgr
    await mgr.attach(ws)

    store = SnippetStore()
    settings_on = Settings(_env_file=None, auto_push_to_device=True)
    msg = _make_message()
    await cmd_type(
        msg,
        CommandObject(prefix="/", command="type", args="x = 1"),
        store,
        mgr,
        settings_on,
    )
    assert [c["type"] for c in ws.commands] == ["load_buffer"]
    assert "✅ В буфере ESP32" in msg.answer.await_args.args[0]

    # When disabled, no load_buffer is sent
    ws.commands.clear()
    settings_off = Settings(_env_file=None, auto_push_to_device=False)
    msg2 = _make_message()
    await cmd_type(
        msg2,
        CommandObject(prefix="/", command="type", args="y = 2"),
        store,
        mgr,
        settings_off,
    )
    assert ws.commands == []
    assert "Автоотправка выключена" in msg2.answer.await_args.args[0]
    await mgr.detach(ws)


async def test_callbacks_push_toggle_clear_and_mode():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    ws = _FakeWs()
    ws.mgr = mgr
    await mgr.attach(ws)

    store = SnippetStore()
    snippet = store.add(text="def f():\n    return 1", mode="ide", profile="fast", wpm=80, chat_id=1)

    cb_message = SimpleNamespace(edit_reply_markup=AsyncMock())
    cb = SimpleNamespace(message=cb_message, answer=AsyncMock())

    # 1. 🔄 Буфер -> clear + load_buffer
    await on_snippet_callback(cb, SnippetCb(sid=snippet.sid, action="push"), mgr, store)
    assert [c["type"] for c in ws.commands] == ["clear", "load_buffer"]
    assert snippet.buffer_id is not None

    # 2. ▶️ Старт -> start -> button flips to ⏸ Пауза
    ws.commands.clear()
    await on_snippet_callback(cb, SnippetCb(sid=snippet.sid, action="toggle"), mgr, store)
    assert [c["type"] for c in ws.commands] == ["start"]
    markup_typing = cb_message.edit_reply_markup.await_args.kwargs["reply_markup"]
    assert markup_typing.inline_keyboard[0][1].text == "⏸ Пауза"

    # 3. ⏸ Пауза -> pause -> button flips back to ▶️ Старт
    ws.commands.clear()
    await on_snippet_callback(cb, SnippetCb(sid=snippet.sid, action="toggle"), mgr, store)
    assert [c["type"] for c in ws.commands] == ["pause"]
    markup_paused = cb_message.edit_reply_markup.await_args.kwargs["reply_markup"]
    assert markup_paused.inline_keyboard[0][1].text == "▶️ Старт"

    # 4. 💻 IDE -> 📝 Raw -> forces clear + load_buffer when online
    ws.commands.clear()
    await on_snippet_callback(cb, SnippetCb(sid=snippet.sid, action="mode"), mgr, store)
    assert snippet.mode == "raw"
    assert [c["type"] for c in ws.commands] == ["clear", "load_buffer"]
    assert ws.commands[1]["format"] == "raw"
    markup_raw = cb_message.edit_reply_markup.await_args.kwargs["reply_markup"]
    assert markup_raw.inline_keyboard[0][3].text == "📝 Raw"
    assert markup_raw.inline_keyboard[0][1].text == "▶️ Старт"

    # 5. 🗑 Сброс -> clear
    ws.commands.clear()
    await on_snippet_callback(cb, SnippetCb(sid=snippet.sid, action="clear"), mgr, store)
    assert [c["type"] for c in ws.commands] == ["clear"]
    assert snippet.buffer_id is None

    await mgr.detach(ws)


async def test_cmd_speed_sets_fast_and_smooth():
    mgr = DeviceManager(ack_timeout=1.0, ping_interval=0.0)
    ws = _FakeWs()
    ws.mgr = mgr
    await mgr.attach(ws)
    settings = Settings(_env_file=None)

    msg = _make_message()
    await cmd_speed(msg, CommandObject(prefix="/", command="speed", args="smooth 115"), mgr, settings)
    assert ws.commands[-1]["type"] == "set_speed"
    assert ws.commands[-1]["profile"] == "smooth"
    assert ws.commands[-1]["wpm"] == 120
    assert "Smooth (120 WPM)" in msg.answer.await_args.args[0]

    msg2 = _make_message()
    await cmd_speed(msg2, CommandObject(prefix="/", command="speed", args="fast"), mgr, settings)
    assert ws.commands[-1]["profile"] == "fast"
    assert "Fast (Burst)" in msg2.answer.await_args.args[0]

    await mgr.detach(ws)
