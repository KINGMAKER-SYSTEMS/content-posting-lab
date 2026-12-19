"""Tests for POST /api/control-plane/v1/media-retention/remedy (the watcher remedy).

The control-plane lab-volume-watch job calls this route to revive a dead
retention/compaction thread and force one bounded floor pass. What matters:

  * bearer-only: without the machine token it refuses (401) and with no token
    configured it fails closed (503);
  * a dead thread is reported revived, and start_compaction_scheduler is called;
  * exactly one forced pass runs with pressure="floor" (never a normal window);
  * the pass runs off the event loop (anyio.to_thread), so the real sweep's disk
    and HTTP work cannot block a Railway request thread.
"""

import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.control_plane as cp
import routers.control_plane_maintenance as maintenance


TOKEN = "test-control-plane-token"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    monkeypatch.delenv("CONTENT_LAB_MEDIA_RETENTION", raising=False)
    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    return TestClient(app)


def _quiet_threads(monkeypatch):
    # The real loops spin forever; replace them so any thread the route starts
    # returns at once. The route reports what it *revived* (pre-call), not a
    # liveness re-read a microsecond later.
    monkeypatch.setattr(cp, "_compaction_loop", lambda: None)
    monkeypatch.setattr(cp, "_media_retention_loop", lambda: None)
    monkeypatch.setattr(cp, "_COMPACTION_THREAD", None)
    monkeypatch.setattr(cp, "_MEDIA_RETENTION_THREAD", None)


def _remedy(monkeypatch):
    calls = []
    monkeypatch.setattr(cp, "run_generated_media_retention_once",
                        lambda *, pressure=None: calls.append(pressure) or {
                            "clip_files": 1, "stray_files": 2, "failed": 0,
                            "bytes_freed": 123, "unconfirmed_bytes_kept": 0})
    return calls


_HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "X-RT-Lane": "content-bucket-control-plane",
}


