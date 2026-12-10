#!/usr/bin/env python3
"""Standalone ESP32-S3 WebSocket HID bridge simulator for local debugging and E2E tests."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import websockets
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed

MOD_SHIFT = 2
VALID_KEYS = frozenset(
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
VALID_PROFILES = frozenset({"fast", "smooth"})
PSRAM_SIZE = 8 * 1024 * 1024


def load_env(path: Path) -> dict[str, str]:
    """Minimal .env KEY=VALUE parser (stdlib only)."""
    result: dict[str, str] = {}
    if not path.is_file():
        return result
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key:
            result[key] = value
    return result


def clamp_wpm(wpm: int) -> int:
    rounded = ((int(wpm) + 5) // 10) * 10
    return max(40, min(180, rounded))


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


class VirtualEditor:
    """In-memory editor replicating IDE auto-indent behavior for HID verification."""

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

    def reset(
        self,
        *,
        auto_indent: bool | None = None,
        use_tabs: bool | None = None,
        tab_size: int | None = None,
    ) -> None:
        if auto_indent is not None:
            self.auto_indent = auto_indent
        if use_tabs is not None:
            self.use_tabs = use_tabs
        if tab_size is not None:
            self.tab_size = tab_size
        self.lines = [""]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def type_char(self, ch: str) -> None:
        self.lines[-1] += ch

    def press_key(self, key: str, mods: int = 0) -> None:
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
                col = 0
                for ch in self.lines[-1]:
                    if ch == "\t":
                        col = ((col // self.tab_size) + 1) * self.tab_size
                    else:
                        col += 1
                self.lines[-1] += " " * (self.tab_size - (col % self.tab_size))
        elif key == "BACKSPACE" and mods == 0:
            if self.lines[-1]:
                self.lines[-1] = self.lines[-1][:-1]
            elif len(self.lines) > 1:
                self.lines.pop()
        elif key == "SPACE" and mods == 0:
            self.lines[-1] += " "


class SimulatedDevice:
    """Async WebSocket client emulating an ESP32-S3 USB HID keyboard bridge."""

    def __init__(
        self,
        url: str,
        token: str,
        *,
        time_scale: float = 1.0,
        quiet: bool = False,
        tab_size: int = 4,
        auto_start: bool = False,
    ) -> None:
        self.url = url
        self.token = token
        self.time_scale = max(0.0, float(time_scale))
        self.quiet = quiet
        self.tab_size = tab_size
        self.auto_start = auto_start

        self.editor = VirtualEditor(auto_indent=True, use_tabs=False, tab_size=tab_size)
        self.state: str = "idle"
        self.auth_failed: bool = False
        self.replaced: bool = False
        self.connected = asyncio.Event()
        self.progress_log: list[int] = []

        self.buffer_id: str = ""
        self.profile: str = "fast"
        self.wpm: int = 80
        self.fmt: str = "ide"
        self.units_total: int = 0
        self.units_done: int = 0
        self._ops: list[dict[str, Any]] = []
        self._buffer_bytes: int = 0

        self._started_at = time.monotonic()
        self._ws: Any | None = None
        self._send_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._resume_event = asyncio.Event()
        self._resume_event.set()
        self._typing_task: asyncio.Task[None] | None = None

    def _log(self, msg: str) -> None:
        if not self.quiet:
            print(msg, flush=True)

    def _haptic(self, count: int, duration_ms: int) -> None:
        self._log(f"[haptic] {count}x{duration_ms} ms")

    async def _sleep_ms(self, ms: float) -> None:
        if self.time_scale <= 0.0:
            await asyncio.sleep(0)
        else:
            await asyncio.sleep((ms * self.time_scale) / 1000.0)

    async def _send_json(self, payload: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            return
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
        try:
            async with self._send_lock:
                if self._ws is ws:
                    await ws.send(raw)
        except Exception:
            pass

    def _build_telemetry(self) -> dict[str, Any]:
        uptime_ms = int((time.monotonic() - self._started_at) * 1000)
        return {
            "type": "telemetry",
            "fw": "sim-1.0.0",
            "uptime_ms": uptime_ms,
            "free_psram": max(0, PSRAM_SIZE - self._buffer_bytes),
            "psram_size": PSRAM_SIZE,
            "free_heap": 245760,
            "rssi": -50,
            "state": self.state,
            "buffer_id": self.buffer_id,
            "profile": self.profile,
            "wpm": self.wpm,
            "units_total": self.units_total,
            "units_done": self.units_done,
        }

    async def _send_telemetry(self) -> None:
        await self._send_json(self._build_telemetry())

    async def _send_ack(
        self,
        ref: str,
        cmd: str,
        *,
        ok: bool = True,
        error: str | None = None,
        **extra: Any,
    ) -> None:
        msg: dict[str, Any] = {
            "type": "ack",
            "ref": ref,
            "cmd": cmd,
            "ok": ok,
            "error": error,
            "state": self.state,
        }
        msg.update(extra)
        await self._send_json(msg)

    async def _send_progress(self, percent: int) -> None:
        self.progress_log.append(percent)
        await self._send_json(
            {
                "type": "progress",
                "buffer_id": self.buffer_id,
                "percent": percent,
                "state": self.state,
            }
        )

    async def _cancel_typing(self) -> None:
        task = self._typing_task
        self._typing_task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    def _validate_op(self, op: Any) -> bool:
        if not isinstance(op, dict):
            return False
        kind = op.get("c")
        if kind == "type_text":
            val = op.get("v")
            if not isinstance(val, str) or len(val) > 512:
                return False
            return all(0x20 <= ord(ch) <= 0x7E for ch in val)
        if kind == "key_press":
            k = op.get("k")
            m = op.get("m", 0)
            n = op.get("n", 1)
            return (
                k in VALID_KEYS
                and isinstance(m, int)
                and 0 <= m <= 15
                and isinstance(n, int)
                and n >= 1
            )
        if kind == "delay":
            ms = op.get("ms")
            return isinstance(ms, int) and 0 <= ms <= 10000
        return False

    def _start_typing_task(self) -> None:
        use_tabs = (
            True
            if self.fmt == "raw"
            else any(
                op.get("c") == "key_press"
                and op.get("k") == "TAB"
                and int(op.get("m", 0)) == 0
                for op in self._ops
            )
        )
        self.editor.reset(
            auto_indent=(self.fmt == "ide"),
            use_tabs=use_tabs,
            tab_size=self.tab_size,
        )
        self.units_done = 0
        self.progress_log.clear()
        self.state = "typing"
        self._resume_event.set()
        self._typing_task = asyncio.create_task(self._typing_loop())

    def _unit_interval_ms(self, *, key: str | None = None, ch: str | None = None) -> tuple[float, float]:
        if self.profile == "fast":
            return 1.0, 1.0
        base = 60000.0 / (self.wpm * 5.0)
        hold = 4.0
        gap = max(4.0, base - hold)
        if key == "ENTER":
            gap += 180.0
        elif ch in (";", "{", "}"):
            gap += 90.0
        return hold, gap

    async def _typing_loop(self) -> None:
        start_t = time.monotonic()
        last_bucket = 0
        next_at = start_t

        async def pace(ms: float) -> None:
            nonlocal next_at
            if self.time_scale <= 0.0:
                await asyncio.sleep(0)
                return
            next_at += (ms * self.time_scale) / 1000.0
            rem = next_at - time.monotonic()
            if rem > 0.0:
                await asyncio.sleep(rem)
            else:
                await asyncio.sleep(0)

        async def wait_resumed() -> None:
            nonlocal next_at
            if not self._resume_event.is_set():
                await self._resume_event.wait()
                next_at = time.monotonic()

        try:
            await self._send_progress(0)
            await self._send_telemetry()

            if self.units_total == 0:
                self.state = "done"
                await self._send_progress(100)
                await self._send_telemetry()
                self._haptic(2, 100)
                return

            if not self.quiet:
                print("\n--- [HID OUTPUT START] ---", flush=True)

            for op in list(self._ops):
                kind = op["c"]
                if kind == "delay":
                    await wait_resumed()
                    await pace(float(op["ms"]))
                    continue

                if kind == "type_text":
                    for ch in op["v"]:
                        await wait_resumed()
                        hold, gap = self._unit_interval_ms(ch=ch)
                        self.editor.type_char(ch)
                        if not self.quiet:
                            sys.stdout.write(ch)
                            sys.stdout.flush()
                        await pace(hold + gap)
                        self.units_done += 1
                        last_bucket = await self._maybe_emit_progress(last_bucket)
                elif kind == "key_press":
                    key = op["k"]
                    mods = int(op.get("m", 0))
                    count = int(op.get("n", 1))
                    for _ in range(count):
                        await wait_resumed()
                        hold, gap = self._unit_interval_ms(key=key)
                        self.editor.press_key(key, mods)
                        if not self.quiet:
                            if key == "ENTER" and mods == 0:
                                sys.stdout.write("\n")
                            elif key == "TAB" and mods == 0:
                                sys.stdout.write("\t")
                            elif key == "TAB" and mods == MOD_SHIFT:
                                sys.stdout.write("<S-TAB>")
                            elif key == "SPACE" and mods == 0:
                                sys.stdout.write(" ")
                            else:
                                sys.stdout.write(f"<{key}>")
                            sys.stdout.flush()
                        await pace(hold + gap)
                        self.units_done += 1
                        last_bucket = await self._maybe_emit_progress(last_bucket)

            if not self.quiet:
                print("\n--- [HID OUTPUT END] ---", flush=True)

            elapsed = max(0.001, time.monotonic() - start_t)
            eff_wpm = (self.units_done / 5.0) / (elapsed / 60.0)
            self.state = "done"
            await self._send_progress(100)
            await self._send_telemetry()
            self._haptic(2, 100)
            self._log(
                f"[sim] Done: ops={len(self._ops)} units={self.units_done} "
                f"elapsed={elapsed:.2f}s eff_wpm={eff_wpm:.1f}"
            )
        except asyncio.CancelledError:
            raise

    async def _maybe_emit_progress(self, last_bucket: int) -> int:
        if self.units_total <= 0:
            return last_bucket
        percent = (self.units_done * 100) // self.units_total
        bucket = (percent // 10) * 10
        if bucket > last_bucket and bucket < 100:
            await self._send_progress(bucket)
            return bucket
        return last_bucket

    async def _handle_message(self, raw: str) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            self._log(f"[sim] Malformed JSON received: {raw[:120]!r}")
            return

        if not isinstance(msg, dict):
            return

        mtype = msg.get("type")
        cid = str(msg.get("id", ""))

        if mtype == "error":
            code = msg.get("code")
            self._log(f"[sim] Server error ({code}): {msg.get('message')}")
            if code == "unauthorized":
                self.auth_failed = True
                self._haptic(3, 80)
            return

        if mtype == "load_buffer":
            if self.state in ("typing", "paused"):
                await self._send_ack(cid, "load_buffer", ok=False, error="busy")
                return

            chunk_index = int(msg.get("chunk_index", 0))
            chunk_count = int(msg.get("chunk_count", 1))
            commands = msg.get("commands")
            if not isinstance(commands, list):
                await self._send_ack(cid, "load_buffer", ok=False, error="bad_command")
                return

            if chunk_index == 0:
                await self._cancel_typing()
                self._ops = []
                self._buffer_bytes = 0
                self.buffer_id = str(msg.get("buffer_id", ""))
                prof = str(msg.get("profile", "fast"))
                self.profile = prof if prof in VALID_PROFILES else "fast"
                self.wpm = clamp_wpm(int(msg.get("wpm", 80)))
                self.fmt = str(msg.get("format", "ide"))
                self.units_total = int(msg.get("total_units", 0))
                self.units_done = 0
                self.state = "loading"

            for op in commands:
                if not self._validate_op(op):
                    self._ops = []
                    self._buffer_bytes = 0
                    self.state = "idle"
                    await self._send_ack(cid, "load_buffer", ok=False, error="bad_command")
                    return
                self._ops.append(op)
                self._buffer_bytes += len(json.dumps(op))

            if chunk_index >= chunk_count - 1:
                self.state = "loaded"
                self._haptic(1, 120)
                await self._send_ack(
                    cid,
                    "load_buffer",
                    ok=True,
                    ops=len(self._ops),
                    units=self.units_total,
                )
                await self._send_telemetry()
                if self.auto_start:
                    self._haptic(1, 120)
                    self._start_typing_task()
            else:
                await self._send_ack(cid, "load_buffer", ok=True)
            return

        if mtype == "start":
            if self.state in ("loaded", "done"):
                await self._cancel_typing()
                self._haptic(1, 120)
                self._start_typing_task()
                await self._send_ack(cid, "start", ok=True)
                return
            if self.state == "paused":
                self.state = "typing"
                self._resume_event.set()
                self._haptic(1, 120)
                await self._send_ack(cid, "start", ok=True)
                await self._send_telemetry()
                return
            if self.state == "typing":
                await self._send_ack(cid, "start", ok=True)
                return
            await self._send_ack(cid, "start", ok=False, error="empty")
            return

        if mtype == "pause":
            if self.state == "typing":
                self.state = "paused"
                self._resume_event.clear()
                await self._send_ack(cid, "pause", ok=True)
                await self._send_telemetry()
            else:
                await self._send_ack(cid, "pause", ok=True)
            return

        if mtype == "clear":
            self._resume_event.set()
            await self._cancel_typing()
            self._ops = []
            self._buffer_bytes = 0
            self.buffer_id = ""
            self.units_total = 0
            self.units_done = 0
            self.state = "idle"
            self._haptic(2, 100)
            await self._send_ack(cid, "clear", ok=True)
            await self._send_telemetry()
            return

        if mtype == "set_speed":
            prof = str(msg.get("profile", self.profile))
            if prof not in VALID_PROFILES:
                await self._send_ack(cid, "set_speed", ok=False, error="bad_command")
                return
            self.profile = prof
            if "wpm" in msg:
                self.wpm = clamp_wpm(int(msg["wpm"]))
            await self._send_ack(
                cid,
                "set_speed",
                ok=True,
                profile=self.profile,
                wpm=self.wpm,
            )
            await self._send_telemetry()
            return

        if mtype == "ping":
            await self._send_ack(cid, "ping", ok=True, ts=msg.get("ts"))
            return

        await self._send_ack(cid, str(mtype), ok=False, error="bad_command")

    async def _telemetry_loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                await asyncio.sleep(15.0)
                await self._send_telemetry()
        except asyncio.CancelledError:
            return

    async def run_once(self) -> None:
        """Connect once to the backend, handle messages until closed or stopped."""
        headers = {"Authorization": f"Bearer {self.token}"}
        self.connected.clear()
        self._log(f"[sim] Connecting to {self.url} ...")
        try:
            async with ws_connect(self.url, additional_headers=headers) as ws:
                self._ws = ws
                self.connected.set()
                self._log("[sim] Connected.")
                await self._send_telemetry()
                tel_task = asyncio.create_task(self._telemetry_loop())
                try:
                    async for raw in ws:
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", errors="replace")
                        await self._handle_message(raw)
                        if self._stop_event.is_set():
                            break
                except ConnectionClosed as exc:
                    close_code = exc.rcvd.code if exc.rcvd is not None else None
                    close_reason = exc.rcvd.reason if exc.rcvd is not None else ""
                    if close_code == 1008:
                        self.auth_failed = True
                        self._haptic(3, 80)
                    elif close_code == 4000:
                        self.replaced = True
                    self._log(
                        f"[sim] Disconnected (code={close_code}, reason={close_reason!r})"
                    )
                finally:
                    tel_task.cancel()
                    try:
                        await tel_task
                    except asyncio.CancelledError:
                        pass
                    await self._cancel_typing()
                    self._ws = None
                    self.connected.clear()
        except ConnectionClosed as exc:
            close_code = exc.rcvd.code if exc.rcvd is not None else None
            if close_code == 1008:
                self.auth_failed = True
                self._haptic(3, 80)
            self._log(f"[sim] Connection closed during handshake (code={close_code})")
        except OSError as exc:
            self._log(f"[sim] Network error: {exc}")
            self._haptic(3, 80)

    async def run_forever(self) -> None:
        """Maintain connection with exponential backoff (1s -> 30s) until stopped."""
        backoff = 1.0
        while not self._stop_event.is_set():
            was_connected = False
            try:
                await self.run_once()
                was_connected = True
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._log(f"[sim] Unexpected error: {exc}")

            if self._stop_event.is_set():
                break
            if self.auth_failed:
                backoff = 30.0
            elif was_connected:
                backoff = 1.0
            self._log(f"[sim] Reconnecting in {backoff:.1f}s ...")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(30.0, backoff * 2.0)

    async def stop(self) -> None:
        """Gracefully stop simulator tasks and close the WebSocket connection."""
        self._stop_event.set()
        self._resume_event.set()
        await self._cancel_typing()
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass


def build_parser() -> argparse.ArgumentParser:
    default_env = Path(__file__).resolve().parent.parent / "backend" / ".env"
    parser = argparse.ArgumentParser(
        description="ESP32-S3 HID Bridge local WebSocket simulator"
    )
    parser.add_argument("--env", type=Path, default=default_env, help="Path to backend .env")
    parser.add_argument("--host", default="127.0.0.1", help="Backend host")
    parser.add_argument("--port", type=int, default=None, help="Backend port")
    parser.add_argument("--path", default=None, help="WebSocket path (e.g. /ws)")
    parser.add_argument("--token", default=None, help="Device Bearer auth token")
    parser.add_argument(
        "--time-scale",
        type=float,
        default=1.0,
        help="Timing multiplier (0 = instant, 0.2 = 5x faster, 1.0 = realtime)",
    )
    parser.add_argument("--tab-size", type=int, default=4, help="Virtual editor tab width")
    parser.add_argument(
        "--auto-start",
        action="store_true",
        help="Automatically start typing after load_buffer completes",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Connect once and exit when disconnected (exit code 2 on auth failure)",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress console output")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env = load_env(args.env)

    port = args.port if args.port is not None else int(env.get("HTTP_PORT", "8080"))
    ws_path = args.path if args.path is not None else env.get("WS_PATH", "/ws")
    if not ws_path.startswith("/"):
        ws_path = "/" + ws_path
    token = args.token if args.token is not None else env.get("DEVICE_AUTH_TOKEN", "change-me")

    url = f"ws://{args.host}:{port}{ws_path}"
    device = SimulatedDevice(
        url,
        token,
        time_scale=args.time_scale,
        quiet=args.quiet,
        tab_size=args.tab_size,
        auto_start=args.auto_start,
    )

    try:
        if args.once:
            asyncio.run(device.run_once())
            return 2 if device.auth_failed else 0
        asyncio.run(device.run_forever())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
