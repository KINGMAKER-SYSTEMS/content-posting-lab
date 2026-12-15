"""Tests for POST /sound-assignments/send-all and the sound sync routes in routers/telegram.py.

No network and no real bot: `_tg_bot`, `list_posters`, `hub_configured`,
`hub_sync_sound_status` and the Notion helpers are stubbed on the router.
"""

import logging
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import telegram as tg_router


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(tg_router.router, prefix="/api/telegram")
    return TestClient(app)


async def _no_sleep(_seconds):
    return None


class _Bot:
    """Stub for telegram_bot: scripted per-poster outcomes, records calls."""

    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.calls = []

    def get_bot(self):
        return object()

    async def send_sound_assignments(self, poster_id, poster, page_names):
        self.calls.append(poster_id)
        outcome = self.outcomes[poster_id]
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _install(monkeypatch, posters, outcomes):
    bot = _Bot(outcomes)
    monkeypatch.setattr(tg_router, "_tg_bot", bot)
    monkeypatch.setattr(tg_router, "list_posters", lambda: posters)
    monkeypatch.setattr(tg_router, "_page_name_lookup", lambda: {})
    monkeypatch.setattr(tg_router, "asyncio", SimpleNamespace(sleep=_no_sleep))
    return bot


# ── send-all ────────────────────────────────────────────────────────────────


def test_send_all_requires_running_bot(client, monkeypatch):
    monkeypatch.setattr(tg_router, "_tg_bot", SimpleNamespace(get_bot=lambda: None))
    assert client.post("/api/telegram/sound-assignments/send-all").status_code == 503


def test_send_all_no_posters(client, monkeypatch):
    _install(monkeypatch, [], {})
    r = client.post("/api/telegram/sound-assignments/send-all")
    assert r.status_code == 200
    assert r.json() == {
        "ok": True, "sent": [], "skipped": [], "errors": [], "total_posters": 0,
    }


def test_send_all_sorts_every_outcome_and_continues_after_exceptions(client, monkeypatch):
    posters = [
        {"poster_id": "", "chat_id": "1"},            # no id
        {"poster_id": "nochat"},                      # no chat_id
        {"poster_id": "value", "chat_id": "2"},       # ValueError
        {"poster_id": "boom", "chat_id": "3"},        # generic exception
        {"poster_id": "topic", "chat_id": "4"},       # topic_create_failed
        {"poster_id": "empty", "chat_id": "5"},       # unsent with reason
        {"poster_id": "bare", "chat_id": "6"},        # unsent, no reason
        {"poster_id": "ok", "chat_id": "7"},          # sent
    ]
    outcomes = {
        "value": ValueError("bad poster config"),
        "boom": RuntimeError("x" * 500),
        "topic": {"sent": False, "reason": "topic_create_failed"},
        "empty": {"sent": False, "reason": "no_active_songs"},
        "bare": {"sent": False},
        "ok": {"sent": True, "song_count": 3, "page_count": 2, "skipped_pages": []},
    }
    bot = _install(monkeypatch, posters, outcomes)

    r = client.post("/api/telegram/sound-assignments/send-all")
    assert r.status_code == 200
    body = r.json()

    assert body["skipped"] == [
        {"poster_id": "", "reason": "missing_chat_id"},
        {"poster_id": "nochat", "reason": "missing_chat_id"},
        {"poster_id": "empty", "reason": "no_active_songs"},
        {"poster_id": "bare", "reason": "skipped"},
    ]
    assert body["sent"] == [{"poster_id": "ok", "song_count": 3, "page_count": 2}]
    assert [e["poster_id"] for e in body["errors"]] == ["value", "boom", "topic"]
    assert body["errors"][0]["error"] == "bad poster config"
    assert body["errors"][1]["error"] == "x" * 200  # generic error truncated
    assert body["errors"][2]["error"] == "topic_create_failed"
    assert body["total_posters"] == len(posters)
    assert body["ok"] is True
    # Posters without id/chat_id never reach the bot; every other one does,
    # including those after the failures.
    assert bot.calls == ["value", "boom", "topic", "empty", "bare", "ok"]


