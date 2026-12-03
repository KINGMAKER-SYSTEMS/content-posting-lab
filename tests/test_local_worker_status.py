"""Local-worker queue status line, the one STUCK alert, and the ready report."""

import asyncio
import logging
import re

from fastapi import FastAPI
from fastapi.testclient import TestClient

import app as app_module
from routers.local_worker import router as local_worker_router
from services import local_worker_queue as queue

KEY = "worker-secret"
AUTH = {"X-Worker-Key": KEY}
_LINE = re.compile(
    r"^local-worker \d+/1, queued \d+, oldest pending (?:none|\d+s|\d+m|\d+h\d\dm|\d+d\d\dh), "
    r"last wake (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d|unknown)(?:, STUCK)?$"
)


class _Clock:
    def __init__(self, now: float):
        self.now = now

    def monotonic(self) -> float:
        return self.now


def _probe() -> FastAPI:
    probe = FastAPI()
    probe.include_router(local_worker_router, prefix="/api/local-worker")
    probe.add_api_route("/api/ready", app_module.ready_check, methods=["GET"])
    probe.add_api_route("/api/health", app_module.health_check, methods=["GET"])
    return probe


def _info_lines(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.INFO and record.getMessage().startswith("local-worker ")
    ]


def _alerts(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.ERROR and record.getMessage().startswith("ALERT local-worker:")
    ]


async def test_wake_line_counts_the_oldest_waiting_job(monkeypatch):
    queue.reset()
    clock = _Clock(1_000_000.0)
    monkeypatch.setattr(queue, "time", clock)
    older = queue.enqueue({"model_id": "m", "prompt": "older"})
    clock.now += 3 * 60
    queue.enqueue({"model_id": "m", "prompt": "newer"})
    clock.now = older.created + 12 * 60

    snap = queue.note_wake(busy=False)

    assert (snap["live"], snap["cap"], snap["queued"]) == (0, 1, 2)
    assert snap["oldest_pending_seconds"] == 12 * 60
    assert snap["stuck"] is False
    assert _LINE.fullmatch(snap["line"])
    assert snap["line"].startswith("local-worker 0/1, queued 2, oldest pending 12m, last wake ")
    assert not snap["line"].endswith("STUCK")
    assert queue.public_status() == snap
    queue.reset()


async def test_stuck_when_the_worker_is_free_and_the_oldest_job_is_over_15_minutes(monkeypatch, caplog):
    queue.reset()
    clock = _Clock(1_000_000.0)
    monkeypatch.setattr(queue, "time", clock)
    queue.enqueue({"model_id": "m", "prompt": "waiting"})
    clock.now += 16 * 60

    with caplog.at_level(logging.INFO, logger="content_lab.local_worker_queue"):
        first = queue.note_wake(busy=False)
        second = queue.note_wake(busy=False)
        assert len(_info_lines(caplog)) == 2
        assert _alerts(caplog) == ["ALERT local-worker: " + first["line"]]
        # A wake that is not stuck arms one new alert for the next episode.
        assert queue.note_wake(busy=True)["stuck"] is False
        armed = queue.note_wake(busy=False)

    assert first["stuck"] is True
    assert first["oldest_pending_seconds"] == 16 * 60
    assert first["line"].endswith("oldest pending 16m, last wake " + first["last_wake"] + ", STUCK")
    assert second["line"].endswith(", STUCK")
    assert armed["stuck"] is True
    assert _alerts(caplog) == [
        "ALERT local-worker: " + first["line"],
        "ALERT local-worker: " + armed["line"],
    ]
    queue.reset()


async def test_not_stuck_at_15_minutes_while_busy_offline_rendering_or_empty(monkeypatch, caplog):
    queue.reset()
    clock = _Clock(1_000_000.0)
    monkeypatch.setattr(queue, "time", clock)
    waiting = queue.enqueue({"model_id": "m", "prompt": "waiting"})
    clock.now = waiting.created + 15 * 60

    with caplog.at_level(logging.INFO, logger="content_lab.local_worker_queue"):
        at_limit = queue.note_wake(busy=False)
        assert at_limit["oldest_pending_seconds"] == 15 * 60
        assert at_limit["stuck"] is False
        assert "STUCK" not in at_limit["line"]

        clock.now = waiting.created + 16 * 60
        busy = queue.note_wake(busy=True)
        assert busy["queued"] == 1
        assert "oldest pending 16m" in busy["line"]
        assert busy["stuck"] is False
        assert "STUCK" not in busy["line"]

        queue.reset()
        offline = queue.enqueue({"model_id": "m", "prompt": "offline"})
        clock.now = offline.created + 16 * 60
        unread = queue.status()
        assert unread["queued"] == 1
        assert unread["stuck"] is False
        assert unread["line"].endswith("last wake unknown")

        queue.reset()
        rendering = queue.enqueue({"model_id": "m", "prompt": "rendering"})
        clock.now = rendering.created
        queue.claim()
        behind = queue.enqueue({"model_id": "m", "prompt": "behind"})
        behind.created = clock.now - 16 * 60
        held = queue.note_wake(busy=False)
        assert (held["live"], held["queued"], held["stuck"]) == (1, 1, False)
        assert "STUCK" not in held["line"]

        queue.reset()
        empty = queue.note_wake(busy=False)

    assert "queued 0, oldest pending none" in empty["line"]
    assert empty["stuck"] is False
    assert _alerts(caplog) == []
    queue.reset()


