"""Auth-gating tests for the debug router (logs/stream/jobs/errors/health/clear).

Security invariant: debug endpoints expose internal logs, errors, job traces, and a ring
buffer that has historically carried recoverable API-key fragments. They must NEVER be public
on a deployed (Railway) environment. The router-level `_gate_debug` dependency enforces:

  - MINIAPP_AGENT_KEY set      → matching X-Agent-Key required everywhere.
  - key unset + deployed       → fail closed (503), regardless of header.
  - key unset + local dev      → open.
"""

import hmac

import pytest
from fastapi import HTTPException

import routers.debug


@pytest.fixture(autouse=True)
def _clean_debug_env(monkeypatch):
    # Start each test from a known-clean state; individual tests set what they need.
    monkeypatch.delenv("MINIAPP_AGENT_KEY", raising=False)
    monkeypatch.delenv("RAILWAY_ENVIRONMENT", raising=False)
    monkeypatch.delenv("RAILWAY_SERVICE_ID", raising=False)


def test_debug_open_in_local_dev(sync_client, monkeypatch):
    # No key, not deployed → open (dev convenience).
    r = sync_client.get("/api/debug/health")
    assert r.status_code == 200
    assert "buffer" in r.json()


def test_debug_fails_closed_when_deployed_without_key(sync_client, monkeypatch):
    # No key but deployed → must NOT be public. Even with a header, no key means deny.
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    r = sync_client.get("/api/debug/health")
    assert r.status_code == 503

    r2 = sync_client.get("/api/debug/errors", headers={"X-Agent-Key": "anything"})
    assert r2.status_code == 503


def test_debug_fails_closed_on_railway_service_id(sync_client, monkeypatch):
    # The other deployed signal (service id) also closes the door.
    monkeypatch.setenv("RAILWAY_SERVICE_ID", "svc_123")
    r = sync_client.get("/api/debug/logs")
    assert r.status_code == 503


def test_debug_requires_matching_key_when_configured(sync_client, monkeypatch):
    monkeypatch.setenv("MINIAPP_AGENT_KEY", "s3cret")

    # Missing key → 401.
    assert sync_client.get("/api/debug/health").status_code == 401
    # Wrong key → 401.
    assert sync_client.get(
        "/api/debug/health", headers={"X-Agent-Key": "nope"}
    ).status_code == 401
    # Correct key → 200, even when deployed.
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    ok = sync_client.get("/api/debug/health", headers={"X-Agent-Key": "s3cret"})
    assert ok.status_code == 200


# All six debug endpoints, with the HTTP method each uses. The guard is a router-level
# dependency, so it must block EVERY one of these — not just /health. If the Depends wiring
# regresses (e.g. moved off the router, or a route added without the prefix), one of these
# parametrized cases will catch the exposed endpoint instead of silently leaking.
DEBUG_ENDPOINTS = [
    ("GET", "/api/debug/logs"),
    ("GET", "/api/debug/stream"),
    ("GET", "/api/debug/jobs/some-job-id"),
    ("GET", "/api/debug/errors"),
    ("GET", "/api/debug/health"),
    ("POST", "/api/debug/clear"),
]


@pytest.mark.parametrize("method,path", DEBUG_ENDPOINTS)
def test_every_endpoint_fails_closed_when_deployed_without_key(
    sync_client, monkeypatch, method, path
):
    # Deployed, no key → every endpoint must deny (503), even with a bogus header.
    monkeypatch.setenv("RAILWAY_ENVIRONMENT", "production")
    r = sync_client.request(method, path, headers={"X-Agent-Key": "anything"})
    assert r.status_code == 503, f"{method} {path} leaked when deployed without key"


@pytest.mark.parametrize("method,path", DEBUG_ENDPOINTS)
def test_every_endpoint_requires_key_when_configured(
    sync_client, monkeypatch, method, path
):
    monkeypatch.setenv("MINIAPP_AGENT_KEY", "s3cret")
    # Missing key → 401 on every endpoint.
    assert (
        sync_client.request(method, path).status_code == 401
    ), f"{method} {path} accepted a request with no agent key"
    # Wrong key → 401 on every endpoint.
    assert (
        sync_client.request(method, path, headers={"X-Agent-Key": "nope"}).status_code
        == 401
    ), f"{method} {path} accepted a wrong agent key"


