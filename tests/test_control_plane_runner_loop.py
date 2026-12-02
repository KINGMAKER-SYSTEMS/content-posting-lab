"""Large job-store reads and writes must not stall the request event loop."""
import asyncio
import hashlib
import threading
from types import SimpleNamespace

import pytest

import routers.control_plane as cp
from tests.test_control_plane_source_imports import lab, _body, PAGE_ID, TOKEN


async def _assert_loop_responsive(task, entered, release):
    try:
        await asyncio.sleep(0.05)
        assert entered.is_set()
        assert not task.done(), "store operation ran on and blocked the event loop"
    finally:
        release.set()
    return await asyncio.wait_for(task, 3)


@pytest.mark.asyncio
@pytest.mark.parametrize("runner", [
    cp._run_dossier_generation,
    cp._run_dossier_source,
    cp._run_truck_master_recovery,
    cp._run_syzygy_slideshow,
    cp._run_page_source_import,
])
async def test_runner_job_store_read_does_not_block_loop(runner, monkeypatch, tmp_path):
    job_id = cp.JOB_ID_PREFIX + "a" * 16
    entered, release = threading.Event(), threading.Event()

    def load():
        entered.set()
        release.wait(2)
        return {"jobs": {job_id: {"status": "completed"}}}

    monkeypatch.setattr(cp, "_jobs_path", lambda: tmp_path / "jobs.json")
    monkeypatch.setattr(cp, "_load_jobs", load)
    await _assert_loop_responsive(asyncio.create_task(runner(job_id)), entered, release)


@pytest.mark.asyncio
async def test_source_master_active_job_scan_does_not_block_loop(monkeypatch, tmp_path):
    data = b"cached source"
    digest = hashlib.sha256(data).hexdigest()
    root = tmp_path / "_source_dna"
    root.mkdir()
    (root / f"{digest}.mp4").write_bytes(data)
    entered, release = threading.Event(), threading.Event()

    def load():
        entered.set()
        release.wait(2)
        return {"jobs": {}}

    monkeypatch.setattr(cp, "_generation_root", lambda: tmp_path)
    monkeypatch.setattr(cp, "_load_jobs", load)
    monkeypatch.setattr(cp, "source_dna_master_hashes", lambda: set())
    master = SimpleNamespace(sha256=digest, bytes=len(data))
    task = asyncio.create_task(cp._cached_source_master("page", master, "job"))
    assert await _assert_loop_responsive(task, entered, release) == root / f"{digest}.mp4"


@pytest.mark.asyncio
async def test_source_import_commit_does_not_block_loop(lab, monkeypatch):
    _, intent, revision, started = lab
    entered, release = threading.Event(), threading.Event()
    original = cp._load_jobs

    def load():
        entered.set()
        release.wait(2)
        return original()

    monkeypatch.setattr(cp, "_load_jobs", load)
    task = asyncio.create_task(cp.create_source_import(
        PAGE_ID, "content-bucket-control-plane", "source:intake:async:001",
        f"Bearer {TOKEN}", _body(intent, revision),
    ))
    result = await _assert_loop_responsive(task, entered, release)
    assert result["status"] == "queued"
    assert started == [result["jobId"]]


@pytest.mark.asyncio
async def test_cancelled_source_import_still_starts_committed_attempt(lab, monkeypatch):
    _, intent, revision, started = lab
    entered, release = threading.Event(), threading.Event()
    original = cp._load_jobs

    def load():
        entered.set()
        release.wait(2)
        return original()

    monkeypatch.setattr(cp, "_load_jobs", load)
    task = asyncio.create_task(cp.create_source_import(
        PAGE_ID, "content-bucket-control-plane", "source:intake:cancel:001",
        f"Bearer {TOKEN}", _body(intent, revision),
    ))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    for _ in range(100):
        if started:
            break
        await asyncio.sleep(0.01)
    assert len(started) == 1
    assert cp._get_job_or_404(started[0])["status"] == "queued"
