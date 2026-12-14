"""
Telegram bot router.
Manages poster groups, the sound library and sound assignments.
"""

import asyncio
import hmac
import logging
import os
import re

from fastapi import APIRouter, HTTPException, Query, Header
from pydantic import BaseModel

from services.telegram import (
    add_song_to_page,
    add_sound,
    assign_pages_to_poster,
    bind_user_to_poster,
    build_poster_message,
    clear_all_sounds,
    clear_bot_token,
    clear_page_playlist,
    get_all_page_playlists,
    get_bot_token,
    get_page_playlist,
    get_poster,
    list_posters,
    list_sounds,
    load_config,
    mutate_config,
    remove_poster,
    remove_song_from_page,
    remove_sound,
    resolve_playlist_sounds,
    set_bot_token,
    set_page_playlist,
    set_poster,
    toggle_sound,
    unassign_page_from_poster,
    unbind_user_from_poster,
    update_sound,
)
from services.roster import list_all_pages
from services.roster_public import public_pages
from services.notion import is_configured as notion_configured
from services.campaign_hub import sync_sound_status as hub_sync_sound_status, is_configured as hub_configured

# Lazy import to avoid circular import at module level.
# telegram_bot imports services.telegram, and this module also imports
# services.telegram — but telegram_bot does NOT import this router,
# so no real cycle exists.  The lazy import just keeps Pyright happy
# when the venv doesn't have aiogram installed.
import telegram_bot as _tg_bot

logger = logging.getLogger(__name__)

router = APIRouter()

# ── Helpers ──────────────────────────────────────────────────────────────

def _page_display_name(page: dict) -> str:
    """Derive a human-readable name from a roster page dict."""
    return page.get("name") or page.get("display_name") or page.get("identifier") or page.get("integration_id", "unknown")


# ── Request Models ────────────────────────────────────────────────────────


class BotTokenRequest(BaseModel):
    token: str


class PosterCreateRequest(BaseModel):
    name: str
    chat_id: int


class PosterUpdateRequest(BaseModel):
    name: str | None = None
    chat_id: int | None = None


class AssignPagesRequest(BaseModel):
    page_ids: list[str]
    page_names: dict[str, str] | None = None  # legacy optional display-name hint


class SoundCreateRequest(BaseModel):
    url: str
    label: str


class SoundUpdateRequest(BaseModel):
    url: str | None = None
    label: str | None = None
    active: bool | None = None


# ── Helpers ───────────────────────────────────────────────────────────────


