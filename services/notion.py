"""
Notion CRM integration for campaign sound sync.
Queries the campaigns database for entries with TikTok Sound Links
and syncs them into the Telegram sound library.
"""

import os
from typing import Any

import httpx

from services.notion_pages import _data_source_ids
from services.telegram import add_sound, list_sounds

NOTION_API_KEY = os.getenv("NOTION_API_KEY", "")
NOTION_CAMPAIGNS_DB = os.getenv("NOTION_CAMPAIGNS_DB", "")
NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
# Databases are read through their data sources (see services/notion_pages.py):
# the older version refuses a database with more than one data source.
NOTION_VERSION_DATA_SOURCES = "2025-09-03"
SOUND_LINK_PROPERTY = "TikTok Sound Link"

# Only sync campaigns created on or after this date.
# Older campaigns predate the Campaign Hub and would never get deactivated.
NOTION_SOUND_CUTOFF = os.getenv("NOTION_SOUND_CUTOFF", "2026-03-01")


def _headers(version: str = NOTION_VERSION) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {NOTION_API_KEY}",
        "Notion-Version": version,
        "Content-Type": "application/json",
    }


def _extract_title(prop: dict) -> str:
    """Extract plain text from a Notion title property."""
    title_list = prop.get("title", [])
    return title_list[0].get("plain_text", "") if title_list else ""


def _extract_rich_text(prop: dict) -> str:
    """Extract plain text from a Notion rich_text property."""
    rt_list = prop.get("rich_text", [])
    return rt_list[0].get("plain_text", "") if rt_list else ""


def _extract_url(prop: dict) -> str | None:
    """Extract URL from a Notion url property."""
    return prop.get("url")


def _extract_status(prop: dict) -> str:
    """Extract status name from a Notion status property."""
    status = prop.get("status")
    return status.get("name", "") if isinstance(status, dict) else ""


def _build_sound_label(artist: str, song: str) -> str:
    """Build a human-readable sound label from artist and song name."""
    artist = artist.strip()
    song = song.strip()
    if artist and song:
        return f"{artist} - {song}"
    return artist or song or "Unknown Campaign"


def _parse_campaign(page: dict) -> dict[str, Any] | None:
    """Parse a Notion page into a campaign sound record.

    Returns None if the page has no TikTok Sound Link.
    """
    props = page.get("properties", {})

    tiktok_url = _extract_url(props.get("TikTok Sound Link", {}))
    if not tiktok_url:
        return None

    artist = _extract_title(props.get("Artist Name", {}))
    song = _extract_rich_text(props.get("Song Name", {}))
    insta_url = _extract_url(props.get("Insta Sound Link", {}))
    campaign_stage = _extract_status(props.get("Campaign Stage", {}))
    pipeline_status = _extract_status(props.get("Pipeline Status", {}))

    return {
        "notion_page_id": page.get("id", ""),
        "artist": artist,
        "song": song,
        "label": _build_sound_label(artist, song),
        "tiktok_url": tiktok_url,
        "insta_url": insta_url,
        "campaign_stage": campaign_stage,
        "pipeline_status": pipeline_status,
    }


async def _sound_data_source_ids(client: httpx.AsyncClient) -> list[str]:
    """Data sources of the campaigns database that have the sound link column.

    A source without a `TikTok Sound Link` url property cannot answer the
    filter (Notion returns 400 "Could not find property"), so it is skipped.
    If no source has the column the lookup raises: an empty list would read as
    "no sounds" to the sync.
    """
    headers = _headers(NOTION_VERSION_DATA_SOURCES)
    source_ids = await _data_source_ids(client, NOTION_CAMPAIGNS_DB, headers)
    matching: list[str] = []
    for source_id in source_ids:
        resp = await client.get(
            f"{NOTION_API_BASE}/data_sources/{source_id}", headers=headers
        )
        resp.raise_for_status()
        prop = (resp.json().get("properties") or {}).get(SOUND_LINK_PROPERTY)
        if isinstance(prop, dict) and prop.get("type") == "url":
            matching.append(source_id)
    if not matching:
        raise RuntimeError(
            f"no data source of the campaigns database has a "
            f"'{SOUND_LINK_PROPERTY}' url column"
        )
    return matching


async def fetch_campaigns_with_sounds() -> list[dict[str, Any]]:
    """Query Notion for all campaigns that have a TikTok Sound Link.

    Reads every data source of the campaigns database that has the sound link
    column and paginates through all results. Returns parsed campaign records.
    Any failed read raises; a partial list is never returned.
    """
    if not NOTION_API_KEY or not NOTION_CAMPAIGNS_DB:
        raise RuntimeError(
            "NOTION_API_KEY and NOTION_CAMPAIGNS_DB must be set in environment"
        )

    campaigns: list[dict[str, Any]] = []

    async with httpx.AsyncClient(timeout=30) as client:
        for source_id in await _sound_data_source_ids(client):
            has_more = True
            start_cursor: str | None = None
            while has_more:
                body: dict[str, Any] = {
                    "filter": {
                        "and": [
                            {
                                "property": SOUND_LINK_PROPERTY,
                                "url": {"is_not_empty": True},
                            },
                            {
                                "timestamp": "created_time",
                                "created_time": {"on_or_after": NOTION_SOUND_CUTOFF},
                            },
                        ],
                    },
                    "page_size": 100,
                }
                if start_cursor:
                    body["start_cursor"] = start_cursor

                resp = await client.post(
                    f"{NOTION_API_BASE}/data_sources/{source_id}/query",
                    headers=_headers(NOTION_VERSION_DATA_SOURCES),
                    json=body,
                )
                resp.raise_for_status()
                data = resp.json()

                for page in data.get("results", []):
                    parsed = _parse_campaign(page)
                    if parsed:
                        campaigns.append(parsed)

                has_more = data.get("has_more", False)
                start_cursor = data.get("next_cursor")

    return campaigns


async def sync_sounds_from_notion() -> dict[str, Any]:
    """Sync TikTok sound links from Notion into the Telegram sound library.

    Deduplicates by URL — existing sounds with the same URL are skipped.
    New sounds are added as active.

    Returns {added: int, skipped: int, total_in_notion: int, errors: list[str]}.
    """
    campaigns = await fetch_campaigns_with_sounds()

    # Build set of existing sound URLs for dedup
    existing_sounds = list_sounds(active_only=False)
    existing_urls = {s.get("url", "").rstrip("/").lower() for s in existing_sounds}

    added = 0
    skipped = 0
    errors: list[str] = []

    for campaign in campaigns:
        url = campaign["tiktok_url"].rstrip("/").lower()
        if url in existing_urls:
            skipped += 1
            continue

        try:
            add_sound(url=campaign["tiktok_url"], label=campaign["label"])
            existing_urls.add(url)
            added += 1
        except Exception as exc:
            errors.append(f"{campaign['label']}: {exc}")

    return {
        "added": added,
        "skipped": skipped,
        "total_in_notion": len(campaigns),
        "errors": errors,
    }


def is_configured() -> bool:
    """Check if Notion integration is configured."""
    return bool(NOTION_API_KEY) and bool(NOTION_CAMPAIGNS_DB)
