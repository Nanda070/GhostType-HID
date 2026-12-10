"""IDE auto-indent normalizer converting text snippets into compact HID operations."""

from __future__ import annotations

import math
import textwrap
from dataclasses import dataclass
from typing import Any, Sequence

from app.protocol import MOD_SHIFT, count_units, delay, key_press, type_text

_UNICODE_REPLACEMENTS: dict[str, str] = {
    "\u201c": '"',  # left double quote
    "\u201d": '"',  # right double quote
    "\u2018": "'",  # left single quote
    "\u2019": "'",  # right single quote
    "\u2013": "-",  # en dash
    "\u2014": "-",  # em dash
    "\u2026": "...",  # ellipsis
    "\u00a0": " ",  # NBSP
}


@dataclass(slots=True)
class NormalizeResult:
    ops: list[dict[str, Any]]
    total_units: int
    mode: str
    indent_style: str  # "spaces" | "tabs" | "none"
    indent_unit: int
    normalized_text: str
    dropped_chars: int


def sanitize_ascii(text: str) -> tuple[str, int]:
    """Normalize line endings, map common typographic Unicode to ASCII, drop the rest."""
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    dropped = 0
    for ch in unified:
        if ch in _UNICODE_REPLACEMENTS:
            out.append(_UNICODE_REPLACEMENTS[ch])
        elif ch in ("\n", "\t"):
            out.append(ch)
        elif 0x20 <= ord(ch) <= 0x7E:
            out.append(ch)
        elif ch.isspace():
            # Map other Unicode whitespace (thin space, ideographic space, etc.) to ASCII space.
            out.append(" ")
        else:
            dropped += 1
    return "".join(out), dropped


