"""Unit tests for single-row Telegram snippet inline keyboard."""

from __future__ import annotations

from app.bot.keyboards import SnippetCb, build_snippet_keyboard
from app.snippets import Snippet


def test_snippet_keyboard_single_row_ide_idle():
    snippet = Snippet(
        sid="a1b2c3d4",
        text="print(1)",
        mode="ide",
        profile="fast",
        wpm=80,
        chat_id=123,
    )
    kb = build_snippet_keyboard(snippet, typing=False)
    rows = kb.inline_keyboard
    assert len(rows) == 1
    assert len(rows[0]) == 4

    labels = [btn.text for btn in rows[0]]
    assert labels == ["🔄 Буфер", "▶️ Старт", "🗑 Сброс", "💻 IDE"]

    actions = [SnippetCb.unpack(btn.callback_data).action for btn in rows[0]]
    assert actions == ["push", "toggle", "clear", "mode"]

    for btn in rows[0]:
        assert btn.callback_data is not None
        assert len(btn.callback_data.encode("utf-8")) <= 64
        assert SnippetCb.unpack(btn.callback_data).sid == "a1b2c3d4"


def test_snippet_keyboard_raw_and_typing_state():
    snippet = Snippet(
        sid="deadbeef",
        text="hello",
        mode="raw",
        profile="fast",
        wpm=80,
        chat_id=123,
    )
    kb = build_snippet_keyboard(snippet, typing=True)
    rows = kb.inline_keyboard
    assert len(rows) == 1
    labels = [btn.text for btn in rows[0]]
    assert labels == ["🔄 Буфер", "⏸ Пауза", "🗑 Сброс", "📝 Raw"]
