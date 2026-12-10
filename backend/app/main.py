"""FastAPI application entrypoint, WebSocket endpoint, REST API, and Telegram bot lifespan."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from app.claude_client import SnippetGenerator
from app.config import Settings, get_settings
from app.services import push_text_to_device
from app.snippets import SnippetStore
from app.ws_manager import (
    DeviceCommandError,
    DeviceManager,
    DeviceOfflineError,
    DeviceTimeoutError,
)

logger = logging.getLogger(__name__)


def check_bearer(auth_header: str | None, expected_token: str) -> bool:
    """Validate an 'Authorization: Bearer <token>' header in constant time."""
    if not expected_token or not auth_header:
        return False
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    return secrets.compare_digest(parts[1].strip(), expected_token)


class SnippetRequest(BaseModel):
    text: str
    mode: str = Field(default="ide")
    profile: str = Field(default="fast")
    wpm: int = Field(default=80)
    autostart: bool = Field(default=False)


def create_app(
    settings: Settings | None = None,
    *,
    enable_bot: bool | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings if settings is not None else get_settings()
    run_bot = bool(cfg.telegram_bot_token) if enable_bot is None else enable_bot

    manager = DeviceManager(
        ack_timeout=cfg.ack_timeout,
        ping_interval=cfg.device_ping_interval,
        max_chunk_bytes=cfg.max_chunk_bytes,
    )
    generator = SnippetGenerator(
        api_key=cfg.anthropic_api_key,
        model=cfg.claude_model,
        max_tokens=cfg.claude_max_tokens,
    )
    store = SnippetStore()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        bot = None
        dp = None
        polling_task: asyncio.Task[Any] | None = None

        if run_bot:
            from app.bot.factory import create_bot_and_dispatcher

            try:
                bot, dp = create_bot_and_dispatcher(cfg, manager, generator, store)
                polling_task = asyncio.create_task(
                    dp.start_polling(bot, handle_signals=False)
                )
                logger.info("Telegram bot polling started")
            except Exception:
                logger.error(
                    "Failed to initialize Telegram bot; continuing without bot",
                    exc_info=True,
                )
                bot = None
                dp = None
                polling_task = None
        try:
            yield
        finally:
            if dp is not None:
                try:
                    await dp.stop_polling()
                except Exception:
                    logger.debug("Ignoring stop_polling error", exc_info=True)
            if polling_task is not None:
                polling_task.cancel()
                try:
                    await polling_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    logger.debug("Polling task ended with error", exc_info=True)
            if bot is not None:
                await bot.session.close()
            await generator.aclose()

    app = FastAPI(title="ESP32-HID-Bridge", version="1.0.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.manager = manager
    app.state.generator = generator
    app.state.store = store

    def _require_auth(authorization: str | None) -> None:
        if not check_bearer(authorization, cfg.device_auth_token):
            raise HTTPException(status_code=401, detail="Unauthorized")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "device_online": manager.is_online}

    @app.websocket(cfg.ws_path)
    async def device_ws(websocket: WebSocket) -> None:
        auth_header = websocket.headers.get("authorization")
        if not check_bearer(auth_header, cfg.device_auth_token):
            await websocket.accept()
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "error",
                        "code": "unauthorized",
                        "message": "Invalid or missing bearer token",
                    },
                    separators=(",", ":"),
                )
            )
            await websocket.close(code=1008, reason="unauthorized")
            return

        await websocket.accept()
        await manager.attach(websocket)
        try:
            while True:
                raw = await websocket.receive_text()
                await manager.handle_message(raw)
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("Unexpected error on device WebSocket")
        finally:
            await manager.detach(websocket)

    @app.get("/api/device")
    async def get_device(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require_auth(authorization)
        return manager.state.to_dict()

    @app.post("/api/snippet")
    async def post_snippet(
        body: SnippetRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_auth(authorization)
        try:
            push = await push_text_to_device(
                manager,
                body.text,
                mode=body.mode,
                profile=body.profile,
                wpm=body.wpm,
            )
            if body.autostart:
                await manager.start()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except DeviceOfflineError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except DeviceCommandError as exc:
            raise HTTPException(status_code=409, detail=exc.error) from exc
        except DeviceTimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc

        return {
            "buffer_id": push.buffer_id,
            "ops": len(push.result.ops),
            "total_units": push.result.total_units,
            "mode": push.result.mode,
            "indent_style": push.result.indent_style,
            "indent_unit": push.result.indent_unit,
            "dropped_chars": push.result.dropped_chars,
            "ack": push.ack,
            "started": body.autostart,
        }

    @app.post("/api/device/{action}")
    async def device_action(
        action: str,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_auth(authorization)
        if action not in ("start", "pause", "clear"):
            raise HTTPException(status_code=404, detail=f"Unknown action: {action}")
        try:
            if action == "start":
                ack = await manager.start()
            elif action == "pause":
                ack = await manager.pause()
            else:
                ack = await manager.clear()
        except DeviceOfflineError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except DeviceCommandError as exc:
            raise HTTPException(status_code=409, detail=exc.error) from exc
        except DeviceTimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        return {"action": action, "ack": ack}

    return app
