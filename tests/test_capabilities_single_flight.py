"""A slow capabilities computation must not take /api/health down with it.

The Lab runs as one process. capabilities() is a sync route, so FastAPI runs
it in a worker thread, and its planning is pure-Python CPU that holds the GIL.
When the Worker retried a slow page, every retry computed the same answer in
its own thread, and together they starved the async /api/health until the
host's health checks timed out and restarted the Lab. These tests pin the
fix: callers for the same page and inputs share ONE computation, a different
page never shares (or waits on) another page's, failures are not kept, and
health keeps answering while a computation burns CPU.
"""

from __future__ import annotations

import asyncio
import threading
import time
import types

import httpx
import pytest
from fastapi import HTTPException

import app as app_module
from routers import control_plane as cp
from services.json_store import atomic_save

TOKEN = "test-control-plane-token"
PAGE_A = "acct:single-flight-a"
PAGE_B = "acct:single-flight-b"
BURN_SECONDS = 3.0
# Same-page requests in flight at once, as when the Worker gives up on a slow
# answer and asks again while the first computation is still running.
RETRIES = 32


@pytest.fixture
def job_path(tmp_path, monkeypatch):
    path = tmp_path / "jobs.json"
    monkeypatch.setattr(cp, "_jobs_path", lambda: path)
    cp._jobs_snapshot = None
    cp._jobs_decode_pending.clear()
    cp._capabilities_cache.clear()
    atomic_save(path, {"jobs": {}, "version": 1, "byIdempotency": {}, "served": {}})
    # Publish once so every call in a test sees the SAME job generation.
    cp._read_jobs_snapshot()
    yield path
    cp._capabilities_cache.clear()


def _scaffold(monkeypatch, heavy):
    """Reach the uncached computation for any page, with `heavy` standing in
    for the expensive part. Each page gets its own intent, so its own key."""
    monkeypatch.setattr(
        cp, "_current_intent_for_capabilities",
        lambda page_id: ({"contentNiche": "TRUCK", "contentEngine": page_id}, f"intent:{page_id}"),
    )
    monkeypatch.setattr(cp, "list_registered_recipe_bindings", lambda *args: [])

    def registry():
        profiles = {
            page_id: types.SimpleNamespace(
                content_niche="TRUCK", content_engine=page_id,
                execution_status="commissioned", format_slug=f"fmt-{page_id[-1]}",
                format_contract_version="v1", max_quantity=3,
            )
            for page_id in (PAGE_A, PAGE_B)
        }
        return profiles, "fixed-registry-hash"

    monkeypatch.setattr(cp, "load_engine_registry", registry)
    real_views = cp._capabilities_job_views

    def views(jobs_snapshot, page_id):
        heavy(page_id)
        return real_views(jobs_snapshot, page_id)

    monkeypatch.setattr(cp, "_capabilities_job_views", views)


def _burn_cpu(seconds):
    deadline = time.monotonic() + seconds
    total = 0
    while time.monotonic() < deadline:
        total += sum(i * i for i in range(2_000))
    return total