def test_send_all_counts_match_total(client, monkeypatch):
    posters = [{"poster_id": f"p{i}", "chat_id": str(i)} for i in range(3)]
    ok = {"sent": True, "song_count": 1, "page_count": 1, "skipped_pages": []}
    _install(monkeypatch, posters, {"p0": ok, "p1": ok, "p2": ok})
    body = client.post("/api/telegram/sound-assignments/send-all").json()
    assert len(body["sent"]) == 3
    assert body["skipped"] == [] and body["errors"] == []
    assert body["total_posters"] == 3


# ── sound sync ──────────────────────────────────────────────────────────────

SYNC_ROUTES = ["/sounds/sync", "/sounds/sync-notion", "/sounds/sync-hub"]


@pytest.fixture
def hub(monkeypatch):
    """Hub configured, Notion not configured; records sync kwargs."""
    calls = []

    async def _sync(notion_campaigns=None):
        calls.append(notion_campaigns)
        return {"synced": 4}

    monkeypatch.setattr(tg_router, "hub_configured", lambda: True)
    monkeypatch.setattr(tg_router, "notion_configured", lambda: False)
    monkeypatch.setattr(tg_router, "hub_sync_sound_status", _sync)
    return calls


@pytest.mark.parametrize("route", SYNC_ROUTES)
def test_sync_hub_not_configured_503(client, monkeypatch, route):
    monkeypatch.setattr(tg_router, "hub_configured", lambda: False)
    r = client.post(f"/api/telegram{route}")
    assert r.status_code == 503
    assert r.json() == {"detail": "Campaign Hub not configured"}


@pytest.mark.parametrize("route", SYNC_ROUTES)
def test_sync_hub_only_when_notion_unconfigured(client, hub, route):
    r = client.post(f"/api/telegram{route}")
    assert r.status_code == 200
    assert r.json() == {"synced": 4}
    assert hub == [None]


def test_sync_passes_notion_data_to_hub(client, hub, monkeypatch):
    import services.notion as notion

    async def _fetch():
        return [{"campaign": "A"}]

    monkeypatch.setattr(tg_router, "notion_configured", lambda: True)
    monkeypatch.setattr(notion, "fetch_campaigns_with_sounds", _fetch)
    assert client.post("/api/telegram/sounds/sync").json() == {"synced": 4}
    assert hub == [[{"campaign": "A"}]]


def test_sync_notion_failure_is_logged_and_hub_only_continues(client, hub, monkeypatch, caplog):
    import services.notion as notion

    async def _fetch():
        raise RuntimeError("notion down")

    monkeypatch.setattr(tg_router, "notion_configured", lambda: True)
    monkeypatch.setattr(notion, "fetch_campaigns_with_sounds", _fetch)
    with caplog.at_level(logging.WARNING):
        r = client.post("/api/telegram/sounds/sync")
    assert r.status_code == 200
    assert r.json() == {"synced": 4}
    assert hub == [None]
    assert any("Notion fetch failed" in rec.getMessage() for rec in caplog.records)


@pytest.mark.parametrize("route", SYNC_ROUTES)
def test_sync_hub_exception_is_502(client, monkeypatch, route):
    async def _boom(notion_campaigns=None):
        raise RuntimeError("hub exploded")

    monkeypatch.setattr(tg_router, "hub_configured", lambda: True)
    monkeypatch.setattr(tg_router, "notion_configured", lambda: False)
    monkeypatch.setattr(tg_router, "hub_sync_sound_status", _boom)
    r = client.post(f"/api/telegram{route}")
    assert r.status_code == 502
    assert "Sound sync failed" in r.json()["detail"]


def test_legacy_routes_match_unified_result(client, hub):
    unified = client.post("/api/telegram/sounds/sync").json()
    assert client.post("/api/telegram/sounds/sync-notion").json() == unified
    assert client.post("/api/telegram/sounds/sync-hub").json() == unified
