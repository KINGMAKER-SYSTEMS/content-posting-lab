"""Authentication and retired-route regressions for Telegram operations."""

import pytest
from fastapi.routing import APIRoute

import app as app_module
import telegram_bot as tg_bot
from routers import telegram as tg_router
from services import json_store
from services import telegram as tg

TEST_API_KEY = "test-api-key-not-a-secret"


@pytest.fixture(autouse=True)
def isolate_config(monkeypatch, tmp_path):
    monkeypatch.setattr(tg, "CONFIG_PATH", tmp_path / "telegram_config.json")
    monkeypatch.setattr(json_store, "_LOCKS", {})
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    empty = tg._empty_config()
    tg.save_config(empty)
    yield


@pytest.fixture
def sync_client():
    """No lifespan: the API-key middleware and these routes need none, and the
    bot must never start. Server exceptions surface as test failures."""
    from fastapi.testclient import TestClient

    return TestClient(app_module.app)


@pytest.fixture
def api_key(monkeypatch):
    monkeypatch.setattr(app_module, "_APP_API_KEY", TEST_API_KEY)
    return TEST_API_KEY


# ── 1. auth ─────────────────────────────────────────────────────────────────


def _telegram_routes() -> list[tuple[str, str]]:
    out = []
    for route in tg_router.router.routes:
        if not isinstance(route, APIRoute):
            continue
        path = "/api/telegram" + route.path
        # Fill path params with a harmless literal.
        while "{" in path:
            start = path.index("{")
            end = path.index("}", start)
            path = path[:start] + "x1" + path[end + 1 :]
        for method in sorted(route.methods):
            out.append((method, path))
    return out


def test_route_inventory_is_complete():
    routes = _telegram_routes()
    # Guard against the parametrised test silently covering nothing.
    assert len(routes) >= 20
    paths = {p for _, p in routes}
    for must in (
        "/api/telegram/status",
        "/api/telegram/bot-token",
        "/api/telegram/posters",
        "/api/telegram/sound-assignments/send/x1",
    ):
        assert must in paths


@pytest.mark.parametrize("method,path", _telegram_routes())
def test_every_telegram_route_requires_api_key(sync_client, api_key, method, path):
    r = sync_client.request(method, path)
    assert r.status_code == 401, f"{method} {path} -> {r.status_code}"
    assert r.json() == {"detail": "Invalid or missing API key"}


@pytest.mark.parametrize("method,path", _telegram_routes())
def test_every_telegram_route_rejects_wrong_api_key(sync_client, api_key, method, path):
    r = sync_client.request(method, path, headers={"x-api-key": "wrong"})
    assert r.status_code == 401, f"{method} {path} -> {r.status_code}"


def test_status_with_api_key_header(sync_client, api_key):
    r = sync_client.get("/api/telegram/status", headers={"x-api-key": api_key})
    assert r.status_code == 200, r.text


def test_status_with_bearer_api_key(sync_client, api_key):
    r = sync_client.get("/api/telegram/status", headers={"Authorization": f"Bearer {api_key}"})
    assert r.status_code == 200, r.text


def test_unauthenticated_bot_token_replace_is_refused(sync_client, api_key, monkeypatch):
    started = {}

    async def _start_bot(token):
        started["token"] = token

    monkeypatch.setattr(tg_bot, "get_bot", lambda: None)
    monkeypatch.setattr(tg_bot, "start_bot", _start_bot)
    tg.set_bot_token("111:original")

    r = sync_client.put("/api/telegram/bot-token", json={"token": "999:attacker"})
    assert r.status_code == 401
    assert started == {}
    assert tg.get_bot_token() == "111:original"

    r = sync_client.delete("/api/telegram/bot-token")
    assert r.status_code == 401
    assert tg.get_bot_token() == "111:original"


def test_health_stays_exempt(sync_client, api_key):
    assert sync_client.get("/api/health").status_code == 200


