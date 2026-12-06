"""
Telegram bot configuration data access layer.
Manages the telegram_config.json file that stores bot credentials,
poster assignments, sounds, and page playlists.
"""

import html
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo

import os

from services.json_store import JsonStoreUnavailable, atomic_save, load_mapping, lock_for

BASE_DIR = Path(__file__).parent.parent

# Store config on the persistent volume.
# Railway mounts the volume at RAILWAY_VOLUME_MOUNT_PATH (e.g. /app/projects).
# Locally, falls back to the app directory.
_VOLUME_PATH = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "")
_DATA_DIR = Path(_VOLUME_PATH) if _VOLUME_PATH and Path(_VOLUME_PATH).exists() else BASE_DIR
CONFIG_PATH = _DATA_DIR / "telegram_config.json"

# Default posters — seeded on first boot so they don't need to be recreated
_DEFAULT_POSTERS = {
    "seffra": {"poster_id": "seffra", "name": "Seffra", "chat_id": -1003869464172},
    "gigi": {"poster_id": "gigi", "name": "Gigi", "chat_id": -1003814954137},
    "johnny-balik": {"poster_id": "johnny-balik", "name": "Johnny Balik", "chat_id": -1003754164520},
    "sam-hudgen": {"poster_id": "sam-hudgen", "name": "Sam Hudgen", "chat_id": -1003691005229},
    "jake-balik": {"poster_id": "jake-balik", "name": "Jake Balik", "chat_id": -1003867018292},
    "eric-cromartie": {"poster_id": "eric-cromartie", "name": "Eric Cromartie", "chat_id": -1003796560010},
    "john-smathers": {"poster_id": "john-smathers", "name": "John Smathers", "chat_id": -1003302681249},
}


def _empty_config() -> dict:
    return {
        "version": 1,
        "bot_token": None,
        "bot_username": None,
        "posters": {},
        "sounds": [],
        "page_playlists": {},
    }


def _seed_config() -> dict:
    """Create a fresh config with default posters."""
    config = _empty_config()
    now = _now()
    for pid, pdata in _DEFAULT_POSTERS.items():
        config["posters"][pid] = {
            **pdata,
            "page_ids": [],
            "added_at": now,
            "updated_at": now,
        }
    save_config(config)
    return config


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())


def _gen_id() -> str:
    return uuid.uuid4().hex[:12]


# ---------------------------------------------------------------------------
# Config CRUD
# ---------------------------------------------------------------------------

def load_config() -> dict:
    """Load config from disk. Auto-seeds with defaults on first boot."""
    with lock_for(CONFIG_PATH):
        data = load_mapping(CONFIG_PATH, missing=_seed_config)
    if "version" not in data or any(
        not isinstance(data.get(key), expected)
        for key, expected in (("posters", dict), ("sounds", list))
    ) or any(not isinstance(row, dict) for row in data["posters"].values()):
        raise JsonStoreUnavailable("Telegram configuration has invalid contents")
    return data


def save_config(data: dict) -> None:
    """Atomic write: write to tmp file then rename."""
    atomic_save(CONFIG_PATH, data)


@contextmanager
def mutate_config() -> Iterator[dict]:
    """Load the config, yield it for in-place mutation, then save it — under a lock.

    Closes the load-modify-save (TOCTOU) race: atomic_save only atomizes the
    write, so two concurrent setters that each load → mutate → save could lose
    one set of changes. Holding CONFIG_PATH's reentrant lock across the whole
    transaction serializes them. Reentrant, so a setter that calls another
    setter inside the block won't deadlock.

    Usage:
        with mutate_config() as config:
            config["posters"][pid] = ...
    """
    with lock_for(CONFIG_PATH):
        config = load_config()
        yield config
        save_config(config)


def get_bot_token() -> str | None:
    """Return the bot token. Env var TELEGRAM_BOT_TOKEN takes priority over config file."""
    env_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if env_token:
        return env_token
    token = load_config().get("bot_token")
    return token.strip() if isinstance(token, str) else token


