"""API tests for routers/roster.py — the previously untested dedup / sync surface.

Covers the four state-mutating / state-polling endpoints that have no other
coverage and that silently corrupt the posting schedule if they break:

  * GET  /api/roster/duplicates      -> find_duplicates  (collision detection)
  * POST /api/roster/dedup           -> dedup_roster     (data mutation + merge)
  * GET  /api/roster/sync-notion/status -> notion_sync_status (config polling)
  * POST /api/roster/sync-notion     -> sync_from_notion  (bulk import / gating)

All persistent state (page_roster.json, telegram_config.json) is redirected to a
throwaway tmp dir so the real Railway-volume files are never touched. Notion is
never hit — sync_into_roster is stubbed.
"""

import pytest

import project_manager
import services.roster as roster
import services.telegram as tg
from services import json_store
from routers import roster as roster_router


DEDUP_TOKEN = "cp-test-token-not-a-secret"
DEDUP_HEADERS = {"Authorization": f"Bearer {DEDUP_TOKEN}"}


@pytest.fixture(autouse=True)
def isolate_service_files(monkeypatch, tmp_path):
    """Point the roster + telegram data files at a fresh tmp dir, fresh locks."""
    monkeypatch.setattr(roster, "ROSTER_PATH", tmp_path / "page_roster.json")
    monkeypatch.setattr(tg, "CONFIG_PATH", tmp_path / "telegram_config.json")
    monkeypatch.setattr(project_manager, "PROJECTS_DIR", tmp_path / "projects")
    monkeypatch.setattr(json_store, "_LOCKS", {})
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", DEDUP_TOKEN)
    yield


def _add_page(ig_id, name, **extra):
    roster.set_page(ig_id, {"name": name, "provider": "tiktok", **extra})


# ── _normalize_name (the heart of collision detection) ──────────────────────


def test_normalize_name_strips_emoji_case_and_whitespace():
    n = roster_router._normalize_name
    assert n("My Page 🎵") == n("my   page")
    assert n("  Foo  Bar ") == "foo bar"
    assert n("🔥Hot🔥") == "hot"


# ── find_duplicates ─────────────────────────────────────────────────────────


def test_find_duplicates_none_when_unique(sync_client):
    _add_page("a", "Alpha")
    _add_page("b", "Beta")
    r = sync_client.get("/api/roster/duplicates")
    assert r.status_code == 200
    body = r.json()
    assert body["total_pages"] == 2
    assert body["duplicate_names"] == 0
    assert body["duplicates"] == []


def test_find_duplicates_detects_emoji_and_case_collisions(sync_client):
    _add_page("id1", "Cool Page", project="proj1")
    _add_page("id2", "cool page 🎶")  # same normalized name
    _add_page("id3", "Unique")

    r = sync_client.get("/api/roster/duplicates")
    assert r.status_code == 200
    body = r.json()
    assert body["duplicate_names"] == 1
    dupe = body["duplicates"][0]
    assert dupe["name"] == "cool page"
    assert dupe["count"] == 2
    ids = {e["integration_id"] for e in dupe["entries"]}
    assert ids == {"id1", "id2"}
    # project flag surfaced per-entry
    by_id = {e["integration_id"]: e for e in dupe["entries"]}
    assert by_id["id1"]["has_project"] is True
    assert by_id["id2"]["has_project"] is False


def test_find_duplicates_ignores_legacy_telegram_state(sync_client):
    _add_page("keep", "Dup")
    _add_page("drop", "dup")
    cfg = tg.load_config()
    cfg["inventory"] = {"keep": [{"forwarded": True}]}
    cfg["staging_group"] = {"topics": {"keep": {"topic_id": 42}}}
    tg.save_config(cfg)
    before = tg.CONFIG_PATH.read_bytes()

    response = sync_client.get("/api/roster/duplicates")
    entries = response.json()["duplicates"][0]["entries"]
    assert all("inventory_total" not in entry and "topic_id" not in entry for entry in entries)
    assert tg.CONFIG_PATH.read_bytes() == before


# ── dedup_roster ────────────────────────────────────────────────────────────


def test_dedup_prefers_project_and_leaves_legacy_telegram_data(sync_client):
    _add_page("plain", "Page")
    _add_page("project", "page", project="p")
    cfg = tg.load_config()
    cfg["inventory"] = {"plain": [{"forwarded": False}]}
    tg.save_config(cfg)
    before = tg.CONFIG_PATH.read_bytes()

    response = sync_client.post("/api/roster/dedup", headers=DEDUP_HEADERS)
    assert response.status_code == 200
    assert response.json()["removed"] == 1
    assert {page["integration_id"] for page in roster.list_all_pages()} == {"project"}
    assert tg.CONFIG_PATH.read_bytes() == before


def test_dedup_noop_when_no_duplicates(sync_client):
    _add_page("a", "Alpha")
    _add_page("b", "Beta")
    r = sync_client.post("/api/roster/dedup", headers=DEDUP_HEADERS)
    body = r.json()
    assert body["removed"] == 0
    assert body["remaining"] == 2