def _slugify(name: str) -> str:
    """Generate a URL-safe poster ID from a display name."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "poster"


def _require_bot():
    """Raise 503 if the Telegram bot is not running."""
    if _tg_bot.get_bot() is None:
        raise HTTPException(status_code=503, detail="Telegram bot is not running")


# ── Config & Status ───────────────────────────────────────────────────────


@router.get("/status")
async def telegram_status():
    """Return overall Telegram integration status."""
    config = load_config()
    bot = _tg_bot.get_bot()
    return {
        "bot_configured": bool(get_bot_token()),
        "bot_running": bot is not None,
        "bot_username": config.get("bot_username"),
        "poster_count": len(list_posters()),
        "notion_configured": notion_configured(),
        "campaign_hub_configured": hub_configured(),
    }


@router.put("/bot-token")
async def update_bot_token(req: BotTokenRequest):
    """Validate and set the bot token without losing a working session on failure."""
    previous_token = load_config().get("bot_token")
    was_running = _tg_bot.get_bot() is not None

    # start_bot constructs aiogram's Bot before replacing its existing session.
    # Validate first while the old bot and persisted token are untouched.
    try:
        await _tg_bot.start_bot(req.token)
    except Exception as exc:
        if previous_token is None:
            clear_bot_token()
        else:
            set_bot_token(previous_token)
            if was_running and _tg_bot.get_bot() is None:
                try:
                    await _tg_bot.start_bot(previous_token)
                except Exception:
                    logging.exception("Failed to restore previous Telegram bot session")
        raise HTTPException(status_code=400, detail=f"Failed to start bot: {exc}")

    set_bot_token(req.token)
    config = load_config()
    return {"ok": True, "bot_username": config.get("bot_username")}


@router.delete("/bot-token")
async def delete_bot_token():
    """Stop the bot and clear the stored token."""
    if _tg_bot.get_bot() is not None:
        await _tg_bot.stop_bot()

    clear_bot_token()
    return {"ok": True}


# ── Posters ───────────────────────────────────────────────────────────────


@router.get("/posters")
async def get_posters():
    """List all poster groups."""
    return list_posters()


@router.post("/posters")
async def create_poster(req: PosterCreateRequest):
    """Create a poster group for sound assignments."""
    poster_id = _slugify(req.name)

    # Prevent slug collision — append suffix if ID already taken
    if get_poster(poster_id) is not None:
        base = poster_id
        counter = 2
        while get_poster(f"{base}-{counter}") is not None:
            counter += 1
        poster_id = f"{base}-{counter}"

    set_poster(poster_id, {"name": req.name, "chat_id": req.chat_id})

    return {"ok": True, "poster_id": poster_id, "name": req.name, "chat_id": req.chat_id}


@router.put("/posters/{poster_id}")
async def update_poster(poster_id: str, req: PosterUpdateRequest):
    """Update an existing poster group."""
    poster = get_poster(poster_id)
    if not poster:
        raise HTTPException(status_code=404, detail="Poster not found")

    set_poster(poster_id, {
        "name": req.name if req.name is not None else poster.get("name"),
        "chat_id": req.chat_id if req.chat_id is not None else poster.get("chat_id"),
    })

    return {"ok": True, "poster_id": poster_id}


@router.delete("/posters/{poster_id}")
async def delete_poster(poster_id: str):
    """Delete a poster group."""
    if not get_poster(poster_id):
        raise HTTPException(status_code=404, detail="Poster not found")
    remove_poster(poster_id)
    return {"ok": True}


class BindUserRequest(BaseModel):
    user_id: int
    username: str | None = None


def _on_railway() -> bool:
    return bool(os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_SERVICE_ID"))


def _require_admin_key(x_agent_key: str | None) -> None:
    """Gate poster-binding (admin) endpoints behind MINIAPP_AGENT_KEY. Binding a Telegram id to a
    poster grants that user the poster's Mini App content, so it must NOT be public. With the key
    unset, a Railway deployment fails closed (503); local dev stays open. The compare is
    constant-time on UTF-8 bytes."""
    expected = os.getenv("MINIAPP_AGENT_KEY", "").strip()
    if not expected:
        if _on_railway():
            raise HTTPException(status_code=503, detail="agent key not configured")
        return  # local dev: open
    supplied = (x_agent_key or "").strip()
    if not supplied or not hmac.compare_digest(
        supplied.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="invalid or missing agent key")


@router.post("/posters/{poster_id}/users")
async def bind_poster_user(poster_id: str, req: BindUserRequest,
                           x_agent_key: str | None = Header(default=None)):
    """Link a Telegram user id (and optional @username) to a poster.

    Lets the Mini App resolve an incoming `initData` to this poster. The user
    id is the numeric Telegram id (from the WebApp `initDataUnsafe.user.id`).
    Gated by X-Agent-Key (admin op — binding controls who can read a poster's content).
    """
    _require_admin_key(x_agent_key)
    if not get_poster(poster_id):
        raise HTTPException(status_code=404, detail="Poster not found")
    poster = bind_user_to_poster(poster_id, req.user_id, req.username)
    return {
        "ok": True,
        "poster_id": poster_id,
        "telegram_user_ids": poster.get("telegram_user_ids", []),
        "telegram_username": poster.get("telegram_username"),
    }


@router.delete("/posters/{poster_id}/users/{user_id}")
async def unbind_poster_user(poster_id: str, user_id: int,
                             x_agent_key: str | None = Header(default=None)):
    """Unlink a Telegram user id from a poster. Gated by X-Agent-Key (admin op)."""
    _require_admin_key(x_agent_key)
    if not get_poster(poster_id):
        raise HTTPException(status_code=404, detail="Poster not found")
    poster = unbind_user_from_poster(poster_id, user_id)
    return {
        "ok": True,
        "poster_id": poster_id,
        "telegram_user_ids": poster.get("telegram_user_ids", []),
    }


@router.post("/posters/reset-defaults")
async def reset_default_posters():
    """Re-seed the default posters (Seffra, Gigi, etc.) without wiping custom ones."""
    from services.telegram import _DEFAULT_POSTERS, _now
    added = 0
    # Run the whole load-modify-save under the config lock (mutate_config) so a
    # concurrent setter (bot handler thread, another HTTP request) can't
    # interleave between our read and write and clobber a poster. The bare
    # load_config()/save_config() pattern reopened the exact TOCTOU window the
    # service-layer lock exists to close.
    with mutate_config() as config:
        for pid, pdata in _DEFAULT_POSTERS.items():
            if pid not in config.get("posters", {}):
                now = _now()
                config.setdefault("posters", {})[pid] = {
                    **pdata,
                    "page_ids": [],
                    "topics": {},
                    "added_at": now,
                    "updated_at": now,
                }
                added += 1
        total = len(config.get("posters", {}))
    return {"ok": True, "added": added, "total": total}


@router.post("/posters/{poster_id}/pages")
async def assign_pages(poster_id: str, req: AssignPagesRequest):
    """Assign pages to a poster in one locked transaction."""
    if not get_poster(poster_id):
        raise HTTPException(status_code=404, detail="Poster not found")
    assign_pages_to_poster(poster_id, req.page_ids)
    updated_poster = get_poster(poster_id)
    return {
        "ok": True,
        "assigned": len(req.page_ids),
        "poster_page_ids": updated_poster.get("page_ids", []) if updated_poster else [],
    }


@router.delete("/posters/{poster_id}/pages/{integration_id}")
async def unassign_page(poster_id: str, integration_id: str):
    """Remove a page assignment without changing the Telegram group."""
    if not get_poster(poster_id):
        raise HTTPException(status_code=404, detail="Poster not found")
    unassign_page_from_poster(poster_id, integration_id)
    return {"ok": True}


# ── Sounds ────────────────────────────────────────────────────────────────


@router.get("/sounds")
async def get_sounds(active_only: bool = Query(default=True)):
    """List sounds, optionally filtering to active-only."""
    return list_sounds(active_only=active_only)


@router.post("/sounds")
async def create_sound(req: SoundCreateRequest):
    """Add a new sound to the library."""
    return add_sound(url=req.url, label=req.label)


@router.delete("/sounds/all")
async def wipe_all_sounds():
    """Remove ALL sounds from the library. Used to reset before a clean re-sync."""
    count = clear_all_sounds()
    return {"ok": True, "removed": count}


@router.delete("/sounds/{sound_id}")
async def delete_sound(sound_id: str):
    """Remove a sound from the library."""
    if not remove_sound(sound_id):
        raise HTTPException(status_code=404, detail="Sound not found")
    return {"ok": True}


@router.put("/sounds/{sound_id}")
async def update_sound_endpoint(sound_id: str, req: SoundUpdateRequest):
    """Update a sound's active status, url, or label."""
    if req.active is not None:
        if not toggle_sound(sound_id, req.active):
            raise HTTPException(status_code=404, detail="Sound not found")

    updates: dict = {}
    if req.url is not None:
        updates["url"] = req.url
    if req.label is not None:
        updates["label"] = req.label

    if updates:
        if not update_sound(sound_id, **updates):
            raise HTTPException(status_code=404, detail="Sound not found")

    return {"ok": True, "sound_id": sound_id}


@router.post("/sounds/sync-notion")
async def sync_sounds_from_notion_endpoint():
    """Legacy endpoint — redirects to unified sync."""
    return await sync_sounds_unified()


@router.post("/sounds/sync-hub")
async def sync_sounds_from_hub_endpoint():
    """Legacy endpoint — redirects to unified sync."""
    return await sync_sounds_unified()


@router.post("/sounds/sync")
async def sync_sounds_unified():
    """Unified sound sync: Campaign Hub (active campaigns) + Notion (sound links).

    Campaign Hub is source of truth for what's active.
    Notion CRM provides the TikTok Sound Links.
    AI-assisted fuzzy matching bridges naming differences.
    """
    if not hub_configured():
        raise HTTPException(status_code=503, detail="Campaign Hub not configured")

    # Fetch Notion data if available (optional — sync still works without it)
    notion_data = None
    if notion_configured():
        try:
            from services.notion import fetch_campaigns_with_sounds
            notion_data = await fetch_campaigns_with_sounds()
        except Exception as exc:
            logger.warning("Notion fetch failed (continuing with Hub only): %s", exc)

    try:
        result = await hub_sync_sound_status(notion_campaigns=notion_data)
    except Exception as exc:
        logger.error("Sound sync failed: %s", exc)
        raise HTTPException(status_code=502, detail=f"Sound sync failed: {exc}")

    return result


# Data model: each page (integration_id) has an ordered list of sound IDs from
# the existing sounds[] pool. Posters own pages 1:1, so each poster's daily
# message is built by walking their page_ids[] and grouping songs by page.
#
# The send target is the poster's "Campaign Sounds" topic (sounds_topic_id).
# Auto-creates that topic if missing.


class PagePlaylistReplaceRequest(BaseModel):
    sound_ids: list[str]


class PagePlaylistAddRequest(BaseModel):
    sound_id: str


def _page_name_lookup() -> dict[str, str]:
    """Build {integration_id: display_name} map from the roster."""
    return {
        p.get("integration_id", ""): _page_display_name(p)
        for p in list_all_pages()
        if p.get("integration_id")
    }


@router.get("/pages")
async def list_roster_pages():
    """Return the public roster for sound-assignment clients."""
    return {"pages": public_pages(list_all_pages())}


@router.get("/pages/{integration_id}/playlist")
async def get_page_playlist_endpoint(integration_id: str):
    """Return a page's playlist with sound details.

    Includes inactive sounds so the UI can surface them as struck-through.
    """
    sound_ids = get_page_playlist(integration_id)
    sounds_full = resolve_playlist_sounds(integration_id, active_only=False)
    return {
        "integration_id": integration_id,
        "sound_ids": sound_ids,
        "sounds": sounds_full,
    }


@router.put("/pages/{integration_id}/playlist")
async def set_page_playlist_endpoint(integration_id: str, req: PagePlaylistReplaceRequest):
    """Replace a page's playlist wholesale. Order preserved, dedups, drops invalid IDs."""
    saved = set_page_playlist(integration_id, req.sound_ids)
    return {
        "integration_id": integration_id,
        "sound_ids": saved,
        "sounds": resolve_playlist_sounds(integration_id, active_only=False),
    }


@router.post("/pages/{integration_id}/playlist/songs")
async def add_song_endpoint(integration_id: str, req: PagePlaylistAddRequest):
    """Append a sound to a page's playlist (idempotent)."""
    try:
        saved = add_song_to_page(integration_id, req.sound_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "integration_id": integration_id,
        "sound_ids": saved,
        "sounds": resolve_playlist_sounds(integration_id, active_only=False),
    }


@router.delete("/pages/{integration_id}/playlist/songs/{sound_id}")
async def remove_song_endpoint(integration_id: str, sound_id: str):
    """Remove a sound from a page's playlist."""
    saved = remove_song_from_page(integration_id, sound_id)
    return {
        "integration_id": integration_id,
        "sound_ids": saved,
        "sounds": resolve_playlist_sounds(integration_id, active_only=False),
    }


@router.delete("/pages/{integration_id}/playlist")
async def clear_page_playlist_endpoint(integration_id: str):
    """Remove a page's playlist entry entirely."""
    existed = clear_page_playlist(integration_id)
    return {"ok": True, "existed": existed}


@router.get("/playlists")
async def list_all_playlists():
    """Return every page playlist — handy for the UI to load all at once."""
    return get_all_page_playlists()


@router.get("/posters/{poster_id}/preview")
async def preview_poster_send(poster_id: str):
    """Build the personalized message a poster would receive — no send."""
    try:
        return build_poster_message(poster_id, _page_name_lookup())
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/sound-assignments/send/{poster_id}")
async def send_assignments_to_poster(poster_id: str):
    """Send the personalized daily message to a single poster's Sounds topic.

    Uses the main bot. Auto-creates
    the Campaign Sounds topic if missing. Skips entirely if the poster has no
    active songs assigned across any of their pages.
    """
    _require_bot()

    poster = get_poster(poster_id)
    if poster is None:
        raise HTTPException(status_code=404, detail="Poster not found")

    if not poster.get("chat_id"):
        raise HTTPException(status_code=400, detail="Poster has no chat_id")

    try:
        result = await _tg_bot.send_sound_assignments(
            poster_id, poster, _page_name_lookup()
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Send failed: {exc}")

    if not result.get("sent"):
        reason = result.get("reason")
        if reason == "topic_create_failed":
            raise HTTPException(status_code=502, detail="Failed to create Campaign Sounds topic")
        return {"ok": True, "sent": False, "poster_id": poster_id, **result}

    return {
        "ok": True,
        "sent": True,
        "poster_id": poster_id,
        "song_count": result["song_count"],
        "page_count": result["page_count"],
        "skipped_pages": result["skipped_pages"],
    }


@router.post("/sound-assignments/send-all")
async def send_assignments_to_all_posters():
    """Send personalized daily messages to every poster's Sounds topic.

    Sequential with a small delay
    between posters to stay under Telegram rate limits. Auto-creates Campaign
    Sounds topics for posters that don't have one. Skips posters with zero
    active songs across all their pages.
    """
    _require_bot()

    page_names = _page_name_lookup()
    posters = list_posters()

    sent: list[dict] = []
    skipped: list[dict] = []
    errors: list[dict] = []

    for poster in posters:
        poster_id = poster.get("poster_id", "")
        if not poster_id or not poster.get("chat_id"):
            skipped.append({"poster_id": poster_id, "reason": "missing_chat_id"})
            continue

        try:
            result = await _tg_bot.send_sound_assignments(poster_id, poster, page_names)
        except ValueError as exc:
            errors.append({"poster_id": poster_id, "error": str(exc)})
            continue
        except Exception as exc:
            errors.append({"poster_id": poster_id, "error": str(exc)[:200]})
            continue

        if result.get("sent"):
            sent.append({
                "poster_id": poster_id,
                "song_count": result["song_count"],
                "page_count": result["page_count"],
            })
        elif result.get("reason") == "topic_create_failed":
            errors.append({"poster_id": poster_id, "error": "topic_create_failed"})
        else:
            skipped.append({"poster_id": poster_id, "reason": result.get("reason", "skipped")})

        await asyncio.sleep(0.5)

    return {
        "ok": True,
        "sent": sent,
        "skipped": skipped,
        "errors": errors,
        "total_posters": len(posters),
    }
