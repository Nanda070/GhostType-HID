"""Unit tests for AllowedUsersMiddleware."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.bot.middleware import AllowedUsersMiddleware


async def test_allowed_user_passes_to_handler():
    mw = AllowedUsersMiddleware([1001, 2002])
    handler = AsyncMock(return_value="ok")
    event = object()
    data = {"event_from_user": SimpleNamespace(id=1001)}

    result = await mw(handler, event, data)
    assert result == "ok"
    handler.assert_awaited_once_with(event, data)


async def test_disallowed_user_blocked():
    mw = AllowedUsersMiddleware([1001])
    handler = AsyncMock(return_value="ok")
    event = object()
    data = {"event_from_user": SimpleNamespace(id=9999)}

    result = await mw(handler, event, data)
    assert result is None
    handler.assert_not_awaited()


async def test_empty_allowlist_blocks_everyone():
    mw = AllowedUsersMiddleware([])
    handler = AsyncMock()
    event = object()
    data = {"event_from_user": SimpleNamespace(id=1001)}

    result = await mw(handler, event, data)
    assert result is None
    handler.assert_not_awaited()
