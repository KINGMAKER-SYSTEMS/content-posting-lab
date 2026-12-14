"""Unit tests for debug_logger ring buffer, query filters, stats, and SSE fanout."""

import asyncio
from collections import deque
from types import SimpleNamespace

import pytest

import debug_logger


@pytest.fixture(autouse=True)
def _isolated_debug_logger(monkeypatch):
    """Isolate the module-global buffer, subscribers, and sequence counter per test."""
    monkeypatch.setattr(debug_logger, "_buffer", deque(maxlen=debug_logger.MAX_ENTRIES))
    monkeypatch.setattr(debug_logger, "_subscribers", [])
    monkeypatch.setattr(debug_logger, "_seq", 0)


def test_query_filters_ordering_limit_and_job_trace(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(debug_logger, "time", SimpleNamespace(time=lambda: now[0]))

    def emit_at(epoch: float, level: str, module: str, message: str, **kwargs) -> dict:
        now[0] = epoch
        return debug_logger.emit(level, module, message, **kwargs)

    e1 = emit_at(1000.0, "debug", "services.video", "queued render", job_id="job-1")
    e2 = emit_at(1010.0, "info", "services.video.runner", "worker started", job_id="job-10")
    e3 = emit_at(1020.0, "warning", "services.burn", "soft alert: slow frame", job_id="job-2")
    e4 = emit_at(
        1030.0,
        "error",
        "services.video.runner",
        "ALERT backend-order failed",
        job_id="job-1",
        exc_info="RuntimeError: boom",
    )
    e5 = emit_at(1040.0, "info", "routers.debug", "health snapshot checked")
    e6 = emit_at(
        1050.0,
        "critical",
        "services.video",
        "fatal crash on job-1",
        job_id="job-1",
        exc_info="SystemError: fatal",
    )

    # Newest-first ordering across the full buffer.
    all_entries = debug_logger.query()
    assert [e["seq"] for e in all_entries] == [
        e6["seq"],
        e5["seq"],
        e4["seq"],
        e3["seq"],
        e2["seq"],
        e1["seq"],
    ]

    # since: includes entries at or after the epoch, excludes older ones.
    since_entries = debug_logger.query(since=1030.0)
    assert [e["seq"] for e in since_entries] == [e6["seq"], e5["seq"], e4["seq"]]
    assert all(e["epoch"] >= 1030.0 for e in since_entries)

    # level: minimum severity (case-insensitive), newest first.
    error_entries = debug_logger.query(level="ERROR")
    assert [e["seq"] for e in error_entries] == [e6["seq"], e4["seq"]]

    warn_entries = debug_logger.query(level="warning")
    assert [e["seq"] for e in warn_entries] == [e6["seq"], e4["seq"], e3["seq"]]

    # query_errors: delegates to ERROR+ newest first and preserves tracebacks + limit.
    assert [e["seq"] for e in debug_logger.query_errors()] == [e6["seq"], e4["seq"]]
    assert debug_logger.query_errors()[1]["exc_info"] == "RuntimeError: boom"
    assert [e["seq"] for e in debug_logger.query_errors(limit=1)] == [e6["seq"]]

    # module: prefix match.
    video_entries = debug_logger.query(module="services.video")
    assert [e["seq"] for e in video_entries] == [e6["seq"], e4["seq"], e2["seq"], e1["seq"]]

    runner_entries = debug_logger.query(module="services.video.runner")
    assert [e["seq"] for e in runner_entries] == [e4["seq"], e2["seq"]]

    # job_id: exact match (does not confuse job-1 with job-10), newest first.
    job1_query = debug_logger.query(job_id="job-1")
    assert [e["seq"] for e in job1_query] == [e6["seq"], e4["seq"], e1["seq"]]

    # search: case-insensitive substring match in message.
    alert_entries = debug_logger.query(search="alert")
    assert [e["seq"] for e in alert_entries] == [e4["seq"], e3["seq"]]

    # limit: returns only the newest N matching entries.
    assert [e["seq"] for e in debug_logger.query(limit=2)] == [e6["seq"], e5["seq"]]
    assert [
        e["seq"] for e in debug_logger.query(module="services.video", limit=2)
    ] == [e6["seq"], e4["seq"]]

    # Combined filters intersect cleanly.
    combined = debug_logger.query(
        level="ERROR",
        module="services.video",
        job_id="job-1",
        since=1025.0,
        search="backend-order",
        limit=5,
    )
    assert [e["seq"] for e in combined] == [e4["seq"]]

    # query_job: exact match in chronological (oldest-first) order.
    job1_trace = debug_logger.query_job("job-1")
    assert [e["seq"] for e in job1_trace] == [e1["seq"], e4["seq"], e6["seq"]]
    assert debug_logger.query_job("job-missing") == []


def test_emit_drops_full_subscriber_and_keeps_active_subscriber(monkeypatch):
    monkeypatch.setattr(debug_logger, "MAX_SSE_QUEUE", 1)

    slow = debug_logger.subscribe()
    fast = debug_logger.subscribe()
    assert isinstance(slow, asyncio.Queue) and slow.maxsize == 1
    assert isinstance(fast, asyncio.Queue) and fast.maxsize == 1
    assert debug_logger._subscribers == [slow, fast]

    fast_received = []

    # Entry 1 fills both maxsize=1 queues; only fast drains.
    e1 = debug_logger.emit("info", "services.video", "first")
    fast_received.append(fast.get_nowait())

    # Entry 2 overflows slow (QueueFull -> dropped), while fast still receives.
    e2 = debug_logger.emit("warning", "services.video", "second")
    assert slow not in debug_logger._subscribers
    assert fast in debug_logger._subscribers
    fast_received.append(fast.get_nowait())

    # Entry 3 continues reaching fast; slow remains dropped.
    e3 = debug_logger.emit("error", "services.video", "third")
    fast_received.append(fast.get_nowait())

    assert slow not in debug_logger._subscribers
    assert debug_logger._subscribers == [fast]
    assert [e["seq"] for e in fast_received] == [e1["seq"], e2["seq"], e3["seq"]]
    assert slow.get_nowait()["seq"] == e1["seq"]
    assert slow.empty()
    assert fast.empty()

    # unsubscribe removes active subscriber and is idempotent.
    debug_logger.unsubscribe(fast)
    assert debug_logger._subscribers == []
    debug_logger.unsubscribe(fast)
    assert debug_logger._subscribers == []


def test_get_stats_empty_and_populated():
    empty = debug_logger.get_stats()
    assert empty == {
        "total_entries": 0,
        "capacity": debug_logger.MAX_ENTRIES,
        "subscribers": 0,
        "level_counts": {},
        "module_counts": {},
        "oldest": None,
        "newest": None,
    }

    q = debug_logger.subscribe()
    e1 = debug_logger.emit("info", "services.video", "first")
    debug_logger.emit("error", "services.video", "second")
    e3 = debug_logger.emit("error", "services.burn", "third")

    stats = debug_logger.get_stats()
    assert stats == {
        "total_entries": 3,
        "capacity": debug_logger.MAX_ENTRIES,
        "subscribers": 1,
        "level_counts": {"INFO": 1, "ERROR": 2},
        "module_counts": {"services.video": 2, "services.burn": 1},
        "oldest": e1["ts"],
        "newest": e3["ts"],
    }
    debug_logger.unsubscribe(q)
