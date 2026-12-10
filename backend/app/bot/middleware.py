"""Access-control middleware restricting Telegram bot usage to ALLOWED_USER_IDS."""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable, Iterable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

logger = logging.getLogger(__name__)


class AllowedUsersMiddleware(BaseMiddleware):
    """Outer middleware that drops events from users outside ALLOWED_USER_IDS."""

    def __init__(self, allowed_ids: Iterable[int]) -> None:
        super().__init__()
        self._allowed: frozenset[int] = frozenset(int(uid) for uid in allowed_ids)
        if not self._allowed:
            logger.warning(
                "ALLOWED_USER_IDS is empty; all Telegram bot requests will be denied"
            )

    @property
    def allowed_ids(self) -> frozenset[int]:
        return self._allowed

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        user_id = getattr(user, "id", None)
        if user_id is None or user_id not in self._allowed:
            logger.warning("Blocked unauthorized Telegram user: %r", user_id)
            if isinstance(event, CallbackQuery):
                try:
                    await event.answer("⛔ Доступ запрещён", show_alert=True)
                except Exception:
                    pass
            elif isinstance(event, Message):
                try:
                    await event.answer("⛔ Доступ запрещён")
                except Exception:
                    pass
            return None
        return await handler(event, data)