def test_check_in_logs_one_line_and_the_status_route_returns_it(monkeypatch, caplog):
    queue.reset()
    monkeypatch.setenv("LOCAL_WORKER_KEY", KEY)
    with caplog.at_level(logging.INFO, logger="content_lab.local_worker_queue"):
        with TestClient(_probe()) as client:
            empty = client.post("/api/local-worker/claim", params={"wait": "0.6"}, headers=AUTH)
            assert empty.status_code == 200 and empty.json() == {"job": None}
            lines = _info_lines(caplog)
            assert len(lines) == 1
            assert _LINE.fullmatch(lines[0])
            assert lines[0].startswith("local-worker 0/1, queued 0, oldest pending none, last wake ")
            status = client.get("/api/local-worker/status", headers=AUTH)
            assert status.status_code == 200
            body = status.json()
            assert body["line"] == lines[0]
            assert body["queued"] == 0
            assert body["live"] == 0
            assert body["cap"] == 1
            assert body["stuck"] is False

            caplog.clear()
            busy = client.post("/api/local-worker/claim", params={"busy": "true"}, headers=AUTH)
            assert busy.status_code == 200 and busy.json() == {"job": None}
            assert len(_info_lines(caplog)) == 1
            assert client.get("/api/local-worker/status", headers=AUTH).json()["line"] == _info_lines(caplog)[0]
    queue.reset()


def test_http_claim_of_an_old_job_logs_stuck_once(monkeypatch, caplog):
    queue.reset()
    monkeypatch.setenv("LOCAL_WORKER_KEY", KEY)
    clock = _Clock(1_000_000.0)
    monkeypatch.setattr(queue, "time", clock)

    async def _enqueue():
        return queue.enqueue({"model_id": "m", "prompt": "old"})

    asyncio.run(_enqueue())
    clock.now += 16 * 60
    with TestClient(_probe()) as client:
        with caplog.at_level(logging.INFO, logger="content_lab.local_worker_queue"):
            claimed = client.post("/api/local-worker/claim", headers=AUTH)
            again = client.post("/api/local-worker/claim", headers=AUTH)
        assert claimed.status_code == 200
        assert claimed.json()["job"]["prompt"] == "old"
        assert again.json()["job"] is None
        lines = _info_lines(caplog)
        assert len(lines) == 2
        assert lines[0].endswith(", STUCK")
        assert "queued 1" in lines[0]
        assert "STUCK" not in lines[1]
        assert _alerts(caplog) == ["ALERT local-worker: " + lines[0]]
    queue.reset()


def test_status_route_rejects_a_missing_or_unconfigured_key(monkeypatch):
    queue.reset()
    monkeypatch.setenv("LOCAL_WORKER_KEY", KEY)
    with TestClient(_probe()) as client:
        assert client.get("/api/local-worker/status").status_code == 401
        wrong = client.get("/api/local-worker/status", headers={"X-Worker-Key": "wrong"})
        assert wrong.status_code == 401
        monkeypatch.delenv("LOCAL_WORKER_KEY")
        assert client.get("/api/local-worker/status", headers=AUTH).status_code == 503
    queue.reset()


def test_ready_reports_the_queue_only_when_the_worker_key_is_set(monkeypatch):
    queue.reset()
    monkeypatch.delenv("CONTENT_LAB_POST_RENDER_ROOT", raising=False)
    monkeypatch.setattr(app_module, "_tool_checked_at", app_module.time.monotonic())
    clock = _Clock(1_000_000.0)
    monkeypatch.setattr(queue, "time", clock)

    async def _enqueue():
        return queue.enqueue({"model_id": "m", "prompt": "old"})

    asyncio.run(_enqueue())
    clock.now += 16 * 60
    queue.note_wake(busy=False)

    monkeypatch.setenv("LOCAL_WORKER_KEY", KEY)
    with TestClient(_probe()) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert "local_worker" not in health.json()
        ready = client.get("/api/ready")
        assert ready.status_code == 200
        body = ready.json()
        assert body["status"] == "ok"
        assert body["post_render"]["state"] == "disabled"
        reported = body["local_worker"]
        assert reported["stuck"] is True
        assert reported["queued"] == 1
        assert reported["live"] == 0
        assert reported["cap"] == 1
        assert reported["oldest_pending_seconds"] == 16 * 60
        assert reported["line"].endswith(", STUCK")
        assert _LINE.fullmatch(reported["line"])

    monkeypatch.delenv("LOCAL_WORKER_KEY")
    with TestClient(_probe()) as client:
        omitted = client.get("/api/ready")
    assert omitted.status_code == 200
    assert "local_worker" not in omitted.json()
    queue.reset()