def test_remedy_honors_the_operator_kill_switch(client, monkeypatch):
    _quiet_threads(monkeypatch)
    calls = _remedy(monkeypatch)
    for value in ("off", "OFF", " Off "):
        monkeypatch.setenv("CONTENT_LAB_MEDIA_RETENTION", value)
        response = client.post(
            "/api/control-plane/v1/media-retention/remedy",
            headers=_HEADERS,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["schema"] == "content-lab.media-retention-remedy.v1"
        # Dead threads are still revived; the sweep itself stays paused.
        assert body["revivedThreads"] == ["compaction", "media_retention"]
        assert body["paused"] is True
        assert "summary" not in body
    assert calls == []                      # no forced pass, no D1 probes, no deletes


def test_remedy_runs_when_the_switch_is_unset_or_not_off(client, monkeypatch):
    _quiet_threads(monkeypatch)
    calls = _remedy(monkeypatch)
    for value in (None, "", "on", "of", "false"):
        if value is None:
            monkeypatch.delenv("CONTENT_LAB_MEDIA_RETENTION", raising=False)
        else:
            monkeypatch.setenv("CONTENT_LAB_MEDIA_RETENTION", value)
        response = client.post(
            "/api/control-plane/v1/media-retention/remedy",
            headers=_HEADERS,
        )
        assert response.status_code == 200
        body = response.json()
        assert body["paused"] is False
        assert body["summary"]["bytes_freed"] == 123
    assert calls == ["floor"] * 5


def test_remedy_revives_dead_threads_and_runs_one_floor_pass(client, monkeypatch):
    _quiet_threads(monkeypatch)
    calls = _remedy(monkeypatch)
    response = client.post(
        "/api/control-plane/v1/media-retention/remedy",
        headers=_HEADERS,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["schema"] == "content-lab.media-retention-remedy.v1"
    assert body["revivedThreads"] == ["compaction", "media_retention"]
    assert calls == ["floor"]                      # one forced pass, floor pressure
    assert body["paused"] is False
    assert body["summary"]["bytes_freed"] == 123


def test_remedy_is_idempotent_and_reports_no_revivals_when_threads_alive(client, monkeypatch):
    calls = _remedy(monkeypatch)
    # Simulate a healthy process: both threads already alive.
    class _Alive:
        def is_alive(self):
            return True
    monkeypatch.setattr(cp, "_COMPACTION_THREAD", _Alive())
    monkeypatch.setattr(cp, "_MEDIA_RETENTION_THREAD", _Alive())
    response = client.post(
        "/api/control-plane/v1/media-retention/remedy",
        headers=_HEADERS,
    )
    assert response.status_code == 200
    assert response.json()["revivedThreads"] == []
    assert calls == ["floor"]                      # still runs the forced pass


def _fail_if_reached(monkeypatch):
    """Make any side effect of the route fail loudly.

    A refused call must not revive threads, probe thread liveness or run the
    forced deletion pass, so a wrongly authorized request fails the test at the
    side effect instead of passing on a lucky status code.
    """
    def _boom(name):
        def _fail(*args, **kwargs):
            pytest.fail(f"{name} ran for a request that should have been refused")
        return _fail

    for name in (
        "start_compaction_scheduler",
        "_dead_retention_threads",
        "run_generated_media_retention_once",
    ):
        monkeypatch.setattr(cp, name, _boom(name))


_REMEDY_URL = "/api/control-plane/v1/media-retention/remedy"
_LANE_DETAIL = "X-RT-Lane must be content-bucket-control-plane"


def test_remedy_refuses_without_the_machine_token(client, monkeypatch):
    _fail_if_reached(monkeypatch)
    response = client.post(
        _REMEDY_URL,
        headers={"X-RT-Lane": "content-bucket-control-plane"},
    )
    assert response.status_code == 401


@pytest.mark.parametrize(
    "authorization",
    ["Bearer wrong", "Bearer ", "Basic " + TOKEN, TOKEN, ""],
)
def test_remedy_refuses_an_incorrect_token(client, monkeypatch, authorization):
    _fail_if_reached(monkeypatch)
    response = client.post(
        _REMEDY_URL,
        headers={
            "Authorization": authorization,
            "X-RT-Lane": "content-bucket-control-plane",
        },
    )
    assert response.status_code == 401


def test_remedy_refuses_a_non_control_plane_lane(client, monkeypatch):
    _fail_if_reached(monkeypatch)
    response = client.post(
        _REMEDY_URL,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "X-RT-Lane": "some-other-lane",
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"] == _LANE_DETAIL


def test_remedy_refuses_a_missing_lane_header(client, monkeypatch):
    _fail_if_reached(monkeypatch)
    response = client.post(
        _REMEDY_URL,
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == _LANE_DETAIL


def test_remedy_checks_the_token_before_the_lane(client, monkeypatch):
    # A bad token on the wrong lane answers 401, never 400: the lane error
    # must not be reachable by an unauthenticated caller.
    _fail_if_reached(monkeypatch)
    response = client.post(
        _REMEDY_URL,
        headers={"Authorization": "Bearer wrong", "X-RT-Lane": "some-other-lane"},
    )
    assert response.status_code == 401
    assert _LANE_DETAIL not in response.text


_SCHEDULER_NAMES = ("content-lab-job-compaction", "content-lab-media-retention")


def _park_on_stop() -> None:
    maintenance._COMPACTION_STOP.wait()


def _live_scheduler_threads() -> list[threading.Thread]:
    return [
        thread for thread in threading.enumerate()
        if thread.is_alive() and thread.name in _SCHEDULER_NAMES
    ]


def _stop_and_join_scheduler_threads() -> None:
    maintenance.stop_compaction_scheduler()
    stuck = []
    for thread in list(threading.enumerate()):
        if thread.name in _SCHEDULER_NAMES:
            thread.join(timeout=5)
            if thread.is_alive():
                stuck.append(thread.name)
    maintenance._COMPACTION_STOP.clear()
    assert stuck == []


def test_concurrent_scheduler_starts_one_thread_of_each_name(monkeypatch):
    monkeypatch.setattr(maintenance, "_compaction_loop", _park_on_stop)
    monkeypatch.setattr(maintenance, "_media_retention_loop", _park_on_stop)
    monkeypatch.setattr(maintenance, "_COMPACTION_THREAD", None)
    monkeypatch.setattr(maintenance, "_MEDIA_RETENTION_THREAD", None)
    maintenance._COMPACTION_STOP.clear()
    callers = [
        threading.Thread(target=maintenance.start_compaction_scheduler)
        for _ in range(2)
    ]
    try:
        for caller in callers:
            caller.start()
        for caller in callers:
            caller.join(timeout=5)
            assert not caller.is_alive()
        assert sorted(thread.name for thread in _live_scheduler_threads()) == sorted(_SCHEDULER_NAMES)
    finally:
        _stop_and_join_scheduler_threads()


def test_start_does_not_clear_stop_while_an_exiting_thread_is_alive(monkeypatch):
    entered = threading.Barrier(3)
    release = threading.Event()

    def _hold() -> None:
        entered.wait(timeout=5)
        release.wait(timeout=5)

    monkeypatch.setattr(maintenance, "_compaction_loop", _hold)
    monkeypatch.setattr(maintenance, "_media_retention_loop", _hold)
    monkeypatch.setattr(maintenance, "_COMPACTION_THREAD", None)
    monkeypatch.setattr(maintenance, "_MEDIA_RETENTION_THREAD", None)
    maintenance._COMPACTION_STOP.clear()
    try:
        maintenance.start_compaction_scheduler()
        entered.wait(timeout=5)
        maintenance.stop_compaction_scheduler()
        assert maintenance._COMPACTION_STOP.is_set()
        maintenance.start_compaction_scheduler()
        assert maintenance._COMPACTION_STOP.is_set()
        assert sorted(thread.name for thread in _live_scheduler_threads()) == sorted(_SCHEDULER_NAMES)
    finally:
        release.set()
        _stop_and_join_scheduler_threads()


def test_remedy_fails_closed_when_no_token_is_configured(monkeypatch, tmp_path):
    _fail_if_reached(monkeypatch)
    monkeypatch.delenv("CONTROL_PLANE_TOKEN", raising=False)
    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    response = TestClient(app).post(
        "/api/control-plane/v1/media-retention/remedy",
        headers={
            "Authorization": "Bearer anything",
            "X-RT-Lane": "content-bucket-control-plane",
        },
    )
    assert response.status_code == 503
