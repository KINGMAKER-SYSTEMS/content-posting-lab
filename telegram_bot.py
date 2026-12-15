"""Send personalized sound assignments through the main Telegram bot."""

from __future__ import annotations

import logging

from aiogram import Bot

from services.telegram import build_poster_message, set_poster_sounds_topic

logger = logging.getLogger(__name__)
_bot: Bot | None = None


async def start_bot(token: str) -> None:
    """Open a send-only bot session; no updates or scheduled sends are started."""
    global _bot
    # Construction validates the token locally; keep the active session on failure.
    replacement = Bot(token=token)
    try:
        await stop_bot()
    except BaseException:
        await replacement.session.close()
        raise
    _bot = replacement


async def stop_bot() -> None:
    """Close the active bot session."""
    global _bot
    if _bot is not None:
        bot, _bot = _bot, None
        await bot.session.close()


def get_bot() -> Bot | None:
    """Return the active main bot session, if configured."""
    return _bot


async def send_text_to_topic(chat_id: int, topic_id: int | None, text: str) -> int:
    """Send the HTML sound assignment without embedding link previews."""
    bot = get_bot()
    if bot is None:
        raise RuntimeError("Telegram bot is not running")
    message = await bot.send_message(
        chat_id=chat_id,
        message_thread_id=topic_id,
        text=text,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )
    return message.message_id


async def ensure_sounds_topic(poster_id: str, poster: dict) -> int | None:
    """Return the poster's sounds topic, creating and saving it if needed."""
    existing = poster.get("sounds_topic_id")
    if existing:
        return int(existing)
    chat_id = poster.get("chat_id")
    bot = get_bot()
    if not chat_id or bot is None:
        return None
    try:
        topic = await bot.create_forum_topic(chat_id=int(chat_id), name="Campaign Sounds")
        topic_id = topic.message_thread_id
        set_poster_sounds_topic(poster_id, topic_id)
        logger.info("created Campaign Sounds topic_id=%s for %s", topic_id, poster_id)
        return topic_id
    except Exception as exc:
        logger.warning("failed to create Campaign Sounds topic for %s: %s", poster_id, exc)
        return None


async def send_sound_assignments(poster_id: str, poster: dict, page_names: dict[str, str]) -> dict:
    """Send the poster's personalized per-page playlist to their sounds topic."""
    if get_bot() is None:
        return {"sent": False, "reason": "bot_not_running"}
    if not poster.get("chat_id"):
        return {"sent": False, "reason": "missing_chat_id"}

    message = build_poster_message(poster_id, page_names)
    if message["song_count"] == 0:
        return {
            "sent": False,
            "reason": "no_songs",
            "song_count": 0,
            "page_count": 0,
            "skipped_pages": message["skipped_pages"],
            "preview": message,
        }
    topic_id = await ensure_sounds_topic(poster_id, poster)
    if not topic_id:
        return {"sent": False, "reason": "topic_create_failed"}
    await send_text_to_topic(
        chat_id=int(poster["chat_id"]),
        topic_id=int(topic_id),
        text=message["text"],
    )
    return {
        "sent": True,
        "song_count": message["song_count"],
        "page_count": message["page_count"],
        "skipped_pages": message["skipped_pages"],
    }