def _leading_columns(line: str, tab_size: int = 4) -> tuple[int, str]:
    """Return (indent_columns, content_without_leading_whitespace)."""
    col = 0
    idx = 0
    length = len(line)
    while idx < length:
        ch = line[idx]
        if ch == " ":
            col += 1
        elif ch == "\t":
            col = ((col // tab_size) + 1) * tab_size
        else:
            break
        idx += 1
    return col, line[idx:]


def detect_indent(lines: Sequence[str], tab_size: int = 4) -> tuple[str, int]:
    """Detect indentation style ('spaces' | 'tabs' | 'none') and unit size (2 or 4)."""
    tab_lines = 0
    space_lines = 0
    nonzero_cols: list[int] = []

    for line in lines:
        if not line:
            continue
        if line[0] == "\t":
            tab_lines += 1
        elif line[0] == " ":
            space_lines += 1
        cols, content = _leading_columns(line, tab_size=tab_size)
        if content and cols > 0:
            nonzero_cols.append(cols)

    if tab_lines == 0 and space_lines == 0:
        return "none", tab_size

    if tab_lines > space_lines:
        return "tabs", tab_size

    if not nonzero_cols:
        return "none", tab_size

    g = math.gcd(*nonzero_cols)
    if g % 4 == 0:
        unit = 4
    elif g % 2 == 0:
        unit = 2
    else:
        unit = 4
    return "spaces", unit


def _merge_and_split_ops(
    raw_ops: Sequence[dict[str, Any]],
    *,
    max_text_len: int,
) -> list[dict[str, Any]]:
    """Merge adjacent identical key_press or type_text ops, then split long type_text."""
    merged: list[dict[str, Any]] = []
    for op in raw_ops:
        kind = op["c"]
        if kind == "type_text":
            val = op["v"]
            if not val:
                continue
            if merged and merged[-1]["c"] == "type_text":
                merged[-1] = {"c": "type_text", "v": merged[-1]["v"] + val}
            else:
                merged.append({"c": "type_text", "v": val})
        elif kind == "key_press":
            if (
                merged
                and merged[-1]["c"] == "key_press"
                and merged[-1]["k"] == op["k"]
                and merged[-1]["m"] == op["m"]
            ):
                merged[-1] = key_press(
                    op["k"], op["m"], merged[-1]["n"] + op["n"]
                )
            else:
                merged.append(key_press(op["k"], op["m"], op["n"]))
        elif kind == "delay":
            merged.append(delay(op["ms"]))
        else:
            raise ValueError(f"Unknown op kind: {kind!r}")

    final_ops: list[dict[str, Any]] = []
    for op in merged:
        if op["c"] == "type_text":
            text = op["v"]
            for start in range(0, len(text), max_text_len):
                final_ops.append(type_text(text[start : start + max_text_len]))
        else:
            final_ops.append(op)
    return final_ops


def _normalize_raw(
    sanitized: str,
    *,
    max_text_len: int,
    line_delay_ms: int,
    tab_size: int,
    dropped: int,
) -> NormalizeResult:
    raw_ops: list[dict[str, Any]] = []
    buf: list[str] = []

    def flush_buf() -> None:
        if buf:
            raw_ops.append({"c": "type_text", "v": "".join(buf)})
            buf.clear()

    for ch in sanitized:
        if ch == "\n":
            flush_buf()
            raw_ops.append(key_press("ENTER", 0, 1))
            if line_delay_ms > 0:
                raw_ops.append(delay(line_delay_ms))
        elif ch == "\t":
            flush_buf()
            raw_ops.append(key_press("TAB", 0, 1))
        else:
            buf.append(ch)
    flush_buf()

    ops = _merge_and_split_ops(raw_ops, max_text_len=max_text_len)
    return NormalizeResult(
        ops=ops,
        total_units=count_units(ops),
        mode="raw",
        indent_style="none",
        indent_unit=tab_size,
        normalized_text=sanitized,
        dropped_chars=dropped,
    )


def _normalize_ide(
    sanitized: str,
    *,
    max_text_len: int,
    line_delay_ms: int,
    tab_size: int,
    dropped: int,
) -> NormalizeResult:
    # 1. Strip trailing whitespace; whitespace-only lines become empty.
    lines = [line.rstrip(" \t") for line in sanitized.split("\n")]

    # 2. Trim leading and trailing blank lines.
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()

    if not lines:
        return NormalizeResult(
            ops=[],
            total_units=0,
            mode="ide",
            indent_style="none",
            indent_unit=tab_size,
            normalized_text="",
            dropped_chars=dropped,
        )

    # Remove common leading indentation.
    dedented_lines = textwrap.dedent("\n".join(lines)).split("\n")

    # 3. Detect indent style and unit size.
    style, unit = detect_indent(dedented_lines, tab_size=tab_size)

    # 4. Canonicalize leading whitespace per line and build normalized_text.
    parsed_lines: list[tuple[int, str]] = []
    canonical_lines: list[str] = []
    for line in dedented_lines:
        if not line:
            parsed_lines.append((0, ""))
            canonical_lines.append("")
            continue
        cols, content = _leading_columns(line, tab_size=tab_size)
        parsed_lines.append((cols, content))
        if style == "tabs":
            lead = "\t" * (cols // unit) + " " * (cols % unit)
        else:
            lead = " " * cols
        canonical_lines.append(lead + content)

    normalized_text = "\n".join(canonical_lines)

    # 5. Generate HID operations assuming IDE auto-indent preserves previous non-empty indent.
    raw_ops: list[dict[str, Any]] = []
    cursor_indent = 0

    for idx, (target_indent, content) in enumerate(parsed_lines):
        if idx > 0:
            raw_ops.append(key_press("ENTER", 0, 1))
            if line_delay_ms > 0:
                raw_ops.append(delay(line_delay_ms))

        if not content:
            # Blank line: leave cursor_indent unchanged (editor strips whitespace-only line on next ENTER).
            continue

        while cursor_indent > target_indent:
            raw_ops.append(key_press("TAB", MOD_SHIFT, 1))
            cursor_indent = ((cursor_indent - 1) // unit) * unit

        prefix = ""
        if target_indent > cursor_indent:
            if style == "tabs" and cursor_indent % unit == 0:
                tabs_needed = (target_indent // unit) - (cursor_indent // unit)
                spaces_needed = target_indent % unit
                if tabs_needed > 0:
                    raw_ops.append(key_press("TAB", 0, tabs_needed))
                prefix = " " * spaces_needed
            else:
                prefix = " " * (target_indent - cursor_indent)

        text_payload = prefix + content
        if text_payload:
            raw_ops.append({"c": "type_text", "v": text_payload})
        cursor_indent = target_indent

    # 6. Merge adjacent ops and split long type_text chunks.
    ops = _merge_and_split_ops(raw_ops, max_text_len=max_text_len)
    return NormalizeResult(
        ops=ops,
        total_units=count_units(ops),
        mode="ide",
        indent_style=style,
        indent_unit=unit,
        normalized_text=normalized_text,
        dropped_chars=dropped,
    )


def normalize(
    text: str,
    mode: str = "ide",
    *,
    max_text_len: int = 512,
    line_delay_ms: int = 0,
    tab_size: int = 4,
) -> NormalizeResult:
    """Convert raw text or source code into compact HID commands."""
    if mode not in ("ide", "raw"):
        raise ValueError(f"Unsupported normalization mode: {mode!r}")
    if max_text_len < 1 or max_text_len > 512:
        raise ValueError(f"max_text_len must be in 1..512, got {max_text_len}")
    if line_delay_ms < 0:
        raise ValueError(f"line_delay_ms must be >= 0, got {line_delay_ms}")

    sanitized, dropped = sanitize_ascii(text)
    if mode == "raw":
        return _normalize_raw(
            sanitized,
            max_text_len=max_text_len,
            line_delay_ms=line_delay_ms,
            tab_size=tab_size,
            dropped=dropped,
        )
    return _normalize_ide(
        sanitized,
        max_text_len=max_text_len,
        line_delay_ms=line_delay_ms,
        tab_size=tab_size,
        dropped=dropped,
    )
