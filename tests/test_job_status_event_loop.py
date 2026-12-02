"""Status polling shares the read snapshot without blocking the event loop."""
import asyncio
import threading

import pytest
from fastapi import HTTPException

from routers import control_plane as cp
from services.json_store import atomic_save


@pytest.mark.asyncio
async def test_status_snapshot_decode_does_not_block_loop_and_refreshes(tmp_path, monkeypatch):
    path = tmp_path / 'jobs.json'
    job_id = cp.JOB_ID_PREFIX + 'a' * 16
    job = {'jobId': job_id, 'pageId': 'page-1', 'status': 'completed', 'progress': 100}
    atomic_save(path, {'jobs': {job_id: job}})
    monkeypatch.setattr(cp, '_jobs_path', lambda: path)
    monkeypatch.setattr(cp, '_jobs_snapshot', None)
    monkeypatch.setattr(cp, 'require_control_plane_bearer', lambda _: None)
    entered, release = threading.Event(), threading.Event()
    decode = cp._decode_jobs_snapshot

    def paused_decode(generation):
        entered.set()
        assert release.wait(5)
        return decode(generation)

    monkeypatch.setattr(cp, '_decode_jobs_snapshot', paused_decode)
    task = asyncio.create_task(cp.job_status(job_id, 'page-1', 'Bearer test'))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        assert not task.done()  # The loop is still able to run while decoding waits.
    finally:
        release.set()
    assert (await task)['status'] == 'completed'
    job['status'] = 'failed'
    cp._update_job(job_id, status='failed', error='test')
    assert (await cp.job_status(job_id, 'page-1', 'Bearer test'))['status'] == 'failed'
    with pytest.raises(HTTPException) as exc:
        await cp.job_status(job_id, 'page-2', 'Bearer test')
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_status_fails_closed_on_corrupt_snapshot(tmp_path, monkeypatch):
    path = tmp_path / 'jobs.json'
    path.write_text('{broken')
    monkeypatch.setattr(cp, '_jobs_path', lambda: path)
    monkeypatch.setattr(cp, '_jobs_snapshot', None)
    monkeypatch.setattr(cp, 'require_control_plane_bearer', lambda _: None)
    with pytest.raises(HTTPException) as exc:
        await cp.job_status(cp.JOB_ID_PREFIX + 'a' * 16, 'page-1', 'Bearer test')
    assert exc.value.status_code == 503


@pytest.mark.asyncio
async def test_status_recovery_does_not_block_loop(tmp_path, monkeypatch):
    path = tmp_path / 'jobs.json'
    job_id = cp.JOB_ID_PREFIX + 'b' * 16
    job = {'jobId': job_id, 'pageId': 'page-1', 'status': 'running',
           'sourceKind': 'generated', 'runtimeId': 'old-runtime'}
    atomic_save(path, {'jobs': {job_id: job}})
    monkeypatch.setattr(cp, '_jobs_path', lambda: path)
    monkeypatch.setattr(cp, '_jobs_snapshot', None)
    monkeypatch.setattr(cp, 'require_control_plane_bearer', lambda _: None)
    entered, release = threading.Event(), threading.Event()
    expire = cp._expire_status_job

    def paused_expire(*args):
        entered.set()
        assert release.wait(5)
        return expire(*args)

    monkeypatch.setattr(cp, '_expire_status_job', paused_expire)
    task = asyncio.create_task(cp.job_status(job_id, 'page-1', 'Bearer test'))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        assert not task.done()
    finally:
        release.set()
    assert (await task)['status'] == 'failed'