def set_bot_token(token: str) -> None:
    """Store a bot token."""
    with mutate_config() as config:
        config["bot_token"] = token


def clear_bot_token() -> None:
    """Remove the bot token and username."""
    with mutate_config() as config:
        config["bot_token"] = None
        config["bot_username"] = None


# ---------------------------------------------------------------------------
# Posters
# ---------------------------------------------------------------------------

def list_posters() -> list[dict]:
    """Return all posters as a list."""
    config = load_config()
    return list(config.get("posters", {}).values())


def get_poster(poster_id: str) -> dict | None:
    """Get a single poster or None."""
    config = load_config()
    return config.get("posters", {}).get(poster_id)


def set_poster(poster_id: str, data: dict) -> dict:
    """Create or update a poster. Auto-sets added_at/updated_at. Returns saved entry."""
    with mutate_config() as config:
        existing = config.get("posters", {}).get(poster_id, {})
        now = _now()

        entry = {
            "poster_id": poster_id,
            "name": data.get("name", existing.get("name", "")),
            "chat_id": data.get("chat_id", existing.get("chat_id")),
            "page_ids": data.get("page_ids", existing.get("page_ids", [])),
            "sounds_topic_id": data.get("sounds_topic_id", existing.get("sounds_topic_id")),
            # Telegram Mini App identity: which Telegram user(s) act as this poster.
            "telegram_user_ids": data.get(
                "telegram_user_ids", existing.get("telegram_user_ids", [])
            ),
            "telegram_username": data.get(
                "telegram_username", existing.get("telegram_username")
            ),
            "added_at": existing.get("added_at", now),
            "updated_at": now,
        }

        # Keep unrelated legacy poster fields on disk; they no longer drive behavior.
        if "topics" in existing:
            entry["topics"] = existing["topics"]
        config.setdefault("posters", {})[poster_id] = entry
        return entry


def remove_poster(poster_id: str) -> bool:
    """Remove a poster. Returns True if it existed."""
    with mutate_config() as config:
        posters = config.get("posters", {})
        if poster_id not in posters:
            return False
        del posters[poster_id]
        return True


def assign_page_to_poster(poster_id: str, integration_id: str) -> dict:
    """Assign a page exclusively to a poster. Returns updated poster."""
    return assign_pages_to_poster(poster_id, [integration_id])


def assign_pages_to_poster(poster_id: str, integration_ids: list[str]) -> dict:
    """Assign several pages exclusively to one poster in a SINGLE locked transaction.

    The router used to loop ``assign_page_to_poster`` once per page. Each call
    takes and releases the lock independently, so a concurrent op (an unassign,
    another assign batch, a direct poster edit) can interleave between pages —
    and it does one full config write per page. Batching the whole list under one
    ``mutate_config`` hold makes the assignment atomic and writes the file once.
    Remove the pages from every other poster in the same transaction.
    Idempotent: pages already on the target are not added twice.
    Returns the updated poster.
    """
    with mutate_config() as config:
        posters = config.get("posters", {})
        poster = posters.get(poster_id)
        if poster is None:
            raise ValueError(f"Poster {poster_id} not found")
        assigned_ids = set(integration_ids)
        for other_id, other in posters.items():
            if other_id == poster_id:
                continue
            other_page_ids = other.get("page_ids", [])
            remaining = [page_id for page_id in other_page_ids if page_id not in assigned_ids]
            if remaining != other_page_ids:
                other["page_ids"] = remaining
                other["updated_at"] = _now()
        page_ids = poster.setdefault("page_ids", [])
        existing = set(page_ids)
        for integration_id in integration_ids:
            if integration_id not in existing:
                page_ids.append(integration_id)
                existing.add(integration_id)
        poster["updated_at"] = _now()
        return poster


def unassign_page_from_poster(poster_id: str, integration_id: str) -> dict:
    """Remove a page from a poster's page_ids. Returns updated poster."""
    with mutate_config() as config:
        poster = config.get("posters", {}).get(poster_id)
        if poster is None:
            raise ValueError(f"Poster {poster_id} not found")
        page_ids = poster.get("page_ids", [])
        if integration_id in page_ids:
            page_ids.remove(integration_id)
        poster["updated_at"] = _now()
        return poster


