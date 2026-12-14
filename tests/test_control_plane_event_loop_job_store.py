"""Job status/creation must not decode or lock the job store on the event loop."""

import asyncio
import threading

import pytest

import routers.control_plane as cp
from tests.test_control_plane_jobs import HEADERS, PAGE_ID, _store_status_job, lab  # noqa: F401
from tests import test_control_plane_dossier_execution as dossier_tests
from tests import test_control_plane_source_imports as source_import_tests
from tests import test_control_plane_slideshow_execution as slideshow_tests

# Captured before any fixture replaces the starters with recorders.
_START_SLIDESHOW = cp._start_syzygy_slideshow
_START_TRUCK_RECOVERY = cp._start_truck_master_recovery


def _loop_thread_guard(monkeypatch, names):
    """Fail if any of the named store readers is entered on the event-loop thread."""
    offenders = []

    def wrap(name):
        original = getattr(cp, name)

        def guarded(*args, **kwargs):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass  # worker thread: no running loop
            else:
                offenders.append(name)
            return original(*args, **kwargs)

        monkeypatch.setattr(cp, name, guarded)

    for name in names:
        wrap(name)
    return offenders


def test_status_decodes_job_store_off_the_event_loop(lab, monkeypatch):
    client, _, _, _ = lab
    job_id = _store_status_job("running")
    offenders = _loop_thread_guard(
        monkeypatch, ["_load_jobs", "_get_job_or_404", "_read_jobs_snapshot_object"],
    )

    response = client.get(f"/api/control-plane/v1/jobs/{job_id}", headers=HEADERS)

    assert response.status_code == 200
    assert response.json()["jobId"] == job_id
    assert offenders == []


def test_status_unknown_job_is_404(lab):
    client, _, _, _ = lab
    response = client.get(
        "/api/control-plane/v1/jobs/" + cp.JOB_ID_PREFIX + "0" * 16, headers=HEADERS,
    )
    assert response.status_code == 404


def test_status_undecodable_store_is_503(lab, monkeypatch):
    client, _, _, _ = lab
    job_id = _store_status_job("running")

    def broken():
        raise cp._JobsDecodeFailed("boom")

    monkeypatch.setattr(cp, "_read_jobs_snapshot_object", broken)
    response = client.get(f"/api/control-plane/v1/jobs/{job_id}", headers=HEADERS)
    assert response.status_code == 503


def test_async_job_lookup_runs_in_a_worker_thread(lab):
    job_id = _store_status_job("running")
    seen = {}
    original = cp._get_job_or_404

    def spy(job):
        seen["thread"] = threading.current_thread()
        return original(job)

    cp._get_job_or_404, restore = spy, original
    try:
        row = asyncio.run(cp._get_job_or_404_async(job_id))
    finally:
        cp._get_job_or_404 = restore
    assert row["jobId"] == job_id
    assert seen["thread"] is not threading.main_thread()


def test_cancelled_create_still_launches_the_persisted_jobs_runner():
    """A request cancelled mid-transaction must not strand the queued job."""
    entered = threading.Event()
    release = threading.Event()
    launched = []

    def transaction():
        entered.set()
        release.wait(5)
        return None, ("cpl-0123456789abcdef", "queued")

    async def scenario():
        task = asyncio.create_task(
            cp._settle_transaction_then_launch(transaction, launched.append),
        )
        while not entered.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.sleep(0.05)
        assert not task.done()  # still settling the persisting thread
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert launched == [(None, ("cpl-0123456789abcdef", "queued"))]


def test_failed_create_transaction_launches_nothing():
    launched = []

    def transaction():
        raise RuntimeError("save failed")

    with pytest.raises(RuntimeError):
        asyncio.run(cp._settle_transaction_then_launch(transaction, launched.append))
    assert launched == []


def test_create_transaction_returns_result_after_launch():
    launched = []
    result = asyncio.run(cp._settle_transaction_then_launch(
        lambda: ({"replay": True}, None), launched.append,
    ))
    assert result == ({"replay": True}, None)
    assert launched == [result]


def test_slideshow_create_launch_never_reads_the_store_on_the_event_loop(
    monkeypatch, tmp_path,
):
    """The launch handoff gets the saved attempt from the worker transaction."""
    monkeypatch.setenv("CONTENT_LAB_ADVERTISE_ZERO_REASONS", "1")
    client, _, _, _, payload = slideshow_tests.lab.__wrapped__(monkeypatch, tmp_path)
    monkeypatch.setattr(cp, "_start_syzygy_slideshow", _START_SLIDESHOW)
    runs = []

    async def record_run(job_id, attempt, runtime):
        runs.append((job_id, attempt, runtime))

    monkeypatch.setattr(cp, "_run_syzygy_slideshow", record_run)
    offenders = _loop_thread_guard(monkeypatch, ["_load_jobs", "_get_job_or_404"])

    response = client.post(
        "/api/control-plane/v1/jobs", json=slideshow_tests.job_body(1, payload),
        headers=slideshow_tests.headers("slideshow-loop-launch-0001"),
    )

    assert response.status_code == 200, response.text
    job_id = response.json()["jobId"]
    assert offenders == []
    stored = cp._load_jobs()["jobs"][job_id]
    assert runs == [(job_id, stored["slideshowAttemptId"], cp._GENERATION_RUNTIME_ID)]


