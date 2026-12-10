"""WebSocket device session manager for ESP32-S3 / simulator."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from app.protocol import (
    PROFILES,
    build_load_buffer_chunks,
    clamp_wpm,
    new_id,
)

logger = logging.getLogger(__name__)


class DeviceOfflineError(RuntimeError):
    """Raised when attempting to send a command while no device is connected."""


class DeviceCommandError(RuntimeError):
    """Raised when the device responds to a command with ack ok=false."""

    def __init__(self, error: str, ack: dict[str, Any]) -> None:
        super().__init__(f"Device rejected command: {error}")
        self.error = error
        self.ack = ack


class DeviceTimeoutError(TimeoutError):
    """Raised when the device does not acknowledge a command within ack_timeout."""


@dataclass
class DeviceState:
    online: bool = False
    connected_at: float | None = None
    last_seen: float | None = None
    telemetry: dict[str, Any] = field(default_factory=dict)
    device_state: str = "offline"
    progress: int | None = None
    progress_buffer_id: str | None = None
    loaded_buffer_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "online": self.online,
            "connected_at": self.connected_at,
            "last_seen": self.last_seen,
            "device_state": self.device_state,
            "progress": self.progress,
            "progress_buffer_id": self.progress_buffer_id,
            "loaded_buffer_id": self.loaded_buffer_id,
            "telemetry": dict(self.telemetry),
        }


Subscriber = Callable[[str, dict[str, Any]], Any]


class DeviceManager:
    """Manages a single connected ESP32-S3 WebSocket session, ACKs, chunking, and heartbeat."""

    def __init__(
        self,
        *,
        ack_timeout: float = 10.0,
        ping_interval: float = 20.0,
        max_chunk_bytes: int = 8192,
    ) -> None:
        self.ack_timeout = ack_timeout
        self.ping_interval = ping_interval
        self.max_chunk_bytes = max_chunk_bytes

        self.state = DeviceState()
        self._ws: Any | None = None
        self._send_lock = asyncio.Lock()
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._subscribers: list[Subscriber] = []
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._heartbeat_task: asyncio.Task[None] | None = None

    @property
    def is_online(self) -> bool:
        return self._ws is not None and self.state.online

    def is_device_online(self) -> bool:
        """Return True when an authenticated ESP32/simulator session is active."""
        return self.is_online

    def subscribe(self, callback: Subscriber) -> None:
        """Register an event subscriber receiving (event_type, data)."""
        self._subscribers.append(callback)

    def _emit(self, event_type: str, data: dict[str, Any]) -> None:
        for cb in list(self._subscribers):
            task = asyncio.create_task(self._invoke_subscriber(cb, event_type, data))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)

    @staticmethod
    async def _invoke_subscriber(
        cb: Subscriber, event_type: str, data: dict[str, Any]
    ) -> None:
        try:
            res = cb(event_type, data)
            if inspect.isawaitable(res):
                await res
        except Exception:
            logger.exception("Error in DeviceManager subscriber for event %s", event_type)

    def _fail_pending(self, exc: Exception) -> None:
        pending = list(self._pending.values())
        self._pending.clear()
        for fut in pending:
            if not fut.done():
                fut.set_exception(exc)

    def _cancel_heartbeat(self) -> None:
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            self._heartbeat_task = None

    async def attach(self, ws: Any) -> None:
        """Attach a newly authenticated device WebSocket, replacing any existing one."""
        old_ws = self._ws
        if old_ws is not None and old_ws is not ws:
            self._cancel_heartbeat()
            self._fail_pending(DeviceOfflineError("Device connection replaced"))
            try:
                await old_ws.close(code=4000, reason="replaced")
            except Exception:
                logger.debug("Ignoring error closing replaced WebSocket", exc_info=True)

        now = time.time()
        self._ws = ws
        self.state.online = True
        self.state.connected_at = now
        self.state.last_seen = now
        self.state.telemetry = {}
        self.state.device_state = "idle"
        self.state.progress = None
        self.state.progress_buffer_id = None
        self.state.loaded_buffer_id = None

        if self.ping_interval > 0:
            self._heartbeat_task = asyncio.create_task(self._heartbeat_loop(ws))

        logger.info("ESP32 device connected")
        self._emit("connected", {"connected_at": now})

    async def detach(self, ws: Any) -> None:
        """Detach a device WebSocket if it is still the active connection."""
        if self._ws is not ws:
            return
        self._ws = None
        self._cancel_heartbeat()
        self.state.online = False
        self.state.device_state = "offline"
        self.state.loaded_buffer_id = None
        self._fail_pending(DeviceOfflineError("Device disconnected"))
        logger.info("ESP32 device disconnected")
        self._emit("disconnected", {"last_seen": self.state.last_seen})

    async def _heartbeat_loop(self, ws: Any) -> None:
        failures = 0
        try:
            while self._ws is ws:
                await asyncio.sleep(self.ping_interval)
                if self._ws is not ws:
                    break
                try:
                    await self.ping(timeout=min(self.ack_timeout, 5.0))
                    failures = 0
                except DeviceTimeoutError:
                    failures += 1
                    logger.warning(
                        "Device ping timeout (%d/3)", failures
                    )
                    if failures >= 3 and self._ws is ws:
                        logger.error("Closing unresponsive device WebSocket")
                        try:
                            await ws.close(code=1001, reason="heartbeat timeout")
                        except Exception:
                            pass
                        break
                except DeviceOfflineError:
                    break
        except asyncio.CancelledError:
            return

    async def send_command(
        self,
        cmd_type: str,
        payload: dict[str, Any] | None = None,
        *,
        wait_ack: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Send a command frame to the connected device and optionally await its ACK."""
        ws = self._ws
        if ws is None or not self.state.online:
            raise DeviceOfflineError("ESP32 device is offline")

        msg: dict[str, Any] = dict(payload or {})
        msg["type"] = cmd_type
        cmd_id = str(msg.get("id") or new_id())
        msg["id"] = cmd_id

        fut: asyncio.Future[dict[str, Any]] | None = None
        if wait_ack:
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            self._pending[cmd_id] = fut

        encoded = json.dumps(msg, separators=(",", ":"), ensure_ascii=True)
        try:
            async with self._send_lock:
                if self._ws is not ws:
                    raise DeviceOfflineError("ESP32 device disconnected during send")
                await ws.send_text(encoded)
        except DeviceOfflineError:
            self._pending.pop(cmd_id, None)
            raise
        except Exception as exc:
            self._pending.pop(cmd_id, None)
            raise DeviceOfflineError(f"Failed to send command: {exc}") from exc

        if not wait_ack or fut is None:
            return {}

        effective_timeout = self.ack_timeout if timeout is None else timeout
        try:
            ack = await asyncio.wait_for(fut, timeout=effective_timeout)
        except asyncio.TimeoutError as exc:
            self._pending.pop(cmd_id, None)
            raise DeviceTimeoutError(
                f"Timed out waiting for ACK to {cmd_type} ({cmd_id})"
            ) from exc

        if not ack.get("ok", False):
            raise DeviceCommandError(str(ack.get("error") or "command_failed"), ack)
        return ack

    async def handle_message(self, raw: str) -> None:
        """Process an incoming JSON text frame from the device."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Ignoring malformed JSON from device: %r", raw[:200])
            return

        if not isinstance(data, dict):
            logger.warning("Ignoring non-object JSON payload from device")
            return

        self.state.last_seen = time.time()
        msg_type = data.get("type")

        if msg_type == "telemetry":
            self.state.telemetry.update(data)
            if isinstance(data.get("state"), str):
                self.state.device_state = data["state"]
            if "buffer_id" in data:
                buf_id = data.get("buffer_id")
                if self.state.device_state == "idle":
                    self.state.loaded_buffer_id = None
                elif isinstance(buf_id, str) and buf_id:
                    self.state.loaded_buffer_id = buf_id
            elif self.state.device_state == "idle":
                self.state.loaded_buffer_id = None
            self._emit("telemetry", data)
        elif msg_type == "progress":
            percent = data.get("percent")
            if isinstance(percent, int):
                self.state.progress = percent
            if isinstance(data.get("buffer_id"), str):
                self.state.progress_buffer_id = data["buffer_id"]
            if isinstance(data.get("state"), str):
                self.state.device_state = data["state"]
            self._emit("progress", data)
        elif msg_type == "ack":
            if isinstance(data.get("state"), str):
                self.state.device_state = data["state"]
            ref = data.get("ref")
            if isinstance(ref, str):
                fut = self._pending.pop(ref, None)
                if fut is not None and not fut.done():
                    fut.set_result(data)
            self._emit("ack", data)
        else:
            logger.debug("Unhandled device message type: %r", msg_type)

    async def load_buffer(
        self,
        ops: Sequence[dict[str, Any]],
        *,
        profile: str = "fast",
        wpm: int = 80,
        fmt: str = "ide",
        buffer_id: str | None = None,
        max_chunk_bytes: int | None = None,
    ) -> dict[str, Any]:
        """Chunk and upload HID operations to the device sequentially, awaiting each ACK."""
        bid = buffer_id or f"buf-{secrets.token_hex(4)}"
        limit = self.max_chunk_bytes if max_chunk_bytes is None else max_chunk_bytes
        frames = build_load_buffer_chunks(
            ops,
            buffer_id=bid,
            profile=profile,
            wpm=wpm,
            fmt=fmt,
            max_bytes=limit,
        )
        last_ack: dict[str, Any] = {}
        for frame in frames:
            payload = {k: v for k, v in frame.items() if k != "type"}
            last_ack = await self.send_command("load_buffer", payload, wait_ack=True)

        self.state.loaded_buffer_id = bid
        self.state.progress = None
        self.state.progress_buffer_id = bid
        return last_ack

    async def start(self) -> dict[str, Any]:
        return await self.send_command("start")

    async def pause(self) -> dict[str, Any]:
        return await self.send_command("pause")

    async def clear(self) -> dict[str, Any]:
        ack = await self.send_command("clear")
        self.state.loaded_buffer_id = None
        self.state.progress = None
        self.state.progress_buffer_id = None
        return ack

    async def set_speed(self, profile: str, wpm: int) -> dict[str, Any]:
        if profile not in PROFILES:
            raise ValueError(f"Unsupported profile: {profile!r}")
        return await self.send_command(
            "set_speed",
            {"profile": profile, "wpm": clamp_wpm(wpm)},
        )

    async def ping(
        self, *, ts: int | None = None, timeout: float | None = None
    ) -> dict[str, Any]:
        timestamp = int(time.time() * 1000) if ts is None else ts
        return await self.send_command("ping", {"ts": timestamp}, timeout=timeout)
