"""High-level orchestration helpers shared by REST API and Telegram bot."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Any

from app.ide_normalizer import NormalizeResult, normalize
from app.ws_manager import DeviceManager


@dataclass(slots=True)
class PushResult:
    buffer_id: str
    result: NormalizeResult
    ack: dict[str, Any]


async def push_text_to_device(
    manager: DeviceManager,
    text: str,
    *,
    mode: str = "ide",
    profile: str = "fast",
    wpm: int = 80,
) -> PushResult:
    """Normalize snippet text into HID operations and upload them to the device buffer."""
    norm = normalize(text, mode=mode)
    buffer_id = f"buf-{secrets.token_hex(4)}"
    ack = await manager.load_buffer(
        norm.ops,
        profile=profile,
        wpm=wpm,
        fmt=mode,
        buffer_id=buffer_id,
    )
    return PushResult(buffer_id=buffer_id, result=norm, ack=ack)