def bind_user_to_poster(
    poster_id: str, user_id: int, username: str | None = None
) -> dict:
    """Link a Telegram user id (and optional @username) to a poster.

    Used by the Mini App so an incoming `initData` can be resolved to the
    poster that user acts as. Append-only on user_ids; safe to call repeatedly.
    """
    with mutate_config() as config:
        poster = config.get("posters", {}).get(poster_id)
        if poster is None:
            raise ValueError(f"Poster {poster_id} not found")
        uid = int(user_id)
        ids = poster.setdefault("telegram_user_ids", [])
        if uid not in ids:
            ids.append(uid)
        if username:
            poster["telegram_username"] = username.lstrip("@")
        poster["updated_at"] = _now()
        return poster


def unbind_user_from_poster(poster_id: str, user_id: int) -> dict:
    """Remove a Telegram user id from a poster. Returns the updated poster."""
    with mutate_config() as config:
        poster = config.get("posters", {}).get(poster_id)
        if poster is None:
            raise ValueError(f"Poster {poster_id} not found")
        uid = int(user_id)
        ids = poster.get("telegram_user_ids", [])
        if uid in ids:
            ids.remove(uid)
            # The single legacy username alias is not bound to a particular ID.
            # Retaining it would immediately authenticate the removed user again.
            poster.pop("telegram_username", None)
        poster["updated_at"] = _now()
        return poster


def get_poster_for_user(
    user_id: int | None = None, username: str | None = None
) -> dict | None:
    """Resolve a Telegram user to the poster they act as.

    Matching priority:
      1) explicit telegram_user_ids binding (strongest)
      2) telegram_username match (case-insensitive, @ stripped)
    Returns the poster dict or None.
    """
    config = load_config()
    posters = list(config.get("posters", {}).values())

    if user_id is not None:
        uid = int(user_id)
        for poster in posters:
            if uid in (poster.get("telegram_user_ids") or []):
                return poster

    if username:
        uname = username.lstrip("@").lower()
        for poster in posters:
            stored = (poster.get("telegram_username") or "").lstrip("@").lower()
            if stored and stored == uname:
                return poster

    return None


def get_poster_for_page(integration_id: str) -> dict | None:
    """Reverse lookup: find which poster owns this page. Returns poster or None."""
    config = load_config()
    for poster in config.get("posters", {}).values():
        if integration_id in poster.get("page_ids", []):
            return poster
    return None


def set_poster_sounds_topic(poster_id: str, topic_id: int) -> dict:
    """Set the sounds topic ID for a poster. Returns updated poster."""
    with mutate_config() as config:
        poster = config.get("posters", {}).get(poster_id)
        if poster is None:
            raise ValueError(f"Poster {poster_id} not found")
        poster["sounds_topic_id"] = topic_id
        poster["updated_at"] = _now()
        return poster


# ---------------------------------------------------------------------------
# Sounds
# ---------------------------------------------------------------------------

def clear_all_sounds() -> int:
    """Remove all sounds. Returns count removed."""
    with mutate_config() as config:
        count = len(config.get("sounds", []))
        config["sounds"] = []
        return count


def list_sounds(active_only: bool = True) -> list[dict]:
    """List sounds, optionally filtering to active only."""
    config = load_config()
    sounds = config.get("sounds", [])
    if active_only:
        return [s for s in sounds if s.get("active", True)]
    return sounds


def add_sound(url: str, label: str) -> dict:
    """Add a new sound entry. Returns the created sound."""
    with mutate_config() as config:
        entry = {
            "id": _gen_id(),
            "url": url,
            "label": label,
            "active": True,
            "added_at": _now(),
        }
        config.setdefault("sounds", []).append(entry)
        return entry


def remove_sound(sound_id: str) -> bool:
    """Remove a sound. Returns True if it existed."""
    with mutate_config() as config:
        sounds = config.get("sounds", [])
        for idx, sound in enumerate(sounds):
            if sound.get("id") == sound_id:
                sounds.pop(idx)
                return True
        return False


