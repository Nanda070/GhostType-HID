"""Unit tests for Telegram snippet inline keyboards."""

from __future__ import annotations

from app.bot.keyboards import SnippetCb, build_snippet_keyboard
from app.snippets import Snippet


def test_snippet_keyboard_layout_and_selection():
    snippet = Snippet(
        sid="a1b2c3d4",
        text="print(1)",
        mode="ide",
        profile="fast",
        wpm=80,
        chat_id=123,
    )
    kb = build_snippet_keyboard(snippet)
    rows = kb.inline_keyboard
    assert len(rows) == 4
    assert len(rows[0]) == 2
    assert len(rows[1]) == 2
    assert len(rows[2]) == 1
    assert len(rows[3]) == 2

    # Fast and IDE are selected
    assert rows[0][0].text.startswith("✅ ")
    assert not rows[0][1].text.startswith("✅ ")
    assert "80 WPM" in rows[0][1].text
    assert rows[1][0].text.startswith("✅ ")
    assert not rows[1][1].text.startswith("✅ ")

    # All callback_data fit well within Telegram's 64-byte limit and unpack cleanly
    for row in rows:
        for btn in row:
            assert btn.callback_data is not None
            assert len(btn.callback_data.encode("utf-8")) <= 64
            parsed = SnippetCb.unpack(btn.callback_data)
            assert parsed.sid == "a1b2c3d4"


def test_snippet_keyboard_smooth_and_raw_selected():
    snippet = Snippet(
        sid="deadbeef",
        text="hello",
        mode="raw",
        profile="smooth",
        wpm=110,
        chat_id=123,
    )
    kb = build_snippet_keyboard(snippet)
    rows = kb.inline_keyboard
    assert not rows[0][0].text.startswith("✅ ")
    assert rows[0][1].text.startswith("✅ ")
    assert "110 WPM" in rows[0][1].text
    assert not rows[1][0].text.startswith("✅ ")
    assert rows[1][1].text.startswith("✅ ")
