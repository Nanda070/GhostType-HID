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
from app.protocol import clamp_wpm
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


async def _force_clear_and_push(
    manager: DeviceManager,
    snippet: Snippet,
) -> int:
    """Stop any active/paused typing via clear and upload snippet to ESP32 buffer."""
    await manager.clear()
    push = await push_text_to_device(
        manager,
        snippet.text,
        mode=snippet.mode,
        profile=snippet.profile,
        wpm=snippet.wpm,
    )
    snippet.buffer_id = push.buffer_id
    return push.result.total_units


async def _auto_push_snippet(
    snippet: Snippet,
    manager: DeviceManager,
    settings: Settings,
    *,
    is_raw_request: bool = False,
) -> str:
    """Automatically upload generated code to ESP32 buffer when enabled and online."""
    if is_raw_request:
        return ""
    if not settings.auto_push_to_device:
        return "\n\nℹ️ Автоотправка выключена — нажми 🔄 Буфер"
    if not manager.is_online:
        return "\n\n⚠️ ESP32 Offline — нажми 🔄 Буфер после подключения"
    try:
        push = await push_text_to_device(
            manager,
            snippet.text,
            mode=snippet.mode,
            profile=snippet.profile,
            wpm=snippet.wpm,
        )
        snippet.buffer_id = push.buffer_id
        return f"\n\n✅ В буфере ESP32 ({push.result.total_units} ед.)"
    except DeviceOfflineError:
        return "\n\n⚠️ ESP32 Offline — нажми 🔄 Буфер после подключения"
    except DeviceCommandError as exc:
        return f"\n\n⚠️ Буфер занят ({html.escape(exc.error)}) — нажми 🔄 Буфер"
    except DeviceTimeoutError:
        return "\n\n⏱ Таймаут ESP32 — нажми 🔄 Буфер"


async def _send_snippet_message(
    message: Message,
    snippet: Snippet,
    *,
    status_line: str = "",
    typing: bool = False,
    plain_text: bool = False,
) -> None:
    keyboard = build_snippet_keyboard(snippet, typing=typing)
    escaped = html.escape(snippet.text)
    if len(escaped) <= _MAX_HTML_SNIPPET_LEN:
        body = (
            f"{escaped}{status_line}"
            if plain_text
            else f"<pre><code>{escaped}</code></pre>{status_line}"
        )
        sent = await message.answer(body, reply_markup=keyboard)
        snippet.message_id = sent.message_id
    else:
        fname = "response.txt" if plain_text else "snippet.txt"
        doc = BufferedInputFile(snippet.text.encode("utf-8"), filename=fname)
        await message.answer_document(doc, caption="Ответ слишком большой для одного сообщения.")
        sent = await message.answer(
            f"📄 Сниппет <code>{snippet.sid}</code> ({len(snippet.text)} симв.){status_line}",
            reply_markup=keyboard,
        )
        snippet.message_id = sent.message_id


def _is_offline_blocked(manager: DeviceManager, settings: Settings) -> bool:
    return settings.require_online_for_ai and not manager.is_device_online()


async def _handle_generation(
    message: Message,
    bot: Bot,
    generator: SnippetGenerator,
    store: SnippetStore,
    manager: DeviceManager,
    settings: Settings,
    *,
    prompt: str | None,
    raw: bool,
    image: bytes | None = None,
    media_type: str = "image/jpeg",
) -> None:
    if _is_offline_blocked(manager, settings):
        await message.answer("device offline")
        return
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
    status_line = await _auto_push_snippet(
        snippet,
        manager,
        settings,
        is_raw_request=raw,
    )
    await _send_snippet_message(
        message,
        snippet,
        status_line=status_line,
        typing=(manager.state.device_state == "typing"),
        plain_text=raw,
    )


