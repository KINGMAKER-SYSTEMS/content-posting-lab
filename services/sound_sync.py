"""Periodic Campaign Hub and Notion sound-library refresh."""

import asyncio
import logging
import os

logger = logging.getLogger(__name__)

_DEFAULT_SYNC_INTERVAL = 900
_MIN_SYNC_INTERVAL = 1


def _sync_interval() -> int:
    """Read NOTION_SYNC_INTERVAL without letting a typo break the import.

    Whole seconds between Campaign Hub and Notion sound-library refreshes. This
    module is imported inside the app lifespan, so one malformed deployment
    value (``15m``, or a stray space where a number should be) must not abort
    startup and restart-loop the whole Lab. Unset is the 900 s default with no
    warning. A blank or unparseable value keeps that default, and a numeric
    value below 1 is clamped up to 1 s so the refresh loop can never spin
    without a pause; each of those logs one warning.
    """
    raw = os.getenv("NOTION_SYNC_INTERVAL")
    if raw is None:
        return _DEFAULT_SYNC_INTERVAL
    text = raw.strip()
    if not text:
        logger.warning("NOTION_SYNC_INTERVAL is blank; using %d s", _DEFAULT_SYNC_INTERVAL)
        return _DEFAULT_SYNC_INTERVAL
    try:
        value = int(text)
    except ValueError:
        logger.warning(
            "NOTION_SYNC_INTERVAL=%r is not a whole number of seconds; using %d s",
            text, _DEFAULT_SYNC_INTERVAL,
        )
        return _DEFAULT_SYNC_INTERVAL
    if value < _MIN_SYNC_INTERVAL:
        logger.warning(
            "NOTION_SYNC_INTERVAL=%r is below the %d s minimum; using %d s",
            text, _MIN_SYNC_INTERVAL, _MIN_SYNC_INTERVAL,
        )
        return _MIN_SYNC_INTERVAL
    return value


NOTION_SYNC_INTERVAL = _sync_interval()


async def _run_sound_sync() -> None:
    from services.campaign_hub import sync_sound_status, is_configured as hub_ok
    from services.notion import fetch_campaigns_with_sounds, is_configured as notion_ok

    await asyncio.sleep(30)
    while True:
        try:
            if hub_ok():
                notion_data = None
                if notion_ok():
                    try:
                        notion_data = await fetch_campaigns_with_sounds()
                    except Exception as exc:
                        logger.warning("notion fetch failed (continuing): %s", exc)
                result = await sync_sound_status(notion_campaigns=notion_data)
                added = result.get("sounds_added", 0)
                deactivated = result.get("sounds_deactivated", 0)
                if added or deactivated:
                    logger.info(
                        "sound sync: +%d added, -%d deactivated, %d unmatched, %d AI-matched",
                        added, deactivated, len(result.get("unmatched", [])),
                        result.get("matched_ai", 0),
                    )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("sound sync error: %s", exc, exc_info=True)
        await asyncio.sleep(NOTION_SYNC_INTERVAL)


def start_sound_sync() -> asyncio.Task:
    """Start the app-owned library refresh, independently of Telegram."""
    return asyncio.create_task(_run_sound_sync())


async def stop_sound_sync(task: asyncio.Task) -> None:
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