def test_miniapp_stays_on_its_own_initdata_auth(sync_client, api_key, monkeypatch):
    monkeypatch.delenv("MINIAPP_DEV_AUTH", raising=False)
    r = sync_client.get("/api/miniapp/me")
    # Reaches the mini-app router (initData auth), not the API-key middleware.
    assert r.status_code == 401
    assert r.json()["detail"] != "Invalid or missing API key"


def test_other_api_routes_still_require_key(sync_client, api_key):
    assert sync_client.get("/api/roster/").status_code == 401


def test_no_telegram_webhook_route_exists():
    """If a webhook route is ever added it must verify
    X-Telegram-Bot-Api-Secret-Token and be exempted explicitly, not by prefix."""
    for route in tg_router.router.routes:
        assert "webhook" not in getattr(route, "path", "").lower()
    assert not any(s.startswith("/api/telegram") for s in app_module._AUTH_SKIP)




@pytest.mark.parametrize("method,path", [
    ("PUT", "/api/telegram/staging-group"),
    ("POST", "/api/telegram/staging-group/sync-topics"),
    ("POST", "/api/telegram/send"),
    ("POST", "/api/telegram/send-batch"),
    ("POST", "/api/telegram/assign-batch"),
    ("POST", "/api/telegram/forward/page"),
    ("GET", "/api/telegram/inventory"),
    ("GET", "/api/telegram/schedule"),
    ("POST", "/api/telegram/batch/run"),
    ("POST", "/api/telegram/sounds/forward-all"),
    ("POST", "/api/telegram/posters/p/sync-topics"),
    ("POST", "/api/pipeline/p/forward-to-topic"),
])
def test_retired_telegram_operations_are_unavailable(sync_client, method, path):
    assert sync_client.request(method, path).status_code in (404, 405)


# ── poster binding admin key ────────────────────────────────────────────────


@pytest.fixture
def poster_client(sync_client, api_key, monkeypatch):
    tg.set_poster("p1", {"name": "P One"})
    monkeypatch.delenv("RAILWAY_ENVIRONMENT", raising=False)
    monkeypatch.delenv("RAILWAY_SERVICE_ID", raising=False)
    monkeypatch.delenv("MINIAPP_AGENT_KEY", raising=False)
    sync_client.headers.update({"X-API-Key": api_key})
    return sync_client


def _bound_ids():
    return tg.get_poster("p1").get("telegram_user_ids", [])


def test_bind_fails_closed_on_railway_without_agent_key(poster_client, monkeypatch):
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    r = poster_client.post("/api/telegram/posters/p1/users", json={"user_id": 42})
    assert r.status_code == 503
    assert _bound_ids() == []
    r = poster_client.delete("/api/telegram/posters/p1/users/42")
    assert r.status_code == 503


def test_bind_fails_closed_on_railway_service_id(poster_client, monkeypatch):
    monkeypatch.setenv("RAILWAY_SERVICE_ID", "svc")
    r = poster_client.post("/api/telegram/posters/p1/users", json={"user_id": 42})
    assert r.status_code == 503
    assert _bound_ids() == []


def test_bind_stays_open_locally_without_agent_key(poster_client):
    r = poster_client.post("/api/telegram/posters/p1/users", json={"user_id": 42})
    assert r.status_code == 200
    assert _bound_ids() == [42]


def test_bind_wrong_key_401_right_key_200(poster_client, monkeypatch):
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    monkeypatch.setenv("MINIAPP_AGENT_KEY", "agent-key-not-a-secret")
    url = "/api/telegram/posters/p1/users"
    assert poster_client.post(url, json={"user_id": 42}).status_code == 401
    bad = poster_client.post(url, json={"user_id": 42}, headers={"X-Agent-Key": "nope"})
    assert bad.status_code == 401
    assert _bound_ids() == []
    ok = poster_client.post(
        url, json={"user_id": 42}, headers={"X-Agent-Key": "agent-key-not-a-secret"}
    )
    assert ok.status_code == 200
    assert _bound_ids() == [42]
    gone = poster_client.delete(
        "/api/telegram/posters/p1/users/42", headers={"X-Agent-Key": "agent-key-not-a-secret"}
    )
    assert gone.status_code == 200
    assert _bound_ids() == []
