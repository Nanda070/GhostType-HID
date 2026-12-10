"""Unit tests for protocol builders, validation, WPM clamping, and chunking."""

from __future__ import annotations

import json

import pytest

from app.protocol import (
    MOD_CTRL,
    MOD_SHIFT,
    build_load_buffer_chunks,
    clamp_wpm,
    count_units,
    delay,
    key_press,
    new_id,
    type_text,
)


def test_builders_and_validation():
    assert type_text("hello") == {"c": "type_text", "v": "hello"}
    assert key_press("TAB", MOD_SHIFT, 2) == {"c": "key_press", "k": "TAB", "m": 2, "n": 2}
    assert delay(150) == {"c": "delay", "ms": 150}
    assert len(new_id()) == 12

    with pytest.raises(ValueError):
        type_text("a\nb")
    with pytest.raises(ValueError):
        type_text("x" * 513)
    with pytest.raises(ValueError):
        key_press("INVALID_KEY")
    with pytest.raises(ValueError):
        key_press("ENTER", m=99)
    with pytest.raises(ValueError):
        key_press("ENTER", n=0)
    with pytest.raises(ValueError):
        delay(20000)


def test_clamp_wpm():
    assert clamp_wpm(10) == 40
    assert clamp_wpm(40) == 40
    assert clamp_wpm(84) == 80
    assert clamp_wpm(85) == 90
    assert clamp_wpm(180) == 180
    assert clamp_wpm(250) == 180


def test_count_units():
    ops = [
        type_text("abcde"),
        key_press("ENTER", 0, 2),
        delay(500),
        key_press("TAB", MOD_CTRL, 1),
    ]
    assert count_units(ops) == 8


def test_chunking_respects_max_bytes_and_preserves_ops():
    ops = [type_text(f"line_{i:03d}_payload_content") for i in range(40)]
    max_bytes = 320
    frames = build_load_buffer_chunks(
        ops,
        buffer_id="buf-1234",
        profile="smooth",
        wpm=85,
        fmt="ide",
        max_bytes=max_bytes,
    )
    assert len(frames) > 1
    reconstructed = []
    for idx, frame in enumerate(frames):
        raw = json.dumps(frame, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        assert len(raw) <= max_bytes
        assert frame["chunk_index"] == idx
        assert frame["chunk_count"] == len(frames)
        assert frame["wpm"] == 90
        assert frame["total_units"] == count_units(ops)
        reconstructed.extend(frame["commands"])
    assert reconstructed == ops


def test_chunking_empty_ops_produces_single_frame():
    frames = build_load_buffer_chunks(
        [],
        buffer_id="buf-empty",
        profile="fast",
        wpm=80,
        fmt="raw",
        max_bytes=512,
    )
    assert len(frames) == 1
    assert frames[0]["commands"] == []
    assert frames[0]["chunk_count"] == 1
    assert frames[0]["total_units"] == 0


def test_chunking_raises_on_oversized_single_op():
    ops = [type_text("x" * 300)]
    with pytest.raises(ValueError):
        build_load_buffer_chunks(
            ops,
            buffer_id="buf-big",
            profile="fast",
            wpm=80,
            fmt="ide",
            max_bytes=250,
        )
