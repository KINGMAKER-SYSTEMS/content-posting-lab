"""Periodic Campaign Hub and Notion sound-library refresh."""

import asyncio
import logging
import os

logger = logging.getLogger(__name__)
NOTION_SYNC_INTERVAL = int(os.getenv("NOTION_SYNC_INTERVAL", "900"))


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