def toggle_sound(sound_id: str, active: bool) -> dict | None:
    """Set a sound's active flag. Returns updated sound or None if not found."""
    with mutate_config() as config:
        for sound in config.get("sounds", []):
            if sound.get("id") == sound_id:
                sound["active"] = active
                return sound
        return None


def update_sound(sound_id: str, url: str | None = None, label: str | None = None) -> dict | None:
    """Update a sound's url and/or label. Returns updated sound or None if not found."""
    with mutate_config() as config:
        for sound in config.get("sounds", []):
            if sound.get("id") == sound_id:
                if url is not None:
                    sound["url"] = url
                if label is not None:
                    sound["label"] = label
                return sound
        return None


# ---------------------------------------------------------------------------
# Page Playlists
# ---------------------------------------------------------------------------
# Maps a page integration_id to an ordered list of sound IDs (from sounds[]).
# Used by the Sound Assignments feature: each page has a playlist of songs to
# post; posters receive a per-page-grouped daily message containing every song
# assigned to every page they own.
#
# A poster owns a page (1 page → 1 poster). Inactive sounds in a page's
# playlist are kept (so toggling a sound on/off doesn't lose assignments) but
# are skipped by the message builder.

def get_page_playlist(integration_id: str) -> list[str]:
    """Return the ordered list of sound IDs assigned to a page. Empty if unset."""
    config = load_config()
    playlists = config.get("page_playlists", {})
    return list(playlists.get(integration_id, []))


def get_all_page_playlists() -> dict[str, list[str]]:
    """Return the full {integration_id: [sound_id, ...]} map."""
    config = load_config()
    return dict(config.get("page_playlists", {}))


def set_page_playlist(integration_id: str, sound_ids: list[str]) -> list[str]:
    """Replace a page's playlist with the given sound IDs (preserves order, dedups).

    Silently drops sound IDs that don't exist in the sounds[] pool to keep the
    playlist coherent. Returns the saved list.
    """
    with mutate_config() as config:
        valid_ids = {s.get("id") for s in config.get("sounds", []) if s.get("id")}

        seen: set[str] = set()
        cleaned: list[str] = []
        for sid in sound_ids:
            if sid and sid in valid_ids and sid not in seen:
                seen.add(sid)
                cleaned.append(sid)

        config.setdefault("page_playlists", {})[integration_id] = cleaned
        return cleaned


def add_song_to_page(integration_id: str, sound_id: str) -> list[str]:
    """Append a sound to a page's playlist (idempotent). Returns updated list.

    Raises ValueError if sound_id is not in the sounds[] pool.
    """
    with mutate_config() as config:
        valid_ids = {s.get("id") for s in config.get("sounds", []) if s.get("id")}
        if sound_id not in valid_ids:
            raise ValueError(f"Sound {sound_id} not in pool")

        playlists = config.setdefault("page_playlists", {})
        current = list(playlists.get(integration_id, []))
        if sound_id not in current:
            current.append(sound_id)
            playlists[integration_id] = current
        return current


def remove_song_from_page(integration_id: str, sound_id: str) -> list[str]:
    """Remove a sound from a page's playlist. Returns updated list (empty if page absent)."""
    with mutate_config() as config:
        playlists = config.setdefault("page_playlists", {})
        current = list(playlists.get(integration_id, []))
        if sound_id in current:
            current.remove(sound_id)
            playlists[integration_id] = current
        return current


def clear_page_playlist(integration_id: str) -> bool:
    """Remove a page's playlist entry entirely. Returns True if it existed."""
    with mutate_config() as config:
        playlists = config.setdefault("page_playlists", {})
        if integration_id in playlists:
            del playlists[integration_id]
            return True
        return False


