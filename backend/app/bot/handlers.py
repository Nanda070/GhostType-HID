"""Telegram bot command, media, text, and inline button handlers."""

from __future__ import annotations

import html
import io
import logging
import re

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from app.bot.keyboards import SnippetCb, build_snippet_keyboard
from app.bot.status import StatusTracker, format_status
from app.claude_client import GeneratorNotConfigured, SnippetGenerator
from app.config import Settings
from app.services import push_text_to_device
from app.snippets import Snippet, SnippetStore
from app.ws_manager import (
    DeviceCommandError,
    DeviceManager,
    DeviceOfflineError,
    DeviceTimeoutError,
)

logger = logging.getLogger(__name__)
router = Router(name="hid_bridge")

_RAW_WORD_RE = re.compile(r"\braw\b", re.IGNORECASE)
_MAX_HTML_SNIPPET_LEN = 3800


def parse_request(text: str | None) -> tuple[str | None, bool]:
    """Extract optional 'raw' flag as a whole word and return (cleaned_prompt, is_raw)."""
    if not text:
        return None, False
    is_raw = bool(_RAW_WORD_RE.search(text))
    cleaned = _RAW_WORD_RE.sub("", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return (cleaned or None), is_raw


async def _send_snippet_message(
    message: Message,
    snippet: Snippet,
) -> None:
    keyboard = build_snippet_keyboard(snippet)
    escaped = html.escape(snippet.text)
    if len(escaped) <= _MAX_HTML_SNIPPET_LEN:
        sent = await message.answer(
            f"<pre><code>{escaped}</code></pre>",
            reply_markup=keyboard,
        )
        snippet.message_id = sent.message_id
    else:
        doc = BufferedInputFile(snippet.text.encode("utf-8"), filename="snippet.txt")
        await message.answer_document(doc, caption="Сниппет слишком большой для сообщения.")
        sent = await message.answer(
            f"📄 Сниппет <code>{snippet.sid}</code> ({len(snippet.text)} символов):",
            reply_markup=keyboard,
        )
        snippet.message_id = sent.message_id


async def _handle_generation(
    message: Message,
    bot: Bot,
    generator: SnippetGenerator,
    store: SnippetStore,
    settings: Settings,
    *,
    prompt: str | None,
    raw: bool,
    image: bytes | None = None,
    media_type: str = "image/jpeg",
) -> None:
    await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    progress_msg = await message.answer("⏳ Генерирую…")
    try:
        generated = await generator.generate(
            prompt,
            image=image,
            media_type=media_type,
            raw=raw,
        )
    except GeneratorNotConfigured:
        await message.answer(
            "⚠️ Claude API не настроен. Укажите <code>ANTHROPIC_API_KEY</code> в <code>backend/.env</code>."
        )
        return
    except Exception as exc:
        logger.exception("Claude generation failed")
        await message.answer(f"❌ Ошибка генерации: <code>{html.escape(str(exc))}</code>")
        return
    finally:
        try:
            await progress_msg.delete()
        except Exception:
            pass

    if not generated.strip():
        await message.answer("⚠️ Модель вернула пустой ответ.")
        return

    snippet = store.add(
        text=generated,
        mode="raw" if raw else "ide",
        profile="fast",
        wpm=settings.default_wpm,
        chat_id=message.chat.id,
    )
    await _send_snippet_message(message, snippet)


@router.message(Command("start", "help"))
async def cmd_help(message: Message) -> None:
    text = (
        "<b>ESP32-HID-Bridge</b>\n\n"
        "Отправьте текстовый запрос или скриншот кода/диаграммы — я сгенерирую чистый сниппет "
        "и подготовлю его к печати через ESP32-S3.\n\n"
        "<b>Команды:</b>\n"
        "• <code>/status</code> — статус ESP32, PSRAM и живой прогресс печати\n"
        "• <code>/type &lt;текст&gt;</code> — подготовить текст напрямую без AI\n"
        "• Добавьте слово <code>raw</code> в запрос или подпись для режима Raw Text\n"
    )
    await message.answer(text)


@router.message(Command("status"))
async def cmd_status(
    message: Message,
    manager: DeviceManager,
    status_tracker: StatusTracker,
) -> None:
    sent = await message.answer(format_status(manager.state))
    status_tracker.register(sent.chat.id, sent.message_id)


@router.message(Command("type"))
async def cmd_type(
    message: Message,
    command: CommandObject,
    store: SnippetStore,
    settings: Settings,
) -> None:
    payload = (command.args or "").strip("\r\n")
    if not payload:
        await message.answer("Использование: <code>/type print('hello')</code>")
        return
    snippet = store.add(
        text=payload,
        mode="ide",
        profile="fast",
        wpm=settings.default_wpm,
        chat_id=message.chat.id,
    )
    await _send_snippet_message(message, snippet)


@router.message(F.photo)
async def on_photo(
    message: Message,
    bot: Bot,
    generator: SnippetGenerator,
    store: SnippetStore,
    settings: Settings,
) -> None:
    assert message.photo
    photo = message.photo[-1]
    buf = io.BytesIO()
    await bot.download(photo, destination=buf)
    prompt, is_raw = parse_request(message.caption)
    await _handle_generation(
        message,
        bot,
        generator,
        store,
        settings,
        prompt=prompt,
        raw=is_raw,
        image=buf.getvalue(),
        media_type="image/jpeg",
    )


@router.message(F.document & F.document.mime_type.startswith("image/"))
async def on_image_document(
    message: Message,
    bot: Bot,
    generator: SnippetGenerator,
    store: SnippetStore,
    settings: Settings,
) -> None:
    assert message.document
    buf = io.BytesIO()
    await bot.download(message.document, destination=buf)
    prompt, is_raw = parse_request(message.caption)
    mime = message.document.mime_type or "image/png"
    await _handle_generation(
        message,
        bot,
        generator,
        store,
        settings,
        prompt=prompt,
        raw=is_raw,
        image=buf.getvalue(),
        media_type=mime,
    )


@router.message(F.text & ~F.text.startswith("/"))
async def on_text(
    message: Message,
    bot: Bot,
    generator: SnippetGenerator,
    store: SnippetStore,
    settings: Settings,
) -> None:
    prompt, is_raw = parse_request(message.text)
    if not prompt:
        await message.answer("Укажите текст запроса (помимо флага raw).")
        return
    await _handle_generation(
        message,
        bot,
        generator,
        store,
        settings,
        prompt=prompt,
        raw=is_raw,
    )


async def _refresh_markup(callback: CallbackQuery, snippet: Snippet) -> None:
    if callback.message is None:
        return
    try:
        await callback.message.edit_reply_markup(
            reply_markup=build_snippet_keyboard(snippet)
        )
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            logger.debug("Failed to update snippet keyboard: %s", exc)


@router.callback_query(SnippetCb.filter())
async def on_snippet_callback(
    callback: CallbackQuery,
    callback_data: SnippetCb,
    manager: DeviceManager,
    store: SnippetStore,
) -> None:
    snippet = store.get(callback_data.sid)
    if snippet is None:
        await callback.answer("Сниппет устарел или не найден.", show_alert=True)
        return

    action = callback_data.action

    if action in ("pf", "ps"):
        snippet.profile = "fast" if action == "pf" else "smooth"
        await _refresh_markup(callback, snippet)
        if (
            snippet.buffer_id
            and snippet.buffer_id == manager.state.loaded_buffer_id
            and manager.is_online
        ):
            try:
                await manager.set_speed(snippet.profile, snippet.wpm)
            except Exception as exc:
                await callback.answer(f"Ошибка set_speed: {exc}", show_alert=True)
                return
        label = "Fast (Burst)" if snippet.profile == "fast" else f"Smooth ({snippet.wpm} WPM)"
        await callback.answer(f"Профиль: {label}")
        return

    if action in ("mi", "mr"):
        snippet.mode = "ide" if action == "mi" else "raw"
        snippet.buffer_id = None  # Re-upload required when formatting mode changes.
        await _refresh_markup(callback, snippet)
        await callback.answer(
            "Режим: IDE Auto-Indent" if snippet.mode == "ide" else "Режим: Raw Text"
        )
        return

    if action == "send":
        if not manager.is_online:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
            return
        try:
            push = await push_text_to_device(
                manager,
                snippet.text,
                mode=snippet.mode,
                profile=snippet.profile,
                wpm=snippet.wpm,
            )
            snippet.buffer_id = push.buffer_id
            await callback.answer(
                f"✅ В буфере: {push.result.total_units} ед. ({len(push.result.ops)} оп.)"
            )
        except DeviceOfflineError:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
        except DeviceCommandError as exc:
            await callback.answer(f"⚠️ Устройство отклонило команду: {exc.error}", show_alert=True)
        except DeviceTimeoutError:
            await callback.answer("⏱ Таймаут ответа от ESP32", show_alert=True)
        return

    if action == "toggle":
        if not manager.is_online:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
            return
        try:
            if manager.state.device_state == "typing":
                await manager.pause()
                await callback.answer("⏸ Пауза")
                return
            if (
                not snippet.buffer_id
                or snippet.buffer_id != manager.state.loaded_buffer_id
            ):
                push = await push_text_to_device(
                    manager,
                    snippet.text,
                    mode=snippet.mode,
                    profile=snippet.profile,
                    wpm=snippet.wpm,
                )
                snippet.buffer_id = push.buffer_id
            await manager.start()
            await callback.answer("▶️ Печать запущена")
        except DeviceOfflineError:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
        except DeviceCommandError as exc:
            await callback.answer(f"⚠️ Ошибка: {exc.error}", show_alert=True)
        except DeviceTimeoutError:
            await callback.answer("⏱ Таймаут ответа от ESP32", show_alert=True)
        return

    if action == "clear":
        if not manager.is_online:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
            return
        try:
            await manager.clear()
            snippet.buffer_id = None
            await callback.answer("🗑 Буфер очищен")
        except DeviceOfflineError:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
        except DeviceCommandError as exc:
            await callback.answer(f"⚠️ Ошибка: {exc.error}", show_alert=True)
        except DeviceTimeoutError:
            await callback.answer("⏱ Таймаут ответа от ESP32", show_alert=True)
        return

    await callback.answer("Неизвестное действие", show_alert=True)
