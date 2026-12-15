"""The Telegram client is a send-only session with no background worker."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.utils.token import TokenValidationError

import telegram_bot


async def test_start_and_stop_only_manage_the_main_session(monkeypatch):
    class Session:
        closed = False

        async def close(self):
            self.closed = True

    class Bot:
        def __init__(self, token):
            self.token = token
            self.session = Session()

    monkeypatch.setattr(telegram_bot, "Bot", Bot)
    monkeypatch.setattr(telegram_bot, "_bot", None)
    await telegram_bot.start_bot("main-token")
    bot = telegram_bot.get_bot()
    assert bot.token == "main-token"
    await telegram_bot.stop_bot()
    assert bot.session.closed
    assert telegram_bot.get_bot() is None


def test_no_legacy_forwarding_or_polling_primitives():
    for name in ("forward_new_messages", "run_daily_batch", "_run_scheduler",
                 "_build_router", "_poll_task", "_sounds_bot", "get_pyro"):
        assert not hasattr(telegram_bot, name)


async def test_sound_library_sync_has_independent_lifecycle(monkeypatch):
    import asyncio
    from services import sound_sync

    started = asyncio.Event()
    stopped = asyncio.Event()

    async def refresh():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(telegram_bot, "_bot", None)
    monkeypatch.setattr(sound_sync, "_run_sound_sync", refresh)
    task = sound_sync.start_sound_sync()
    await started.wait()
    await sound_sync.stop_sound_sync(task)
    assert stopped.is_set()
    assert telegram_bot.get_bot() is None


async def test_invalid_replacement_keeps_active_session(monkeypatch):
    old_bot = SimpleNamespace(session=SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(telegram_bot, "_bot", old_bot)

    # Use the real aiogram constructor: token validation requires no network.
    with pytest.raises(TokenValidationError):
        await telegram_bot.start_bot("bad")

    assert telegram_bot.get_bot() is old_bot
    old_bot.session.close.assert_not_awaited()


async def test_failed_session_close_disposes_unused_replacement(monkeypatch):
    replacement = SimpleNamespace(session=SimpleNamespace(close=AsyncMock()))
    monkeypatch.setattr(telegram_bot, "Bot", lambda token: replacement)
    old_bot = SimpleNamespace(session=SimpleNamespace(close=AsyncMock(side_effect=RuntimeError)))
    monkeypatch.setattr(telegram_bot, "_bot", old_bot)

    with pytest.raises(RuntimeError):
        await telegram_bot.start_bot("replacement-token")

    replacement.session.close.assert_awaited_once()
    assert telegram_bot.get_bot() is None
