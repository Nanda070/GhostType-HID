"""Inline keyboards and callback data for snippet control in Telegram."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.snippets import Snippet


class SnippetCb(CallbackData, prefix="s"):
    sid: str
    action: str  # push | toggle | clear | mode


def build_snippet_keyboard(
    snippet: Snippet,
    *,
    typing: bool = False,
) -> InlineKeyboardMarkup:
    """Build single-row 4-button inline control keyboard for a snippet."""

    def cb(action: str) -> str:
        return SnippetCb(sid=snippet.sid, action=action).pack()

    toggle_label = "⏸ Пауза" if typing else "▶️ Старт"
    mode_label = "💻 IDE" if snippet.mode == "ide" else "📝 Raw"

    row = [
        InlineKeyboardButton(text="🔄 Буфер", callback_data=cb("push")),
        InlineKeyboardButton(text=toggle_label, callback_data=cb("toggle")),
        InlineKeyboardButton(text="🗑 Сброс", callback_data=cb("clear")),
        InlineKeyboardButton(text=mode_label, callback_data=cb("mode")),
    ]
    return InlineKeyboardMarkup(inline_keyboard=[row])