async def test_health_answers_while_slow_capabilities_computation_runs(job_path, monkeypatch):
    started = threading.Event()
    computations = []

    def heavy(page_id):
        computations.append(page_id)
        started.set()
        _burn_cpu(BURN_SECONDS)

    _scaffold(monkeypatch, heavy)
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    monkeypatch.setattr(app_module, "_APP_API_KEY", None)
    monkeypatch.setattr(app_module, "generation_budget_status", lambda: {"corrupt": False})
    monkeypatch.setattr(app_module, "_tool_status", (True, True))
    monkeypatch.setattr(app_module, "_tool_checked_at", time.monotonic())

    transport = httpx.ASGITransport(app=app_module.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://lab.test") as client:
        headers = {"Authorization": f"Bearer {TOKEN}", "X-RT-Page-Id": PAGE_A}
        retries = [
            asyncio.create_task(client.get("/api/control-plane/v1/capabilities", headers=headers))
            for _ in range(RETRIES)
        ]
        assert await asyncio.to_thread(started.wait, 10), "the slow computation never started"
        await asyncio.sleep(0.3)  # let every retry reach the endpoint

        latencies = []
        for _ in range(5):
            began = time.monotonic()
            health = await client.get("/api/health")
            latencies.append(time.monotonic() - began)
            assert health.status_code == 200
            assert health.json()["status"] == "ok"
        assert computations, "health was measured with no computation in flight"

        responses = await asyncio.wait_for(asyncio.gather(*retries), timeout=120)

    assert max(latencies) < 1.0, (
        f"health took {[round(x, 3) for x in latencies]}s while {len(computations)} "
        "capabilities computations ran"
    )
    assert [response.status_code for response in responses] == [200] * RETRIES
    assert len({response.text for response in responses}) == 1


def _call_in_thread(page_id, results):
    def run():
        try:
            results[page_id if page_id not in results else f"{page_id}#2"] = cp.capabilities(
                x_rt_page_id=page_id, x_page_id=None,
            )
        except BaseException as error:  # surfaced by the assertions below
            results[f"error:{page_id}:{threading.get_ident()}"] = error

    thread = threading.Thread(target=run)
    thread.start()
    return thread


def test_concurrent_calls_for_one_page_share_one_computation(job_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    computations = []

    def heavy(page_id):
        computations.append(page_id)
        entered.set()
        assert release.wait(10), "test never released the computation"

    _scaffold(monkeypatch, heavy)
    results = {}
    first = _call_in_thread(PAGE_A, results)
    assert entered.wait(5)
    second = _call_in_thread(PAGE_A, results)
    time.sleep(0.3)  # the second caller is now waiting on the first computation
    assert second.is_alive(), "the second caller did not wait for the first computation"
    release.set()
    first.join(10)
    second.join(10)

    assert not [key for key in results if key.startswith("error:")], results
    assert computations == [PAGE_A]
    assert results[PAGE_A] == results[f"{PAGE_A}#2"]
    assert results[PAGE_A]["capabilities"][0]["recipeId"] == "fmt-a:master"


def test_different_pages_never_share_or_wait_on_each_other(job_path, monkeypatch):
    # Both computations must be inside `heavy` at the same moment to pass the
    # barrier: if page B waited on page A's computation, the barrier breaks.
    barrier = threading.Barrier(2, timeout=5)
    computations = []

    def heavy(page_id):
        computations.append(page_id)
        barrier.wait()

    _scaffold(monkeypatch, heavy)
    results = {}
    threads = [_call_in_thread(PAGE_A, results), _call_in_thread(PAGE_B, results)]
    for thread in threads:
        thread.join(10)

    assert not [key for key in results if key.startswith("error:")], results
    assert sorted(computations) == [PAGE_A, PAGE_B]
    assert results[PAGE_A]["capabilities"][0]["recipeId"] == "fmt-a:master"
    assert results[PAGE_B]["capabilities"][0]["recipeId"] == "fmt-b:master"

    # Cached now, still per page: a repeat call for either page computes nothing.
    assert cp.capabilities(x_rt_page_id=PAGE_B, x_page_id=None) == results[PAGE_B]
    assert cp.capabilities(x_rt_page_id=PAGE_A, x_page_id=None) == results[PAGE_A]
    assert sorted(computations) == [PAGE_A, PAGE_B]


def test_a_failed_computation_is_not_kept(job_path, monkeypatch):
    attempts = []

    def heavy(page_id):
        attempts.append(page_id)
        if len(attempts) == 1:
            raise HTTPException(status_code=503, detail="job store temporarily unavailable")

    _scaffold(monkeypatch, heavy)
    with pytest.raises(HTTPException) as failure:
        cp.capabilities(x_rt_page_id=PAGE_A, x_page_id=None)
    assert failure.value.status_code == 503
    assert cp._capabilities_cache == {}

    recovered = cp.capabilities(x_rt_page_id=PAGE_A, x_page_id=None)
    assert recovered["capabilities"][0]["recipeId"] == "fmt-a:master"
    assert attempts == [PAGE_A, PAGE_A]


def test_waiters_on_a_failing_computation_get_its_error_and_never_hang(job_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    computations = []

    def heavy(page_id):
        computations.append(page_id)
        entered.set()
        assert release.wait(10), "test never released the computation"
        raise HTTPException(status_code=503, detail="job store temporarily unavailable")

    _scaffold(monkeypatch, heavy)
    results = {}
    leader = _call_in_thread(PAGE_A, results)
    assert entered.wait(5)
    follower = _call_in_thread(PAGE_A, results)
    time.sleep(0.3)  # the follower is now waiting on the failing computation
    release.set()
    leader.join(10)
    follower.join(10)

    assert not leader.is_alive() and not follower.is_alive(), "a caller hung after the failure"
    errors = [value for key, value in results.items() if key.startswith("error:")]
    assert len(errors) == 2, results
    assert all(isinstance(error, HTTPException) and error.status_code == 503 for error in errors)
    assert computations == [PAGE_A]
    assert cp._capabilities_cache == {}


def test_a_page_with_a_sourced_binding_keeps_the_short_cache_time(job_path, monkeypatch):
    # Source manifests and page-library files are not in the cache key, so a
    # sourced page must not reuse an answer for the long TTL.
    sourced_engine = sorted(cp._SOURCED_ENGINES - cp._SLIDESHOW_ENGINES)[0]
    bindings = {
        PAGE_A: [],
        PAGE_B: [("owner", {"recipeId": "src:master", "engine": sourced_engine,
                            "recipeVersion": "v1", "recipeSpecHash": "h"})],
    }
    _scaffold(monkeypatch, lambda page_id: None)
    monkeypatch.setattr(cp, "list_registered_recipe_bindings", lambda page_id, *rest: bindings[page_id])
    monkeypatch.setattr(cp, "_capabilities_entries", lambda *args: ([], []))

    before = time.monotonic()
    cp.capabilities(x_rt_page_id=PAGE_A, x_page_id=None)
    cp.capabilities(x_rt_page_id=PAGE_B, x_page_id=None)
    expiry = {key[0]: value[0] - before for key, value in cp._capabilities_cache.items()}

    assert expiry[PAGE_A] > cp._SOURCED_CAPABILITIES_CACHE_TTL_SECONDS + 1
    assert expiry[PAGE_A] <= cp._CAPABILITIES_CACHE_TTL_SECONDS + 1
    assert expiry[PAGE_B] <= cp._SOURCED_CAPABILITIES_CACHE_TTL_SECONDS + 1


async def test_health_reads_the_budget_ledger_off_the_event_loop(monkeypatch):
    # The budget read can sit on a locked SQLite file (5 s busy timeout) or
    # decode the whole job store. The event loop must keep serving meanwhile:
    # only another task on the loop can release this reader in time.
    entered = threading.Event()
    release = threading.Event()
    released_by_loop = []

    def slow_budget():
        entered.set()
        released_by_loop.append(release.wait(2))
        return {"corrupt": False}

    monkeypatch.setattr(app_module, "generation_budget_status", slow_budget)
    monkeypatch.setattr(app_module, "_tool_status", (True, True))
    monkeypatch.setattr(app_module, "_tool_checked_at", time.monotonic())

    health = asyncio.create_task(app_module.health_check())
    assert await asyncio.to_thread(entered.wait, 5), "health never read the budget"
    release.set()
    result = await asyncio.wait_for(health, timeout=5)

    assert released_by_loop == [True], "the budget read blocked the event loop"
    assert result["generation_budget"] == {"corrupt": False}
    assert result["status"] == "ok"
