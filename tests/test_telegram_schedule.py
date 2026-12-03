"""Legacy schedule changes cannot start or retain scheduled Telegram work."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import telegram_bot
from services import telegram as tg


@pytest.mark.parametrize("change", [
    {"enabled": False},
    {"forward_time": "09:02"},
    {"forward_time": "09:00"},
    {"timezone": "America/New_York"},
    {"last_run": "unrelated"},
    {"forward_time": "not-a-time", "timezone": "Not/A_Zone"},
    {},
])
async def test_legacy_schedule_never_starts_background_work(monkeypatch, tmp_path, change):
    monkeypatch.setattr(tg, "CONFIG_PATH", tmp_path / "telegram_config.json")
    config = tg._empty_config()
    config["schedule"] = {
        "enabled": True, "forward_time": "09:01", "timezone": "UTC",
    }
    tg.save_config(config)
    bots = []

    class Bot:
        def __init__(self, token):
            self.session = SimpleNamespace(close=AsyncMock())
            self.send_message = AsyncMock()
            self.create_forum_topic = AsyncMock()
            bots.append(self)

    def refuse_task(coroutine, *args, **kwargs):
        coroutine.close()
        pytest.fail("Send-only bot must not start a background task")

    monkeypatch.setattr(telegram_bot, "Bot", Bot)
    monkeypatch.setattr(telegram_bot, "_bot", None)
    loop = asyncio.get_running_loop()
    with monkeypatch.context() as lifecycle:
        lifecycle.setattr(loop, "create_task", refuse_task)
        try:
            await telegram_bot.start_bot("main-token")
            await asyncio.sleep(0)
            with tg.mutate_config() as config:
                config["schedule"].update(change)
            before = tg.CONFIG_PATH.read_bytes()
            await asyncio.sleep(0)
            assert telegram_bot.get_bot() is bots[0]

            await telegram_bot.start_bot("replacement-token")
            assert telegram_bot.get_bot() is bots[1]
            await asyncio.sleep(0)
        finally:
            await telegram_bot.stop_bot()

    assert telegram_bot.get_bot() is None
    assert tg.CONFIG_PATH.read_bytes() == before
    for bot in bots:
        bot.session.close.assert_awaited_once()
        bot.send_message.assert_not_awaited()
        bot.create_forum_topic.assert_not_awaited()
