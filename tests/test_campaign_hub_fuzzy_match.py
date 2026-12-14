"""
Tests for the deterministic stdlib fuzzy fallback in the sound-sync pipeline.

Covers the 5 previously-unmatched campaigns documented in CLAUDE.md (Liam St
John, In Color, Alex Nicol, Gregory Alan Isakov, Matilda Lyn). The failure mode
was: a Hub campaign whose artist/song is spelled slightly differently in Notion
(Nicol/Nichol, Lyn/Lynn, Gregory/Greg) produces zero normalized-key overlap, so
the deterministic pass misses it and it falls through to the costly,
non-deterministic AI matcher (which silently returns {} on any error).

The fuzzy fallback closes near-miss spelling gaps for free, deterministically.
"""

import asyncio

import pytest

import services.campaign_hub as hub
from services import json_store, notion, telegram as tg
from services.campaign_hub import _fuzzy_match_notion


def _notion(artist, song, url):
    return {"id": f"id-{artist}", "artist": artist, "song": song, "url": url}


# --------------------------------------------------------------------------- #
# Unit: _fuzzy_match_notion
# --------------------------------------------------------------------------- #


def test_fuzzy_matches_spelling_variants():
    notion = [
        _notion("Alex Nichol", "Falling", "https://tt/alex"),
        _notion("Matilda Lynn", "Home", "https://tt/matilda"),
        _notion("Greg Alan Isakov", "Big Black Car", "https://tt/greg"),
    ]
    assert _fuzzy_match_notion("Alex Nicol", "Falling", notion)["url"] == "https://tt/alex"
    assert _fuzzy_match_notion("Matilda Lyn", "Home", notion)["url"] == "https://tt/matilda"
    assert (
        _fuzzy_match_notion("Gregory Alan Isakov", "Big Black Car", notion)["url"]
        == "https://tt/greg"
    )


def test_fuzzy_matches_punctuation_variants():
    notion = [_notion("Liam St. John", "Drift", "https://tt/liam")]
    assert _fuzzy_match_notion("Liam St John", "Drift", notion)["url"] == "https://tt/liam"


def test_fuzzy_rejects_same_artist_different_song():
    notion = [_notion("Alex Nichol", "Rising", "https://tt/wrong")]
    # Same artist, genuinely different song — must NOT cross-match.
    assert _fuzzy_match_notion("Alex Nicol", "Falling", notion) is None


def test_fuzzy_rejects_same_artist_similar_song_title():
    notion = [_notion("Artist X", "Song A", "https://tt/wrong")]
    assert _fuzzy_match_notion("Artist X", "Song C", notion) is None


def test_fuzzy_rejects_unrelated_names():
    notion = [_notion("Taylor Swift", "Anti-Hero", "https://tt/ts")]
    assert _fuzzy_match_notion("Alex Nicol", "Falling", notion) is None


def test_fuzzy_skips_entries_without_url():
    notion = [_notion("Alex Nichol", "Falling", "")]
    assert _fuzzy_match_notion("Alex Nicol", "Falling", notion) is None


def test_fuzzy_handles_empty_input():
    assert _fuzzy_match_notion("", "", [_notion("Alex Nichol", "Falling", "u")]) is None


def test_match_keys_prioritize_full_artist_and_song():
    assert hub._match_keys("Lead Artist feat Guest", "Song B") == [
        "lead artist feat guest|song b",
        "leadartistfeatguest|song b",
        "leadartistfeatguest|songb",
        "lead artist|song b",
    ]


def test_ai_song_check_allows_documented_round_two_alias():
    campaign = {"artist": "Artist X", "song": "Song B (R2)"}
    entry = _notion("Artist X", "Song B", "https://tt/b")
    assert not hub._ai_song_conflict(campaign, entry)


# --------------------------------------------------------------------------- #
# Integration: sync_sound_status wires the fuzzy fallback before the AI pass
# --------------------------------------------------------------------------- #


def test_sync_uses_fuzzy_before_ai(monkeypatch):
    """A spelling-variant campaign should match via fuzzy, never reaching the AI."""
    hub_campaigns = [
        {"slug": "alex-nicol-falling", "artist": "Alex Nicol", "song": "Falling",
         "completion_status": "active"},
    ]
    notion_campaigns = [
        {"notion_page_id": "n1", "artist": "Alex Nichol", "song": "Falling",
         "tiktok_url": "https://tt/alex"},
    ]

    added = []

    async def fake_fetch_all():
        return hub_campaigns

    def fake_list_sounds(active_only=False):
        return []

    def fake_add_sound(url, label):
        added.append((url, label))

    ai_called = {"hit": False}

    async def fake_ai(*a, **k):
        ai_called["hit"] = True
        return {}

    monkeypatch.setattr(hub, "fetch_all_campaigns", fake_fetch_all)
    monkeypatch.setattr(hub, "list_sounds", fake_list_sounds)
    monkeypatch.setattr(hub, "add_sound", fake_add_sound)
    monkeypatch.setattr(hub, "_ai_match_campaigns", fake_ai)

    result = asyncio.run(hub.sync_sound_status(notion_campaigns=notion_campaigns))

    assert result["matched_fuzzy"] == 1
    assert result["matched_deterministic"] == 0
    assert result["unmatched"] == []
    assert ai_called["hit"] is False  # fuzzy resolved it; no AI call needed
    assert added == [("https://tt/alex", "Alex Nicol - Falling")]