def test_dedup_writes_roster_once_under_lock_and_survives_concurrent_writers(
    sync_client, monkeypatch
):
    """The dedup decision + removals happen inside one mutate_roster() lock.

    Regression guard for the PR #682 follow-up (#741): /dedup used to read the
    roster with load_roster() outside any lock and delete losers one by one via
    remove_page(), so a concurrent set_page between the read and the deletes was
    silently lost, and every removal rewrote the file interleaved with other
    writers. The endpoint must take the whole store transaction and issue a
    single save; a page another writer adds mid-flight must survive dedup.
    """
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    _add_page("plain", "Page")
    _add_page("project", "page", project="p")

    calls = {"saves": 0}
    real_save = roster.save_roster

    def counting_save(data):
        calls["saves"] += 1
        return real_save(data)

    monkeypatch.setattr(roster, "save_roster", counting_save)

    added = Event()

    def concurrent_writer():
        # Runs while dedup holds the ROSTER_PATH lock; mutate_roster's
        # reentrant lock serializes this set_page behind the whole dedup.
        added.set()
        roster.set_page("late", {"name": "arrived during dedup"})

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(concurrent_writer)
        assert added.wait(timeout=5), "writer thread never started"
        response = sync_client.post("/api/roster/dedup", headers=DEDUP_HEADERS)
        fut.result(timeout=5)

    assert response.status_code == 200
    assert response.json()["removed"] == 1
    # The whole dedup is one transaction: at most one roster save for the
    # dedup itself plus at most one from the concurrent writer's set_page --
    # never one save per removed row.
    assert 1 <= calls["saves"] <= 2, (
        "dedup must not save the roster once per removal"
    )
    # The page the concurrent writer added while dedup ran is not lost.
    survivor = roster.get_page("late")
    assert survivor is not None and survivor["name"] == "arrived during dedup"
    assert {p["integration_id"] for p in roster.list_all_pages()} == {
        "project",
        "late",
    }


# ── notion_sync_status ──────────────────────────────────────────────────────


def test_sync_status_reflects_is_configured(sync_client, monkeypatch):
    import services.notion_pages as np

    monkeypatch.setattr(np, "is_configured", lambda: True)
    assert sync_client.get("/api/roster/sync-notion/status").json() == {
        "configured": True
    }

    monkeypatch.setattr(np, "is_configured", lambda: False)
    assert sync_client.get("/api/roster/sync-notion/status").json() == {
        "configured": False
    }


# ── sync_from_notion ────────────────────────────────────────────────────────


def test_sync_from_notion_503_when_unconfigured(sync_client, monkeypatch):
    import services.notion_pages as np

    monkeypatch.setattr(np, "is_configured", lambda: False)
    r = sync_client.post("/api/roster/sync-notion")
    assert r.status_code == 503
    assert "Notion not configured" in r.json()["detail"]


def test_sync_from_notion_passes_through_result(sync_client, monkeypatch):
    import services.notion_pages as np

    async def fake_sync():
        return {"added": 3, "updated": 1, "total_in_notion": 4, "pages": []}

    monkeypatch.setattr(np, "is_configured", lambda: True)
    monkeypatch.setattr(np, "sync_into_roster", fake_sync)

    r = sync_client.post("/api/roster/sync-notion")
    assert r.status_code == 200
    assert r.json()["added"] == 3
    assert r.json()["updated"] == 1


def test_sync_from_notion_wraps_errors_as_500(sync_client, monkeypatch):
    import services.notion_pages as np

    async def boom():
        raise RuntimeError("kaboom")

    monkeypatch.setattr(np, "is_configured", lambda: True)
    monkeypatch.setattr(np, "sync_into_roster", boom)

    r = sync_client.post("/api/roster/sync-notion")
    assert r.status_code == 500
    assert "kaboom" in r.json()["detail"]


# ── service-boundary separation (regression for stale-boundary ticket) ───────


def test_roster_sync_uses_page_roster_service_not_sounds(sync_client, monkeypatch):
    """The roster /sync-notion endpoint must hit notion_pages.sync_into_roster
    (page roster), and must NOT touch services.notion.sync_sounds_from_notion
    (the Telegram sound-library sync). The two share a confusingly similar name;
    this pins them to distinct service boundaries.
    """
    import services.notion_pages as np
    import services.notion as notion_sounds

    called = {"roster": False}

    async def fake_roster_sync():
        called["roster"] = True
        return {"added": 1, "updated": 0, "total_in_notion": 1, "pages": []}

    async def sounds_must_not_run():  # pragma: no cover - asserts it isn't called
        raise AssertionError(
            "roster sync wrongly invoked the sounds sync service boundary"
        )

    monkeypatch.setattr(np, "is_configured", lambda: True)
    monkeypatch.setattr(np, "sync_into_roster", fake_roster_sync)
    monkeypatch.setattr(notion_sounds, "sync_sounds_from_notion", sounds_must_not_run)

    r = sync_client.post("/api/roster/sync-notion")
    assert r.status_code == 200
    assert called["roster"] is True