def resolve_playlist_sounds(integration_id: str, active_only: bool = True) -> list[dict]:
    """Resolve a page's playlist into full sound dicts in order.

    When active_only=True, inactive sounds are filtered out (used by the
    message builder so deactivated campaigns don't appear in sends).
    When active_only=False, all sounds are returned with their active flag
    intact (used by the UI so users can see and remove inactive entries).
    """
    config = load_config()
    sound_ids = config.get("page_playlists", {}).get(integration_id, [])
    if not sound_ids:
        return []
    by_id = {s.get("id"): s for s in config.get("sounds", []) if s.get("id")}
    out: list[dict] = []
    for sid in sound_ids:
        sound = by_id.get(sid)
        if sound is None:
            continue
        if active_only and not sound.get("active", True):
            continue
        out.append(sound)
    return out


def schedule_now() -> datetime:
    """Return the current time in the legacy schedule timezone.

    Sound-assignment dates use this clock. A missing schedule, or one without
    a timezone, falls back to America/New_York. Other schedule fields do not
    drive sending; fresh configs do not create a schedule.
    """
    schedule = load_config().get("schedule")
    timezone = "America/New_York"
    if isinstance(schedule, dict):
        raw = schedule.get("timezone", timezone)
        if isinstance(raw, str) and raw.strip():
            timezone = raw
    return datetime.now(ZoneInfo(timezone))


def build_poster_message(poster_id: str, page_name_lookup: dict[str, str]) -> dict:
    """Build the personalized daily message for a poster.

    Walks the poster's page_ids[], resolves each page's playlist (active sounds
    only), and formats a message grouped by page name.

    Args:
        poster_id: The poster slug
        page_name_lookup: {integration_id: page_name} from the roster — passed
            in so the service layer doesn't need to import services.roster.

    Returns:
        {
            "poster_id": str,
            "poster_name": str,
            "text": str,                # the actual message text to send
            "page_count": int,          # how many of the poster's pages have songs
            "song_count": int,          # total active songs in the message
            "sections": [               # structured for UI preview rendering
                {
                    "integration_id": str,
                    "page_name": str,
                    "songs": [{"id": str, "label": str, "url": str}, ...],
                },
                ...
            ],
            "skipped_pages": [          # pages owned but with empty/all-inactive playlists
                {"integration_id": str, "page_name": str},
                ...
            ],
        }
    """
    poster = get_poster(poster_id)
    if poster is None:
        raise ValueError(f"Poster {poster_id} not found")

    page_ids: list[str] = list(poster.get("page_ids", []))

    sections: list[dict] = []
    skipped_pages: list[dict] = []
    total_songs = 0

    for page_id in page_ids:
        page_name = page_name_lookup.get(page_id, page_id)
        sounds = resolve_playlist_sounds(page_id, active_only=True)
        if not sounds:
            skipped_pages.append({"integration_id": page_id, "page_name": page_name})
            continue
        sections.append({
            "integration_id": page_id,
            "page_name": page_name,
            "songs": [
                {
                    "id": s.get("id", ""),
                    "label": s.get("label", ""),
                    "url": s.get("url", ""),
                }
                for s in sounds
            ],
        })
        total_songs += len(sounds)

    today = schedule_now().strftime("%B %d, %Y")
    # Message uses Telegram HTML parse_mode so song names are clickable links.
    # Labels are escaped because titles contain &, <, etc.
    lines = [f"\U0001f3b5 <b>Today's Sound Assignments — {today}</b>", ""]
    if not sections:
        lines.append("No active sounds assigned to your pages today.")
    else:
        for section in sections:
            lines.append(f"\U0001f4f1 <b>{html.escape(section['page_name'])}</b>")
            for song in section["songs"]:
                label = html.escape(song["label"])
                url = song["url"]
                if url:
                    lines.append(f"  • <a href=\"{html.escape(url, quote=True)}\">{label}</a>")
                else:
                    lines.append(f"  • {label}")
            lines.append("")

    return {
        "poster_id": poster_id,
        "poster_name": poster.get("name", poster_id),
        "text": "\n".join(lines).rstrip() + "\n",
        "page_count": len(sections),
        "song_count": total_songs,
        "sections": sections,
        "skipped_pages": skipped_pages,
    }
