"""Inline keyboards and callback data for snippet control in Telegram."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.snippets import Snippet


class SnippetCb(CallbackData, prefix="s"):
    sid: str
    action: str  # pf | ps | mi | mr | send | toggle | clear


def build_snippet_keyboard(
    snippet: Snippet, wpm: int | None = None
) -> InlineKeyboardMarkup:
    """Build 4-row inline control keyboard for a generated snippet."""
    eff_wpm = snippet.wpm if wpm is None else wpm

    fast_label = "⚡ Fast (Burst)"
    smooth_label = f"⏱ Smooth ({eff_wpm} WPM)"
    if snippet.profile == "fast":
        fast_label = f"✅ {fast_label}"
    else:
        smooth_label = f"✅ {smooth_label}"

    ide_label = "💻 IDE Auto-Indent"
    raw_label = "📝 Raw Text"
    if snippet.mode == "ide":
        ide_label = f"✅ {ide_label}"
    else:
        raw_label = f"✅ {raw_label}"

    def cb(action: str) -> str:
        return SnippetCb(sid=snippet.sid, action=action).pack()

    rows = [
        [
            InlineKeyboardButton(text=fast_label, callback_data=cb("pf")),
            InlineKeyboardButton(text=smooth_label, callback_data=cb("ps")),
        ],
        [
            InlineKeyboardButton(text=ide_label, callback_data=cb("mi")),
            InlineKeyboardButton(text=raw_label, callback_data=cb("mr")),
        ],
        [
            InlineKeyboardButton(
                text="📤 Отправить в буфер ESP32", callback_data=cb("send")
            ),
        ],
        [
            InlineKeyboardButton(text="▶️ Старт / Пауза", callback_data=cb("toggle")),
            InlineKeyboardButton(text="🗑 Очистить буфер", callback_data=cb("clear")),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)