@router.message(Command("start", "help"))
async def cmd_help(message: Message) -> None:
    text = (
        "<b>ESP32-HID-Bridge</b>\n\n"
        "Отправьте текстовый запрос или скриншот — код автоматически загрузится в буфер ESP32-S3.\n\n"
        "<b>Команды:</b>\n"
        "• <code>/status</code> — статус ESP32, PSRAM и прогресс печати\n"
        "• <code>/type &lt;текст&gt;</code> — отправить текст напрямую без AI\n"
        "• <code>/speed fast</code> или <code>/speed smooth 80</code> — профиль скорости\n"
        "• Слово <code>raw</code> в запросе — режим Raw Text без автоотступов\n"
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


@router.message(Command("speed"))
async def cmd_speed(
    message: Message,
    command: CommandObject,
    manager: DeviceManager,
    settings: Settings,
) -> None:
    args = (command.args or "").strip().split()
    if not args:
        await message.answer(
            "Использование: <code>/speed fast</code> или <code>/speed smooth 80</code>"
        )
        return

    first = args[0].lower()
    if first == "fast":
        profile = "fast"
        wpm = settings.default_wpm
    elif first == "smooth":
        profile = "smooth"
        if len(args) >= 2:
            try:
                wpm = clamp_wpm(int(args[1]))
            except ValueError:
                await message.answer("Укажите число WPM от 40 до 180, например: <code>/speed smooth 90</code>")
                return
        else:
            wpm = settings.default_wpm
    else:
        try:
            wpm = clamp_wpm(int(first))
            profile = "smooth"
        except ValueError:
            await message.answer(
                "Использование: <code>/speed fast</code> или <code>/speed smooth 80</code>"
            )
            return

    if not manager.is_online:
        await message.answer("🔴 ESP32 Offline — нельзя изменить скорость.")
        return

    try:
        await manager.set_speed(profile, wpm)
    except DeviceOfflineError:
        await message.answer("🔴 ESP32 Offline")
        return
    except DeviceCommandError as exc:
        await message.answer(f"⚠️ Устройство отклонило команду: <code>{html.escape(exc.error)}</code>")
        return
    except DeviceTimeoutError:
        await message.answer("⏱ Таймаут ответа от ESP32")
        return

    if profile == "fast":
        await message.answer("⚡ Профиль скорости: <b>Fast (Burst)</b>")
    else:
        await message.answer(f"⏱ Профиль скорости: <b>Smooth ({wpm} WPM)</b>")


@router.message(Command("type"))
async def cmd_type(
    message: Message,
    command: CommandObject,
    store: SnippetStore,
    manager: DeviceManager,
    settings: Settings,
) -> None:
    if _is_offline_blocked(manager, settings):
        await message.answer("device offline")
        return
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
    status_line = await _auto_push_snippet(
        snippet,
        manager,
        settings,
        is_raw_request=False,
    )
    await _send_snippet_message(
        message,
        snippet,
        status_line=status_line,
        typing=(manager.state.device_state == "typing"),
        plain_text=False,
    )


@router.message(F.photo)
async def on_photo(
    message: Message,
    bot: Bot,
    generator: SnippetGenerator,
    store: SnippetStore,
    manager: DeviceManager,
    settings: Settings,
) -> None:
    if _is_offline_blocked(manager, settings):
        await message.answer("device offline")
        return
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
        manager,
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
    manager: DeviceManager,
    settings: Settings,
) -> None:
    if _is_offline_blocked(manager, settings):
        await message.answer("device offline")
        return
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
        manager,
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
    manager: DeviceManager,
    settings: Settings,
) -> None:
    if _is_offline_blocked(manager, settings):
        await message.answer("device offline")
        return
    prompt, is_raw = parse_request(message.text)
    if not prompt:
        await message.answer("Укажите текст запроса (помимо флага raw).")
        return
    await _handle_generation(
        message,
        bot,
        generator,
        store,
        manager,
        settings,
        prompt=prompt,
        raw=is_raw,
    )


async def _refresh_markup(
    callback: CallbackQuery,
    snippet: Snippet,
    *,
    typing: bool = False,
) -> None:
    if callback.message is None:
        return
    try:
        await callback.message.edit_reply_markup(
            reply_markup=build_snippet_keyboard(snippet, typing=typing)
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

    if action == "push":
        if not manager.is_online:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
            return
        try:
            units = await _force_clear_and_push(manager, snippet)
            await _refresh_markup(callback, snippet, typing=False)
            await callback.answer(f"🔄 Буфер обновлён: {units} ед.")
        except DeviceOfflineError:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
        except DeviceCommandError as exc:
            await callback.answer(f"⚠️ Ошибка: {exc.error}", show_alert=True)
        except DeviceTimeoutError:
            await callback.answer("⏱ Таймаут ответа от ESP32", show_alert=True)
        return

    if action == "mode":
        snippet.mode = "raw" if snippet.mode == "ide" else "ide"
        snippet.buffer_id = None
        mode_name = "💻 IDE" if snippet.mode == "ide" else "📝 Raw"

        if not manager.is_online:
            await _refresh_markup(callback, snippet, typing=False)
            await callback.answer(f"Режим: {mode_name}")
            return

        try:
            units = await _force_clear_and_push(manager, snippet)
            await _refresh_markup(callback, snippet, typing=False)
            await callback.answer(f"{mode_name} — загружено ({units} ед.)")
        except DeviceOfflineError:
            await _refresh_markup(callback, snippet, typing=False)
            await callback.answer(f"Режим: {mode_name} (ESP32 offline)")
        except DeviceCommandError as exc:
            await _refresh_markup(
                callback,
                snippet,
                typing=(manager.state.device_state == "typing"),
            )
            await callback.answer(f"{mode_name} — ошибка: {exc.error}", show_alert=True)
        except DeviceTimeoutError:
            await _refresh_markup(
                callback,
                snippet,
                typing=(manager.state.device_state == "typing"),
            )
            await callback.answer(f"{mode_name} — таймаут ESP32", show_alert=True)
        return

    if action == "toggle":
        if not manager.is_online:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
            return
        try:
            if manager.state.device_state == "typing":
                await manager.pause()
                await _refresh_markup(callback, snippet, typing=False)
                await callback.answer("⏸ Пауза")
                return
            if (
                not snippet.buffer_id
                or snippet.buffer_id != manager.state.loaded_buffer_id
            ):
                await _force_clear_and_push(manager, snippet)
            await manager.start()
            await _refresh_markup(callback, snippet, typing=True)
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
            await _refresh_markup(callback, snippet, typing=False)
            await callback.answer("🗑 Буфер очищен")
        except DeviceOfflineError:
            await callback.answer("🔴 ESP32 offline", show_alert=True)
        except DeviceCommandError as exc:
            await callback.answer(f"⚠️ Ошибка: {exc.error}", show_alert=True)
        except DeviceTimeoutError:
            await callback.answer("⏱ Таймаут ответа от ESP32", show_alert=True)
        return

    await callback.answer("Неизвестное действие", show_alert=True)
