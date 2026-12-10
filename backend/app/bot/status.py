"""Device status formatting and live-updating Telegram /status message tracker."""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest

from app.ws_manager import DeviceManager, DeviceState

logger = logging.getLogger(__name__)


def format_uptime(uptime_ms: int) -> str:
    """Format milliseconds into Russian human-readable uptime, e.g. '1ч 02м 13с'."""
    total_seconds = max(0, int(uptime_ms) // 1000)
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}ч {minutes:02d}м {seconds:02d}с"
    return f"{minutes}м {seconds:02d}с"


def format_progress_bar(percent: int, width: int = 10) -> str:
    """Render a 10-block progress bar using '▓' and '░'."""
    clamped = max(0, min(100, int(percent)))
    filled = round(clamped / 100 * width)
    return f"{'▓' * filled}{'░' * (width - filled)} {clamped}%"


def format_status(state: DeviceState) -> str:
    """Format current ESP32 device state for Telegram HTML message."""
    if not state.online:
        lines = ["🔴 <b>ESP32: Offline</b>"]
        if state.last_seen is not None:
            dt = datetime.fromtimestamp(state.last_seen, tz=timezone.utc)
            lines.append(
                f"Последний сигнал: <code>{dt.strftime('%Y-%m-%d %H:%M:%S UTC')}</code>"
            )
        else:
            lines.append("Устройство ещё не подключалось.")
        return "\n".join(lines)

    tel = state.telemetry
    uptime_str = format_uptime(int(tel.get("uptime_ms", 0)))
    free_psram = int(tel.get("free_psram", 0))
    psram_size = int(tel.get("psram_size", 0))
    free_mb = free_psram / (1024 * 1024)
    total_mb = psram_size / (1024 * 1024)
    rssi = tel.get("rssi", "n/a")
    profile = tel.get("profile", "fast")
    wpm = tel.get("wpm", 80)
    fw = tel.get("fw", "unknown")

    lines = [
        "🟢 <b>ESP32: Online</b>",
        f"Прошивка: <code>{fw}</code> | Аптайм: <code>{uptime_str}</code>",
        f"PSRAM: <code>{free_mb:.2f} / {total_mb:.2f} MB</code> | RSSI: <code>{rssi} dBm</code>",
        f"Состояние: <code>{state.device_state}</code> ({profile}, {wpm} WPM)",
    ]

    if state.progress is not None:
        lines.append(f"Прогресс: <code>{format_progress_bar(state.progress)}</code>")

    return "\n".join(lines)


class StatusTracker:
    """Tracks up to 10 recent /status messages and updates them live on device events."""

    def __init__(
        self,
        bot: Bot,
        manager: DeviceManager,
        *,
        max_messages: int = 10,
        min_interval: float = 1.0,
    ) -> None:
        self._bot = bot
        self._manager = manager
        self._max_messages = max_messages
        self._min_interval = min_interval
        self._messages: OrderedDict[tuple[int, int], float] = OrderedDict()
        self._last_update: float = 0.0

    def register(self, chat_id: int, message_id: int) -> None:
        key = (chat_id, message_id)
        self._messages[key] = time.monotonic()
        self._messages.move_to_end(key)
        while len(self._messages) > self._max_messages:
            self._messages.popitem(last=False)

    async def on_event(self, event_type: str, data: dict[str, Any]) -> None:
        if event_type not in ("progress", "telemetry", "connected", "disconnected"):
            return
        if not self._messages:
            return

        now = time.monotonic()
        immediate = event_type in ("connected", "disconnected") or (
            event_type == "progress" and data.get("percent") in (0, 100)
        )
        if not immediate and (now - self._last_update) < self._min_interval:
            return
        self._last_update = now

        text = format_status(self._manager.state)
        stale: list[tuple[int, int]] = []
        for chat_id, message_id in list(self._messages.keys()):
            try:
                await self._bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=message_id,
                    text=text,
                )
            except TelegramBadRequest as exc:
                msg = str(exc).lower()
                if "message is not modified" in msg:
                    continue
                if "message to edit not found" in msg or "chat not found" in msg:
                    stale.append((chat_id, message_id))
                else:
                    logger.debug("Failed to edit status message: %s", exc)
            except Exception:
                logger.debug("Unexpected error updating /status message", exc_info=True)

        for key in stale:
            self._messages.pop(key, None)
