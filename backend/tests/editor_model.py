"""Reference IDE editor state machine used for normalizer round-trip tests."""

from __future__ import annotations

from typing import Any, Sequence

from app.protocol import MOD_SHIFT


def _leading_ws(line: str) -> tuple[str, str]:
    idx = 0
    while idx < len(line) and line[idx] in (" ", "\t"):
        idx += 1
    return line[:idx], line[idx:]


def _ws_cols(ws: str, tab_size: int = 4) -> int:
    col = 0
    for ch in ws:
        if ch == " ":
            col += 1
        elif ch == "\t":
            col = ((col // tab_size) + 1) * tab_size
    return col


def canon_cols(text: str, tab_size: int = 4) -> str:
    """Canonicalize leading whitespace of every line into pure spaces by column count."""
    out: list[str] = []
    for line in text.split("\n"):
        ws, rest = _leading_ws(line)
        if not rest:
            out.append("")
        else:
            out.append(" " * _ws_cols(ws, tab_size=tab_size) + rest)
    return "\n".join(out)


class EditorModel:
    """Simulates a code editor with configurable auto-indent and tab behavior."""

    def __init__(
        self,
        *,
        auto_indent: bool = True,
        use_tabs: bool = False,
        tab_size: int = 4,
    ) -> None:
        self.auto_indent = auto_indent
        self.use_tabs = use_tabs
        self.tab_size = tab_size
        self.lines: list[str] = [""]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def apply(self, ops: Sequence[dict[str, Any]]) -> None:
        for op in ops:
            kind = op["c"]
            if kind == "type_text":
                self.lines[-1] += op["v"]
            elif kind == "key_press":
                key = op["k"]
                mods = int(op.get("m", 0))
                count = int(op.get("n", 1))
                for _ in range(count):
                    self._press_key(key, mods)
            elif kind == "delay":
                continue
            else:
                raise ValueError(f"Unsupported op kind: {kind!r}")

    def _press_key(self, key: str, mods: int) -> None:
        if key == "ENTER" and mods == 0:
            cur = self.lines[-1]
            ws, rest = _leading_ws(cur)
            if self.auto_indent:
                if not rest:
                    self.lines[-1] = ""
                self.lines.append(ws)
            else:
                self.lines.append("")
        elif key == "TAB" and mods == MOD_SHIFT:
            cur = self.lines[-1]
            ws, rest = _leading_ws(cur)
            cols = _ws_cols(ws, tab_size=self.tab_size)
            if cols > 0:
                new_cols = ((cols - 1) // self.tab_size) * self.tab_size
                if self.use_tabs:
                    new_ws = "\t" * (new_cols // self.tab_size) + " " * (
                        new_cols % self.tab_size
                    )
                else:
                    new_ws = " " * new_cols
                self.lines[-1] = new_ws + rest
        elif key == "TAB" and mods == 0:
            if self.use_tabs:
                self.lines[-1] += "\t"
            else:
                cur_col = _ws_cols(self.lines[-1], tab_size=self.tab_size)
                # Count printable characters too for accurate column alignment
                col = 0
                for ch in self.lines[-1]:
                    if ch == "\t":
                        col = ((col // self.tab_size) + 1) * self.tab_size
                    else:
                        col += 1
                _ = cur_col
                step = self.tab_size - (col % self.tab_size)
                self.lines[-1] += " " * step
        elif key == "BACKSPACE" and mods == 0:
            if self.lines[-1]:
                self.lines[-1] = self.lines[-1][:-1]
            elif len(self.lines) > 1:
                self.lines.pop()
        elif key == "SPACE" and mods == 0:
            self.lines[-1] += " "