def test_sync_genuinely_missing_link_stays_unmatched(monkeypatch):
    """If Notion truly has no entry, the campaign stays unmatched (not force-matched)."""
    hub_campaigns = [
        {"slug": "ghost-band-x", "artist": "Ghost Band", "song": "Nowhere",
         "completion_status": "active"},
    ]
    notion_campaigns = [
        {"notion_page_id": "n1", "artist": "Totally Different", "song": "Other",
         "tiktok_url": "https://tt/other"},
    ]

    async def fake_fetch_all():
        return hub_campaigns

    monkeypatch.setattr(hub, "fetch_all_campaigns", fake_fetch_all)
    monkeypatch.setattr(hub, "list_sounds", lambda active_only=False: [])
    monkeypatch.setattr(hub, "add_sound", lambda url, label: None)

    async def fake_ai(*a, **k):
        return {}

    monkeypatch.setattr(hub, "_ai_match_campaigns", fake_ai)

    result = asyncio.run(hub.sync_sound_status(notion_campaigns=notion_campaigns))

    assert result["matched_fuzzy"] == 0
    assert result["unmatched"] == ["Ghost Band - Nowhere"]


@pytest.mark.parametrize("reverse_rows", [False, True])
@pytest.mark.parametrize("ai_guess", [None, "n1"])
def test_sync_keeps_same_artist_songs_separate(monkeypatch, reverse_rows, ai_guess):
    notion_campaigns = [
        {"notion_page_id": "n1", "artist": "Artist X", "song": "Song A",
         "tiktok_url": "https://tt/a"},
        {"notion_page_id": "n2", "artist": "Artist X", "song": "Song B",
         "tiktok_url": "https://tt/b"},
    ]
    if reverse_rows:
        notion_campaigns.reverse()

    async def fake_fetch_all():
        return [
            {"slug": "a", "artist": "Artist X", "song": "Song A",
             "completion_status": "completed"},
            {"slug": "b", "artist": "Artist X", "song": "Song B"},
            {"slug": "c", "artist": "Artist X", "song": "Song C"},
        ]

    async def fake_ai(campaigns, entries):
        assert [c["slug"] for c in campaigns] == ["c"]
        return {"c": ai_guess}

    added = []
    toggled = []
    monkeypatch.setattr(hub, "fetch_all_campaigns", fake_fetch_all)
    monkeypatch.setattr(hub, "list_sounds", lambda active_only=False: [
        {"id": "old", "url": "https://tt/a", "active": True},
    ])
    monkeypatch.setattr(hub, "add_sound", lambda url, label: added.append((url, label)))
    monkeypatch.setattr(hub, "toggle_sound", lambda sound_id, active: toggled.append((sound_id, active)))
    monkeypatch.setattr(hub, "_ai_match_campaigns", fake_ai)

    result = asyncio.run(hub.sync_sound_status(notion_campaigns=notion_campaigns))

    assert added == [("https://tt/b", "Artist X - Song B")]
    assert toggled == [("old", False)]
    assert result["matched_deterministic"] == 1
    assert result["matched_fuzzy"] == result["matched_ai"] == 0
    assert result["unmatched"] == ["Artist X - Song C"]


# --------------------------------------------------------------------------- #
# Integration: reconcile the real, isolated Telegram sound library
# --------------------------------------------------------------------------- #


@pytest.fixture
def sync_library(monkeypatch, tmp_path):
    monkeypatch.setattr(tg, "CONFIG_PATH", tmp_path / "telegram_config.json")
    monkeypatch.setattr(json_store, "_LOCKS", {})

    async def unexpected_ai(*args, **kwargs):
        pytest.fail("Exact campaign fixtures should not need AI matching")

    monkeypatch.setattr(hub, "_ai_match_campaigns", unexpected_ai)

    def run(campaigns):
        # Tuples are (song, URL, completion_status). Stub both external reads,
        # but use the real library reads and writes against the isolated store.
        async def fetch_hub():
            return [
                {"slug": song, "artist": "Artist", "song": song,
                 "completion_status": status}
                for song, url, status in campaigns
            ]

        async def fetch_notion():
            return [
                {"notion_page_id": song, "artist": "Artist", "song": song,
                 "tiktok_url": url}
                for song, url, status in campaigns
            ]

        monkeypatch.setattr(hub, "fetch_all_campaigns", fetch_hub)
        monkeypatch.setattr(notion, "fetch_campaigns_with_sounds", fetch_notion)
        return asyncio.run(hub.sync_sound_status())

    return run


def _assert_library_counts(result, *, added=0, reactivated=0, deactivated=0, errors=None):
    assert {key: result[key] for key in (
        "sounds_added", "sounds_reactivated", "sounds_deactivated", "errors"
    )} == {
        "sounds_added": added,
        "sounds_reactivated": reactivated,
        "sounds_deactivated": deactivated,
        "errors": [] if errors is None else errors,
    }