def test_telegram_router_has_no_dead_sounds_notion_import():
    """The Telegram router previously imported the unused
    services.notion.sync_sounds_from_notion symbol, creating the illusion that
    the roster sync and the sound sync shared an implementation. Ensure the dead
    import is gone so the live sync surface stays unambiguous.
    """
    import routers.telegram as tg_router

    assert not hasattr(tg_router, "sync_sounds_from_notion"), (
        "dead `sync_sounds_from_notion` import leaked back into routers/telegram.py"
    )


def test_dedup_preserves_external_owner_and_never_merges_its_inventory(sync_client):
    _add_page('ns-tt-example', 'Same Handle', source='northstar')
    _add_page('acct:same', 'Same Handle', source='notion', project='existing-project')
    config = tg.load_config()
    config['inventory'] = {'ns-tt-example': [{'id': 'external-media'}],
                           'acct:same': [{'id': 'notion-media'}]}
    tg.save_config(config)
    before_roster = roster.ROSTER_PATH.read_bytes()
    before_inventory = tg.CONFIG_PATH.read_bytes()
    response = sync_client.post('/api/roster/dedup', headers=DEDUP_HEADERS)
    assert response.status_code == 200
    assert response.json()['removed'] == 0
    assert roster.ROSTER_PATH.read_bytes() == before_roster
    assert tg.CONFIG_PATH.read_bytes() == before_inventory


# ── update_page project validation ──────────────────────────────────────────


def test_update_page_rejects_unknown_integration_with_404(sync_client):
    (project_manager.PROJECTS_DIR / "quick-test").mkdir(parents=True, exist_ok=True)
    _add_page("acct:joy-to-the-world", "Joy")
    before_pages = roster.load_roster()["pages"]
    before_bytes = roster.ROSTER_PATH.read_bytes()

    r = sync_client.put(
        "/api/roster/acct:joy-to-the-wrld",
        json={"project": "quick-test"},
    )
    assert r.status_code == 404
    assert roster.load_roster()["pages"] == before_pages
    assert roster.ROSTER_PATH.read_bytes() == before_bytes


def test_update_page_rejects_unknown_integration_with_empty_roster(sync_client):
    r = sync_client.put(
        "/api/roster/acct:ghost",
        json={"drive_folder_url": "https://drive.google.com/drive/folders/abc123"},
    )
    assert r.status_code == 404
    assert roster.load_roster()["pages"] == {}


@pytest.mark.parametrize(
    "bad_project",
    ["../x", "!!!", "_post_render", "control_plane_generated"],
)
def test_update_page_rejects_invalid_project_name_with_400(sync_client, bad_project):
    _add_page("acct1", "Alpha", project="existing")
    before = roster.ROSTER_PATH.read_bytes()
    r = sync_client.put("/api/roster/acct1", json={"project": bad_project})
    assert r.status_code == 400
    assert roster.ROSTER_PATH.read_bytes() == before


def test_update_page_rejects_missing_project_with_404(sync_client):
    _add_page("acct1", "Alpha", project="existing")
    before = roster.ROSTER_PATH.read_bytes()
    r = sync_client.put("/api/roster/acct1", json={"project": "does-not-exist"})
    assert r.status_code == 404
    assert roster.ROSTER_PATH.read_bytes() == before


def test_update_page_sanitizes_existing_project_and_allows_unassign(sync_client):
    (project_manager.PROJECTS_DIR / "my-project").mkdir(parents=True)
    _add_page("acct1", "Alpha")

    r = sync_client.put("/api/roster/acct1", json={"project": "My Project"})
    assert r.status_code == 200
    assert r.json()["page"]["project"] == "my-project"
    assert roster.get_page("acct1")["project"] == "my-project"

    # Omitting project preserves the current assignment.
    r_drive = sync_client.put(
        "/api/roster/acct1",
        json={"drive_folder_url": "https://drive.google.com/drive/folders/abc123"},
    )
    assert r_drive.status_code == 200
    assert roster.get_page("acct1")["project"] == "my-project"

    # Explicit null unassigns the project.
    r_clear = sync_client.put("/api/roster/acct1", json={"project": None})
    assert r_clear.status_code == 200
    assert r_clear.json()["page"]["project"] is None
    assert roster.get_page("acct1")["project"] is None


@pytest.mark.parametrize(
    "bad_url",
    [
        "not a url at all",
        "https://example.com/docs/some-page",
    ],
)
def test_update_page_rejects_unparseable_drive_folder_url(sync_client, bad_url):
    _add_page("acct1", "Alpha")
    before = roster.ROSTER_PATH.read_bytes()

    r = sync_client.put("/api/roster/acct1", json={"drive_folder_url": bad_url})

    assert r.status_code == 400
    assert r.json()["detail"] == "Could not parse Google Drive folder ID from URL"
    assert roster.ROSTER_PATH.read_bytes() == before
    row = roster.get_page("acct1")
    assert not row.get("drive_folder_url")
    assert not row.get("drive_folder_id")
