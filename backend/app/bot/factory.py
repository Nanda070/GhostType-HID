"""Factory constructing configured aiogram Bot and Dispatcher."""

from __future__ import annotations

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app.bot.handlers import router
from app.bot.middleware import AllowedUsersMiddleware
from app.bot.status import StatusTracker
from app.claude_client import SnippetGenerator
from app.config import Settings
from app.snippets import SnippetStore
from app.ws_manager import DeviceManager


def create_bot_and_dispatcher(
    settings: Settings,
    manager: DeviceManager,
    generator: SnippetGenerator,
    store: SnippetStore,
) -> tuple[Bot, Dispatcher]:
    """Wire Bot, Dispatcher, access middleware, handlers, and live /status tracker."""
    bot = Bot(
        token=settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    status_tracker = StatusTracker(bot, manager)
    manager.subscribe(status_tracker.on_event)

    dp = Dispatcher(
        manager=manager,
        generator=generator,
        store=store,
        settings=settings,
        status_tracker=status_tracker,
    )

    access_mw = AllowedUsersMiddleware(settings.allowed_user_ids)
    dp.message.outer_middleware(access_mw)
    dp.callback_query.outer_middleware(access_mw)
    dp.include_router(router)
    return bot, dp