def test_sync_adds_sound_and_repeat_does_not_duplicate(sync_library):
    campaigns = [("New", "https://tt/new", "active")]
    _assert_library_counts(sync_library(campaigns), added=1)
    sounds = tg.list_sounds(active_only=False)
    assert len(sounds) == 1
    assert sounds[0].items() >= {
        "url": "https://tt/new", "label": "Artist - New", "active": True,
    }.items()

    _assert_library_counts(sync_library(campaigns))
    assert tg.list_sounds(active_only=False) == sounds


@pytest.mark.parametrize("initial_active", [True, False])
@pytest.mark.parametrize("stored_url,matched_url", [
    ("HTTPS://TT/Existing/", "https://tt/existing"),
    ("https://tt/existing", "HTTPS://TT/Existing/"),
])
def test_sync_normalizes_existing_urls_without_readding(
    sync_library, initial_active, stored_url, matched_url
):
    sound = tg.add_sound(stored_url, "Keep original label")
    tg.toggle_sound(sound["id"], initial_active)

    result = sync_library([("Existing", matched_url, "active")])

    _assert_library_counts(result, reactivated=int(not initial_active))
    assert tg.list_sounds(active_only=False) == [sound]


@pytest.mark.parametrize("hub_state", ["empty", "completed", "active"])
def test_sync_deactivates_every_sound_outside_active_set(sync_library, hub_state):
    completed = tg.add_sound("https://tt/finished", "Finished")
    manual = tg.add_sound("https://tt/manual", "Added by hand")
    inactive = tg.add_sound("https://tt/inactive", "Already inactive")
    tg.toggle_sound(inactive["id"], False)
    keeper = tg.add_sound("https://tt/keeper", "Keeper")
    campaigns = {
        "empty": [],
        "completed": [("Finished", "https://tt/finished", "completed")],
        "active": [
            ("Finished", "https://tt/finished", "completed"),
            ("Keeper", "https://tt/keeper", "active"),
            # A completed campaign sharing an active URL must not deactivate it.
            ("Old keeper", "https://tt/keeper", "completed"),
        ],
    }[hub_state]

    result = sync_library(campaigns)

    keep_active = hub_state == "active"
    _assert_library_counts(result, deactivated=2 if keep_active else 3)
    assert result["completed_campaigns"] == sum(
        status == "completed" for _, _, status in campaigns
    )
    assert tg.list_sounds(active_only=False) == [
        dict(completed, active=False),
        dict(manual, active=False),
        dict(inactive, active=False),
        dict(keeper, active=keep_active),
    ]


@pytest.mark.parametrize("failed_operation", ["add", "reactivate", "deactivate"])
def test_sync_records_mutation_errors_and_continues(
    sync_library, monkeypatch, failed_operation
):
    dormant = tg.add_sound("https://tt/dormant", "Dormant")
    tg.toggle_sound(dormant["id"], False)
    revive = tg.add_sound("https://tt/revive", "Revive")
    tg.toggle_sound(revive["id"], False)
    stale = tg.add_sound("https://tt/stale", "Stale")
    manual = tg.add_sound("https://tt/manual", "Manual")

    def add_sound(url, label):
        if failed_operation == "add" and url == "https://tt/new":
            raise RuntimeError("write failed")
        return tg.add_sound(url, label)

    def toggle_sound(sound_id, active):
        if (failed_operation == "reactivate" and sound_id == dormant["id"]
                or failed_operation == "deactivate" and sound_id == stale["id"]):
            raise RuntimeError("write failed")
        return tg.toggle_sound(sound_id, active)

    monkeypatch.setattr(hub, "add_sound", add_sound)
    monkeypatch.setattr(hub, "toggle_sound", toggle_sound)
    result = sync_library([
        ("New", "https://tt/new", "active"),
        ("Later", "https://tt/later", "active"),
        ("Dormant", "https://tt/dormant", "active"),
        ("Revive", "https://tt/revive", "active"),
    ])

    label = {"add": "Artist - New", "reactivate": "Artist - Dormant",
             "deactivate": "Stale"}[failed_operation]
    _assert_library_counts(
        result,
        added=1 if failed_operation == "add" else 2,
        reactivated=1 if failed_operation == "reactivate" else 2,
        deactivated=1 if failed_operation == "deactivate" else 2,
        errors=[f"{failed_operation} {label}: write failed"],
    )
    sounds = tg.list_sounds(active_only=False)
    assert sounds[:4] == [
        dict(dormant, active=failed_operation != "reactivate"),
        dict(revive, active=True),
        dict(stale, active=failed_operation == "deactivate"),
        dict(manual, active=False),
    ]
    assert [(s["url"], s["label"], s["active"]) for s in sounds[4:]] == (
        ([] if failed_operation == "add" else [("https://tt/new", "Artist - New", True)])
        + [("https://tt/later", "Artist - Later", True)]
    )