def test_truck_recovery_launch_uses_the_given_attempt_without_a_lookup(monkeypatch):
    runs = []

    async def record_run(job_id, attempt, runtime):
        runs.append((job_id, attempt, runtime))

    def forbidden(_job_id):
        raise AssertionError("launch must not decode the job store")

    monkeypatch.setattr(cp, "_run_truck_master_recovery", record_run)
    monkeypatch.setattr(cp, "_get_job_or_404", forbidden)
    job_id = cp.JOB_ID_PREFIX + "1" * 16

    async def scenario():
        _START_TRUCK_RECOVERY(job_id, "attempt-from-transaction")
        await cp._truck_recovery_tasks[job_id]

    asyncio.run(scenario())
    assert runs == [(job_id, "attempt-from-transaction", cp._GENERATION_RUNTIME_ID)]


# ---------------------------------------------------------------------------
# Clip claims and source imports: every job-store lock, decode and fsync runs
# in a worker thread, never on the event-loop thread.
# ---------------------------------------------------------------------------


def _store_thread_guard(monkeypatch, module, names):
    """Fail if any named store callable is entered on the event-loop thread."""
    offenders = []

    def wrap(name):
        original = getattr(module, name)

        def guarded(*args, **kwargs):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass  # worker thread: no running loop
            else:
                offenders.append(name)
            return original(*args, **kwargs)

        monkeypatch.setattr(module, name, guarded)

    for name in names:
        wrap(name)
    return offenders


def test_source_import_create_never_touches_the_store_on_the_event_loop(monkeypatch, tmp_path):
    client, intent, revision, started = source_import_tests.lab.__wrapped__(monkeypatch, tmp_path)
    offenders = _store_thread_guard(monkeypatch, cp, ["_load_jobs", "_get_job_or_404"])

    response = client.post(
        "/api/control-plane/v1/source-imports",
        headers=source_import_tests.HEADERS,
        json=source_import_tests._body(intent, revision),
    )

    assert response.status_code == 200, response.text
    job_id = response.json()["jobId"]
    assert started == [job_id]
    assert offenders == []


async def test_dossier_clip_claim_never_touches_the_store_on_the_event_loop(
    monkeypatch, tmp_path,
):
    """The runner's per-clip claim locks, decodes and fsyncs the store."""
    client, _, _ = dossier_tests.lab.__wrapped__(monkeypatch, tmp_path)
    monkeypatch.setattr(cp, "generate_one", dossier_tests.fake_generate_one)
    monkeypatch.setattr(cp, "run_color_correct", dossier_tests.fake_color_correct)
    monkeypatch.setattr(cp, "_thumbnail_manifest", dossier_tests.fake_thumbnail)
    monkeypatch.setattr(cp, "_is_exact_16x9_video", lambda _: False)
    offenders = _store_thread_guard(
        monkeypatch, cp, ["_load_jobs", "_save_jobs", "_get_job_or_404"],
    )

    created = client.post(
        "/api/control-plane/v1/jobs", json=dossier_tests.job_body(quantity=1),
        headers=dossier_tests.HEADERS,
    )
    job_id = created.json()["jobId"]
    await cp._run_dossier_generation(job_id)

    # The test's own read must not trip the guard: read in a worker thread.
    stored = (await asyncio.to_thread(cp._load_jobs))["jobs"][job_id]
    assert stored["status"] == "completed", stored.get("error")
    assert len(stored["clips"]) == 5
    assert offenders == []


async def test_slideshow_clip_claim_never_touches_the_store_on_the_event_loop(
    monkeypatch, tmp_path,
):
    """The slideshow runner's per-clip claim locks, decodes and fsyncs the store."""
    client, _, _, library, payload = slideshow_tests.lab.__wrapped__(monkeypatch, tmp_path)
    slideshow_tests._fake_syzygy_boundary(monkeypatch, library)
    offenders = _store_thread_guard(
        monkeypatch, cp, ["_load_jobs", "_save_jobs", "_get_job_or_404"],
    )

    created = client.post(
        "/api/control-plane/v1/jobs", json=slideshow_tests.job_body(2, payload),
        headers=slideshow_tests.headers("slideshow-loop-thread-0001"),
    )
    job_id = created.json()["jobId"]
    await cp._run_syzygy_slideshow(job_id)

    # The test's own read must not trip the guard: read in a worker thread.
    stored = (await asyncio.to_thread(cp._load_jobs))["jobs"][job_id]
    assert stored["status"] == "completed", stored.get("error")
    assert len(stored["clips"]) == 2
    assert offenders == []