def test_stream_serializes_non_json_extra_data(monkeypatch):
    import asyncio
    import json
    from collections import deque
    from pathlib import Path

    import debug_logger
    from routers.debug import stream_logs

    monkeypatch.setattr(debug_logger, "_buffer", deque(maxlen=debug_logger.MAX_ENTRIES))
    monkeypatch.setattr(debug_logger, "_subscribers", [])
    monkeypatch.setattr(debug_logger, "_seq", 0)

    class _FakeRequest:
        def __init__(self) -> None:
            self.checks = 0

        async def is_disconnected(self) -> bool:
            self.checks += 1
            return self.checks > 2

    class _Opaque:
        def __str__(self) -> str:
            return "opaque-marker"

    async def _run() -> list[str]:
        resp = await stream_logs(_FakeRequest(), level=None, module="test.sse", job_id=None)
        gen = resp.body_iterator
        chunks: list[str] = []
        chunks.append(await anext(gen))
        debug_logger.emit(
            "info",
            "test.sse",
            "with non-json extra",
            extra={"path": Path("/tmp/demo.mp4"), "opaque": _Opaque(), "tags": {"a"}},
        )
        chunks.append(await anext(gen))
        debug_logger.emit(
            "info",
            "test.sse",
            "with tuple-key extra",
            extra={(1, 2): "tuple-key-value"},
        )
        chunks.append(await anext(gen))
        with pytest.raises(StopAsyncIteration):
            await anext(gen)
        return chunks

    chunks = asyncio.run(_run())
    assert json.loads(chunks[0].removeprefix("data: "))["event"] == "connected"
    first = json.loads(chunks[1].removeprefix("data: "))
    assert first["message"] == "with non-json extra"
    assert first["extra"]["path"] == "/tmp/demo.mp4"
    assert first["extra"]["opaque"] == "opaque-marker"
    second = json.loads(chunks[2].removeprefix("data: "))
    assert second["message"] == "with tuple-key extra"
    assert "tuple-key-value" in second["extra"]


def test_debug_key_compare_is_constant_time(sync_client, monkeypatch):
    """The debug key guards the log ring buffer, tracebacks and job traces, so it must
    not be the weakest check for MINIAPP_AGENT_KEY: miniapp and telegram compare it with
    `hmac.compare_digest`, and so must the debug gate."""
    monkeypatch.setenv("MINIAPP_AGENT_KEY", "s3cret")
    calls = []
    real_compare = hmac.compare_digest

    def _spy(a, b):
        calls.append((a, b))
        return real_compare(a, b)

    monkeypatch.setattr(routers.debug.hmac, "compare_digest", _spy)

    assert sync_client.get(
        "/api/debug/logs", headers={"X-Agent-Key": "s3cret"}
    ).status_code == 200
    assert calls == [(b"s3cret", b"s3cret")]


def test_debug_logs_wrong_and_correct_key(sync_client, monkeypatch):
    monkeypatch.setenv("MINIAPP_AGENT_KEY", "s3cret")

    assert sync_client.get("/api/debug/logs").status_code == 401
    assert sync_client.get(
        "/api/debug/logs", headers={"X-Agent-Key": "wrong"}
    ).status_code == 401
    ok = sync_client.get("/api/debug/logs", headers={"X-Agent-Key": "s3cret"})
    assert ok.status_code == 200
    assert ok.json()["entries"] == [] or ok.json()["count"] >= 0


@pytest.mark.parametrize("supplied", ["wrong", "\u94a5\u5319\U0001f511", None, 7])
def test_debug_odd_supplied_key_is_refused_not_a_server_error(monkeypatch, supplied):
    """A wrong or odd key is refused with 401. `hmac.compare_digest` on `str` raises
    TypeError for non-ASCII input (a 500 from the gate), so the gate compares UTF-8
    bytes and never lets the exception escape. HTTP headers cannot carry non-ASCII
    (the test client refuses to send it), so this exercises the gate directly."""
    monkeypatch.setenv("MINIAPP_AGENT_KEY", "s3cret")
    with pytest.raises(HTTPException) as excinfo:
        routers.debug._gate_debug(supplied)
    assert excinfo.value.status_code == 401

    routers.debug._gate_debug(" s3cret ")


def test_health_lists_active_jobs_and_skips_malformed_rows(sync_client, monkeypatch):
    import routers.burn as burn
    import routers.clipper as clipper
    import routers.video as video

    monkeypatch.setattr(video, "jobs", {
        "v-active": {"provider": "p", "project": "proj",
                     "videos": [{"status": "done"}, {"status": "running"}]},
        "v-done": {"videos": [{"status": "done"}, {"status": "error"}]},
        "v-bad-row": {"videos": [{"provider": "no-status-key"}]},
        "v-bad-type": {"videos": [None]},
    })
    monkeypatch.setattr(clipper, "_batch_jobs", {
        "c-active": {"status": "running", "clip": "a.mp4", "total": 3},
        "c-done": {"status": "done", "clip": "b.mp4", "total": 1},
        "c-bad": "not-a-dict",
    })
    monkeypatch.setattr(burn, "_burn_jobs", {
        "b-active": {0: {"status": "done"}, 1: {"status": "burning"}},
        "b-done": {0: {"status": "done"}},
        "b-bad": "not-a-dict",
        "b-bad-item": {0: "oops"},
    })

    r = sync_client.get("/api/debug/health")
    assert r.status_code == 200
    active = r.json()["active_jobs"]
    assert set(active["video"]) == {"v-active"}
    assert active["video"]["v-active"] == {
        "provider": "p", "project": "proj", "status": ["done", "running"]}
    assert set(active["clipper"]) == {"c-active"}
    assert active["clipper"]["c-active"] == {
        "status": "running", "clip": "a.mp4", "total": 3}
    assert active["burn"] == {"b-active": {"total": 2, "done": 1}}
