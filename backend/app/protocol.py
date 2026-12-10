"""WebSocket protocol constants, command builders, chunking, and event schemas."""

from __future__ import annotations

import json
import secrets
from typing import Any, Sequence

from pydantic import BaseModel, ConfigDict

PROTOCOL_VERSION = 1

KEY_NAMES = frozenset(
    {
        "ENTER",
        "TAB",
        "BACKSPACE",
        "ESC",
        "DELETE",
        "HOME",
        "END",
        "UP",
        "DOWN",
        "LEFT",
        "RIGHT",
        "SPACE",
    }
)

MOD_CTRL = 1
MOD_SHIFT = 2
MOD_ALT = 4
MOD_GUI = 8
MOD_MASK_ALL = MOD_CTRL | MOD_SHIFT | MOD_ALT | MOD_GUI

PROFILES = frozenset({"fast", "smooth"})
FORMATS = frozenset({"ide", "raw"})

WPM_MIN = 40
WPM_MAX = 180
WPM_STEP = 10

MAX_TEXT_LEN = 512
MAX_DELAY_MS = 10000


def new_id() -> str:
    """Generate a 12-hex-character command ID."""
    return secrets.token_hex(6)


def clamp_wpm(wpm: int) -> int:
    """Round WPM to the nearest multiple of WPM_STEP and clamp to [WPM_MIN, WPM_MAX]."""
    rounded = ((int(wpm) + WPM_STEP // 2) // WPM_STEP) * WPM_STEP
    return max(WPM_MIN, min(WPM_MAX, rounded))


def type_text(v: str) -> dict[str, Any]:
    """Build and validate a compact type_text HID operation."""
    if not isinstance(v, str):
        raise ValueError("type_text value must be a string")
    if len(v) > MAX_TEXT_LEN:
        raise ValueError(f"type_text value exceeds {MAX_TEXT_LEN} characters")
    for ch in v:
        code = ord(ch)
        if code < 0x20 or code > 0x7E:
            raise ValueError(f"type_text contains non-printable-ASCII character: {ch!r}")
    return {"c": "type_text", "v": v}


def key_press(k: str, m: int = 0, n: int = 1) -> dict[str, Any]:
    """Build and validate a compact key_press HID operation."""
    if k not in KEY_NAMES:
        raise ValueError(f"Unsupported key name: {k!r}")
    if not isinstance(m, int) or m < 0 or (m & ~MOD_MASK_ALL) != 0:
        raise ValueError(f"Invalid modifier bitmask: {m!r}")
    if not isinstance(n, int) or n < 1:
        raise ValueError(f"key_press repeat count must be >= 1, got {n!r}")
    return {"c": "key_press", "k": k, "m": m, "n": n}


def delay(ms: int) -> dict[str, Any]:
    """Build and validate a compact delay HID operation."""
    if not isinstance(ms, int) or ms < 0 or ms > MAX_DELAY_MS:
        raise ValueError(f"delay must be in 0..{MAX_DELAY_MS}, got {ms!r}")
    return {"c": "delay", "ms": ms}


def count_units(ops: Sequence[dict[str, Any]]) -> int:
    """Calculate total progress units for a sequence of HID operations."""
    total = 0
    for op in ops:
        kind = op.get("c")
        if kind == "type_text":
            total += len(op.get("v", ""))
        elif kind == "key_press":
            total += int(op.get("n", 1))
        elif kind == "delay":
            continue
        else:
            raise ValueError(f"Unknown HID operation type: {kind!r}")
    return total


def _frame_size(msg: dict[str, Any]) -> int:
    return len(json.dumps(msg, separators=(",", ":"), ensure_ascii=True).encode("utf-8"))


def build_load_buffer_chunks(
    ops: Sequence[dict[str, Any]],
    *,
    buffer_id: str,
    profile: str,
    wpm: int,
    fmt: str,
    max_bytes: int = 8192,
) -> list[dict[str, Any]]:
    """Split HID operations into load_buffer frames each <= max_bytes."""
    if profile not in PROFILES:
        raise ValueError(f"Unsupported profile: {profile!r}")
    if fmt not in FORMATS:
        raise ValueError(f"Unsupported format: {fmt!r}")
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")

    clamped_wpm = clamp_wpm(wpm)
    total_units = count_units(ops)

    def make_frame(
        chunk_index: int,
        chunk_count: int,
        commands: list[dict[str, Any]],
        cmd_id: str,
    ) -> dict[str, Any]:
        return {
            "type": "load_buffer",
            "id": cmd_id,
            "buffer_id": buffer_id,
            "chunk_index": chunk_index,
            "chunk_count": chunk_count,
            "profile": profile,
            "wpm": clamped_wpm,
            "format": fmt,
            "total_units": total_units,
            "commands": commands,
        }

    if not ops:
        frame = make_frame(0, 1, [], new_id())
        if _frame_size(frame) > max_bytes:
            raise ValueError("Empty load_buffer frame exceeds max_bytes")
        return [frame]

    # Iteratively pack until the digit length of chunk_count stabilizes.
    placeholder_id = "0" * 12
    estimated_count = 1
    while True:
        chunks: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        for op in ops:
            candidate = current + [op]
            probe_index = len(chunks)
            probe_count = max(estimated_count, probe_index + 1)
            probe = make_frame(probe_index, probe_count, candidate, placeholder_id)
            if _frame_size(probe) <= max_bytes:
                current = candidate
                continue

            if not current:
                raise ValueError(
                    f"Single operation exceeds max_bytes ({max_bytes}): {op!r}"
                )
            chunks.append(current)
            current = [op]
            probe_index = len(chunks)
            probe_count = max(estimated_count, probe_index + 1)
            probe_single = make_frame(probe_index, probe_count, current, placeholder_id)
            if _frame_size(probe_single) > max_bytes:
                raise ValueError(
                    f"Single operation exceeds max_bytes ({max_bytes}): {op!r}"
                )

        if current:
            chunks.append(current)

        actual_count = len(chunks)
        if actual_count <= estimated_count and len(str(actual_count)) == len(
            str(estimated_count)
        ):
            frames = [
                make_frame(idx, actual_count, cmds, new_id())
                for idx, cmds in enumerate(chunks)
            ]
            # Final safety verification
            if all(_frame_size(f) <= max_bytes for f in frames):
                return frames
        estimated_count = actual_count


class TelemetryEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: str = "telemetry"
    fw: str = ""
    uptime_ms: int = 0
    free_psram: int = 0
    psram_size: int = 0
    free_heap: int = 0
    rssi: int = 0
    state: str = "idle"
    buffer_id: str = ""
    profile: str = "fast"
    wpm: int = 80
    units_total: int = 0
    units_done: int = 0


class ProgressEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: str = "progress"
    buffer_id: str = ""
    percent: int = 0
    state: str = "typing"


class AckEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: str = "ack"
    ref: str
    cmd: str = ""
    ok: bool = True
    error: str | None = None
    state: str | None = None
