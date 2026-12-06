"""Source windows stay held while another runtime still owns the job."""
import asyncio
import subprocess
import sys
import pytest
import routers.control_plane as cp
from tests.test_control_plane_source_execution import (
    lab, _isolated_source_dna, _advertise_zero_reasons, offline_shipstream_manifest,
    PAGE_ID, TOKEN, headers, job_body, publication,
)


@pytest.mark.parametrize("door", ["status", "replay"])
@pytest.mark.asyncio
async def test_foreign_runtime_status_does_not_release_a_running_source_job(lab, monkeypatch, tmp_path, door):
    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-overlap-test'))
    assert response.status_code == 200
    job_id = response.json()['jobId']
    entered, release = asyncio.Event(), asyncio.Event()
    source = tmp_path / 'source.mp4'
    source.write_bytes(b'fixture')

    async def cached(*_):
        entered.set()
        await release.wait()
        return source

    async def encode(_source, destination, *_args, **_kwargs):
        from pathlib import Path
        Path(destination).write_bytes(b'fixture output')

    monkeypatch.setattr(cp, '_cached_source_master', cached)
    monkeypatch.setattr(cp, 'run_color_correct', encode)
    monkeypatch.setattr(cp, 'transforms_enabled', lambda *_: False)
    monkeypatch.setattr(cp, 'varies_clips', lambda *_: False)
    runner = asyncio.create_task(cp._run_dossier_source(job_id))
    await asyncio.wait_for(entered.wait(), 5)
    original = cp._load_jobs()['jobs'][job_id]
    planned = original['sourceCuts'][0]['slotId']
    recipe = cp._dossier_source_recipe(publication())
    try:
        monkeypatch.setattr(cp, '_GENERATION_RUNTIME_ID', 'another-runtime')
        if door == 'status':
            result = await cp.job_status(job_id, x_rt_page_id=PAGE_ID, authorization=f'Bearer {TOKEN}')
        else:
            replay = await asyncio.to_thread(client.post, '/api/control-plane/v1/jobs',
                json=job_body(1), headers=headers('source-overlap-test'))
            assert replay.status_code == 200
            result = replay.json()
        reserved, _ = cp._source_dna_cut_ledger(cp._load_jobs(), recipe, original['recipeVersion'])
        assert result['status'] == 'running'
        assert planned in reserved
        # A separate process cannot seize the exact same claim either.
        probe = await asyncio.to_thread(subprocess.run, [sys.executable, '-c',
            'from services.generation_recovery import runner_lock; import sys\n'
            'with runner_lock(sys.argv[1], sys.argv[2]) as acquired: print(int(acquired))',
            str(cp._jobs_path()), job_id], capture_output=True, text=True, check=True)
        assert probe.stdout.strip() == '0'

    finally:
        release.set()
        await runner
    completed = cp._load_jobs()['jobs'][job_id]
    assert completed['status'] == 'completed'
    assert len(completed['clips']) == 1
    reserved, _ = cp._source_dna_cut_ledger(cp._load_jobs(), recipe, original['recipeVersion'])
    assert planned in reserved, 'a delivered window stays reserved after completion'


@pytest.mark.asyncio
async def test_foreign_reader_fences_a_queued_runner_before_expiring_it(lab, monkeypatch):
    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-queued-overlap'))
    job_id = response.json()['jobId']
    monkeypatch.setattr(cp, '_GENERATION_RUNTIME_ID', 'another-runtime')
    status = await cp.job_status(job_id, x_rt_page_id=PAGE_ID, authorization=f'Bearer {TOKEN}')
    assert status['status'] == 'failed'
    calls = []
    async def unexpected(*_):
        calls.append(True)
        raise RuntimeError('fixture refused the cut')
    monkeypatch.setattr(cp, '_cached_source_master', unexpected)
    await cp._run_dossier_source(job_id)
    assert calls == [], 'a fenced job must never begin cutting'
    assert cp._load_jobs()['jobs'][job_id]['status'] == 'failed'


@pytest.mark.parametrize("door", ["status", "replay"])
@pytest.mark.parametrize("version", [None, True, "1", 2])
@pytest.mark.asyncio
async def test_legacy_foreign_source_without_a_claim_keeps_its_reservations(lab, monkeypatch, door, version):
    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-legacy-overlap'))
    job_id = response.json()['jobId']
    store = cp._load_jobs()
    job = store['jobs'][job_id]
    if version is None:
        job.pop('sourceClaimVersion')
    else:
        job['sourceClaimVersion'] = version
    job['status'] = 'running'
    planned = job['sourceCuts'][0]['slotId']
    cp.atomic_save(cp._jobs_path(), store)
    recipe = cp._dossier_source_recipe(publication())
    monkeypatch.setattr(cp, '_GENERATION_RUNTIME_ID', 'another-runtime')
    if door == 'status':
        result = await cp.job_status(job_id, x_rt_page_id=PAGE_ID, authorization=f'Bearer {TOKEN}')
    else:
        replay = await asyncio.to_thread(client.post, '/api/control-plane/v1/jobs',
            json=job_body(1), headers=headers('source-legacy-overlap'))
        assert replay.status_code == 200
        result = replay.json()
    reserved, _ = cp._source_dna_cut_ledger(cp._load_jobs(), recipe, job['recipeVersion'])
    assert result['status'] == 'running'
    assert planned in reserved


@pytest.mark.asyncio
async def test_cancelled_late_completion_cannot_revive_a_reassigned_window(lab, monkeypatch, tmp_path):
    import threading
    from pathlib import Path
    from services.control_plane_sources import SourceCut

    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-late-old'))
    old_id = response.json()['jobId']
    original = cp._load_jobs()['jobs'][old_id]
    cut = original['sourceCuts'][0]
    recipe = cp._dossier_source_recipe(publication())
    source = tmp_path / 'source.mp4'
    source.write_bytes(b'fixture')
    async def cached(*_):
        return source
    async def encode(_source, destination, *_args, **_kwargs):
        Path(destination).write_bytes(b'fixture output')
    monkeypatch.setattr(cp, '_cached_source_master', cached)
    monkeypatch.setattr(cp, 'run_color_correct', encode)
    monkeypatch.setattr(cp, 'transforms_enabled', lambda *_: False)
    monkeypatch.setattr(cp, 'varies_clips', lambda *_: False)
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    persist = cp._update_source_job
    def blocked(job_id, **fields):
        if job_id == old_id and fields.get('status') == 'completed':
            entered.set()
            if not release.wait(10):
                raise RuntimeError('test barrier timed out')
            try:
                return persist(job_id, **fields)
            finally:
                finished.set()
        return persist(job_id, **fields)
    monkeypatch.setattr(cp, '_update_source_job', blocked)
    # Model a persistence thread already orphaned by a pre-drain runtime;
    # the conditional store update remains a second fence.
    async def undrained(target, **fields):
        return await asyncio.to_thread(cp._update_source_job, target, **fields)
    monkeypatch.setattr(cp, '_settle_source_update', undrained)
    runner = asyncio.create_task(cp._run_dossier_source(old_id))
    try:
        assert await asyncio.to_thread(entered.wait, 5), 'completion reached the durable write'
        runner.cancel()
        runner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await runner
        monkeypatch.setattr(cp, '_GENERATION_RUNTIME_ID', 'another-runtime')
        status = await cp.job_status(old_id, x_rt_page_id=PAGE_ID, authorization=f'Bearer {TOKEN}')
        assert status['status'] == 'failed'
        reserved, _ = cp._source_dna_cut_ledger(cp._load_jobs(), recipe, original['recipeVersion'])
        assert cut['slotId'] not in reserved
        # Force the actual create door to choose that now-free, valid old
        # window, demonstrating that an intervening job can own it.
        def select_old(recipe, quantity, served, *_args, **_kwargs):
            assert quantity == 1 and cut['slotId'] not in served
            master = next(m for m in recipe.masters if m.sha256 == cut['masterSha256'])
            return [SourceCut(master, cut['startMs'], cut['durationMs'], fixed_length=True)]
        monkeypatch.setattr(cp, 'plan_source_cuts', select_old)
        new = await asyncio.to_thread(client.post, '/api/control-plane/v1/jobs',
            json=job_body(1), headers=headers('source-late-new'))
        assert new.status_code == 200
        new_id = new.json()['jobId']
        assert cp._load_jobs()['jobs'][new_id]['sourceCuts'][0]['slotId'] == cut['slotId']
    finally:
        release.set()
        assert await asyncio.to_thread(finished.wait, 5), 'the detached write settled'
    final = cp._load_jobs()['jobs'][old_id]
    assert final['status'] == 'failed', 'a late completion cannot revive the old job'
    assert final['clips'] == [], 'the old output was never made servable'


@pytest.mark.parametrize('stage', ['initial', 'progress'])
@pytest.mark.asyncio
async def test_cancelled_late_source_updates_cannot_revive_failed_job(lab, monkeypatch, tmp_path, stage):
    import threading
    from pathlib import Path

    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-late-' + stage))
    job_id = response.json()['jobId']
    source = tmp_path / 'source.mp4'
    source.write_bytes(b'fixture')
    async def cached(*_):
        return source
    async def encode(_source, destination, *_args, **_kwargs):
        Path(destination).write_bytes(b'fixture output')
    monkeypatch.setattr(cp, '_cached_source_master', cached)
    monkeypatch.setattr(cp, 'run_color_correct', encode)
    monkeypatch.setattr(cp, 'transforms_enabled', lambda *_: False)
    monkeypatch.setattr(cp, 'varies_clips', lambda *_: False)
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    persist = cp._update_source_job
    def blocked(target, **fields):
        is_initial = fields.get('status') == 'running'
        is_progress = 'progress' in fields and 'status' not in fields
        if target == job_id and ((stage == 'initial' and is_initial) or (stage == 'progress' and is_progress)):
            entered.set()
            if not release.wait(10):
                raise RuntimeError('test barrier timed out')
            try:
                return persist(target, **fields)
            finally:
                finished.set()
        return persist(target, **fields)
    monkeypatch.setattr(cp, '_update_source_job', blocked)
    async def undrained(target, **fields):
        return await asyncio.to_thread(cp._update_source_job, target, **fields)
    monkeypatch.setattr(cp, '_settle_source_update', undrained)
    runner = asyncio.create_task(cp._run_dossier_source(job_id))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        runner.cancel()
        runner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await runner
        monkeypatch.setattr(cp, '_GENERATION_RUNTIME_ID', 'another-runtime')
        status = await cp.job_status(job_id, x_rt_page_id=PAGE_ID, authorization=f'Bearer {TOKEN}')
        assert status['status'] == 'failed'
    finally:
        release.set()
        assert await asyncio.to_thread(finished.wait, 5)
    assert cp._load_jobs()['jobs'][job_id]['status'] == 'failed'


@pytest.mark.asyncio
async def test_source_setup_failure_handler_cannot_erase_completed_claim(lab):
    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-late-setup'))
    job_id = response.json()['jobId']
    async def raced(_job_id):
        cp._update_job(job_id, status='completed', clips=[{'proof': 'delivered'}])
        raise RuntimeError('late setup failure')
    await cp._guarded_job_runner(raced, job_id, 'source_setup_failed')
    job = cp._load_jobs()['jobs'][job_id]
    assert job['status'] == 'completed'
    assert job['clips'] == [{'proof': 'delivered'}]


@pytest.mark.asyncio
async def test_late_completion_wins_before_foreign_expiry_write(lab, monkeypatch):
    import threading

    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-expiry-race'))
    job_id = response.json()['jobId']
    original = cp._load_jobs()['jobs'][job_id]
    cut = original['sourceCuts'][0]['slotId']
    recipe = cp._dossier_source_recipe(publication())
    monkeypatch.setattr(cp, '_GENERATION_RUNTIME_ID', 'another-runtime')
    read, release = threading.Event(), threading.Event()
    real_get = cp._get_job_or_404
    calls = 0
    def gated(target):
        nonlocal calls
        result = real_get(target)
        calls += 1
        # job_status reads its row from the read-only snapshot, so the
        # expiry's locked re-read is the first full-store read.
        if calls == 1:
            read.set()
            if not release.wait(10):
                raise RuntimeError('test barrier timed out')
        return result
    monkeypatch.setattr(cp, '_get_job_or_404', gated)
    def query():
        return asyncio.run(cp.job_status(job_id, x_rt_page_id=PAGE_ID, authorization=f'Bearer {TOKEN}'))
    task = asyncio.create_task(asyncio.to_thread(query))
    try:
        assert await asyncio.to_thread(read.wait, 5), 'expiry read the active state'
        cp._update_source_job(job_id, status='completed', clips=[{'proof': 'delivered'}])
    finally:
        release.set()
    result = await task
    assert result['status'] == 'completed'
    final = cp._load_jobs()['jobs'][job_id]
    assert final['status'] == 'completed'
    reserved, _ = cp._source_dna_cut_ledger(cp._load_jobs(), recipe, original['recipeVersion'])
    assert cut in reserved, 'the delivered window remains reserved'


@pytest.mark.asyncio
async def test_setup_failure_does_not_fail_another_live_source_runner(lab):
    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-setup-claim'))
    job_id = response.json()['jobId']
    cp._update_job(job_id, status='running')
    async def failed_setup(_):
        raise RuntimeError('fixture setup failure')
    with cp.runner_lock(cp._jobs_path(), job_id) as acquired:
        assert acquired
        await cp._guarded_job_runner(failed_setup, job_id, 'source_setup_failed')
        assert cp._load_jobs()['jobs'][job_id]['status'] == 'running'


@pytest.mark.asyncio
async def test_cancelled_setup_failure_keeps_claim_until_write_settles(lab, monkeypatch):
    import threading

    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-fallback-cancel'))
    job_id = response.json()['jobId']
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    persist = cp._update_source_job
    def blocked(target, **fields):
        entered.set()
        if not release.wait(10):
            raise RuntimeError('test barrier timed out')
        try:
            return persist(target, **fields)
        finally:
            finished.set()
    monkeypatch.setattr(cp, '_update_source_job', blocked)
    async def failed_setup(_):
        raise RuntimeError('fixture setup failure')
    task = asyncio.create_task(cp._guarded_job_runner(failed_setup, job_id, 'source_setup_failed'))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        with cp.runner_lock(cp._jobs_path(), job_id) as acquired:
            assert not acquired, 'the failure write still owns the source claim'
        assert not task.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished.is_set()
    assert cp._load_jobs()['jobs'][job_id]['status'] == 'failed'
    with cp.runner_lock(cp._jobs_path(), job_id) as acquired:
        assert acquired, 'the claim is released once the write settles'


@pytest.mark.parametrize('stage,cancel_inner', [('initial', False), ('progress', False), ('completion', False), ('completion', True)])
@pytest.mark.asyncio
async def test_source_runner_holds_claim_until_cancelled_write_settles(lab, monkeypatch, tmp_path, stage, cancel_inner):
    import threading
    from pathlib import Path

    client, _, _ = lab
    key = 'source-drain-' + stage
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers(key))
    job_id = response.json()['jobId']
    original = cp._load_jobs()['jobs'][job_id]
    cut = original['sourceCuts'][0]['slotId']
    recipe = cp._dossier_source_recipe(publication())
    source = tmp_path / 'source.mp4'
    source.write_bytes(b'fixture')
    async def cached(*_):
        return source
    async def encode(_source, destination, *_args, **_kwargs):
        Path(destination).write_bytes(b'fixture output')
    monkeypatch.setattr(cp, '_cached_source_master', cached)
    monkeypatch.setattr(cp, 'run_color_correct', encode)
    monkeypatch.setattr(cp, 'transforms_enabled', lambda *_: False)
    monkeypatch.setattr(cp, 'varies_clips', lambda *_: False)
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    persist = cp._update_source_job
    def blocked(target, **fields):
        hit = ((stage == 'initial' and fields.get('status') == 'running')
               or (stage == 'progress' and 'progress' in fields and 'status' not in fields)
               or (stage == 'completion' and fields.get('status') == 'completed'))
        if target == job_id and hit:
            entered.set()
            if not release.wait(10):
                raise RuntimeError('test barrier timed out')
            try:
                return persist(target, **fields)
            finally:
                finished.set()
        return persist(target, **fields)
    monkeypatch.setattr(cp, '_update_source_job', blocked)
    runner = asyncio.create_task(cp._run_dossier_source(job_id))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        runner.cancel()
        if cancel_inner:
            # Shutdown cancels every Task, including a nested to_thread Task.
            for task in asyncio.all_tasks():
                if task is not runner and task is not asyncio.current_task() and getattr(task.get_coro(), '__qualname__', '') == 'to_thread':
                    task.cancel()
        await asyncio.sleep(0)
        runner.cancel()
        await asyncio.sleep(0)
        assert not runner.done(), 'the claim stays held until the persistence thread settles'
        monkeypatch.setattr(cp, '_GENERATION_RUNTIME_ID', 'another-runtime')
        status = await cp.job_status(job_id, x_rt_page_id=PAGE_ID, authorization=f'Bearer {TOKEN}')
        replay = await asyncio.to_thread(client.post, '/api/control-plane/v1/jobs',
            json=job_body(1), headers=headers(key))
        assert status['status'] in {'queued', 'running'}
        assert replay.json()['status'] == status['status']
        reserved, _ = cp._source_dna_cut_ledger(cp._load_jobs(), recipe, original['recipeVersion'])
        assert cut in reserved
        new = await asyncio.to_thread(client.post, '/api/control-plane/v1/jobs',
            json=job_body(1), headers=headers(key + '-new'))
        assert new.status_code == 200
        assert cp._load_jobs()['jobs'][new.json()['jobId']]['sourceCuts'][0]['slotId'] != cut
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await runner
    assert finished.is_set()
    final = cp._load_jobs()['jobs'][job_id]
    if stage == 'completion':
        assert final['status'] == 'completed'
        reserved, _ = cp._source_dna_cut_ledger(cp._load_jobs(), recipe, original['recipeVersion'])
        assert cut in reserved
    elif stage == 'progress':
        assert final['status'] == 'failed'
    else:
        assert (await cp.job_status(job_id, x_rt_page_id=PAGE_ID, authorization=f'Bearer {TOKEN}'))['status'] == 'failed'


@pytest.mark.parametrize("setup_error", ["source_setup_failed", "generation_setup_failed"])
@pytest.mark.asyncio
async def test_runner_404_with_side_effect_is_not_replayed(lab, monkeypatch, tmp_path, setup_error):
    from fastapi import HTTPException
    from services import control_plane_job_store as store

    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers(setup_error))
    assert response.status_code == 200
    job_id = response.json()['jobId']
    monkeypatch.setattr(store, '_SETUP_RETRY_DELAY_SECONDS', 0)
    effects = tmp_path / 'runner-effects'

    async def runner(target):
        with effects.open('a') as handle:
            handle.write(f"{target}\n")
        raise HTTPException(status_code=404, detail='job not found')

    await cp._guarded_job_runner(runner, job_id, setup_error)
    assert effects.read_text().splitlines() == [job_id]
    row = cp._load_jobs()['jobs'][job_id]
    assert row['status'] == 'failed'
    assert row['error'] == f'{setup_error}:404: job not found'


@pytest.mark.asyncio
async def test_source_lookup_retries_under_the_same_runner_claim(lab, monkeypatch):
    from fastapi import HTTPException
    from services import control_plane_job_store as store

    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-404-retry'))
    assert response.status_code == 200
    job_id = response.json()['jobId']
    monkeypatch.setattr(store, '_SETUP_RETRY_DELAY_SECONDS', 0)
    lookup = store._get_job_or_404
    claim_observations = []
    executions = []

    def flaky(target):
        with cp.runner_lock(cp._jobs_path(), target) as acquired:
            claim_observations.append(acquired)
        if len(claim_observations) == 2:
            raise HTTPException(status_code=404, detail='job not found')
        return lookup(target)

    async def finish(target):
        executions.append(target)
        await cp._settle_source_update(target, status='completed', clips=[{'proof': 'delivered'}])

    monkeypatch.setattr(store, '_get_job_or_404', flaky)
    monkeypatch.setattr(cp, '_run_owned_dossier_source', finish)
    await cp._guarded_job_runner(cp._run_dossier_source, job_id, 'source_setup_failed')
    assert claim_observations == [True, False, False]
    assert executions == [job_id]
    assert cp._load_jobs()['jobs'][job_id]['status'] == 'completed'


@pytest.mark.asyncio
async def test_source_lookup_missing_twice_fails_the_job_with_the_named_error(lab, monkeypatch):
    from fastapi import HTTPException
    from services import control_plane_job_store as store

    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-404-twice'))
    assert response.status_code == 200
    job_id = response.json()['jobId']
    monkeypatch.setattr(store, '_SETUP_RETRY_DELAY_SECONDS', 0)
    calls = []

    def lost(target):
        calls.append(target)
        raise HTTPException(status_code=404, detail='job not found')

    monkeypatch.setattr(store, '_get_job_or_404', lost)
    await cp._guarded_job_runner(cp._run_dossier_source, job_id, 'source_setup_failed')
    assert calls == [job_id, job_id]
    job = cp._load_jobs()['jobs'][job_id]
    assert job['status'] == 'failed'
    assert job['error'] == 'source_setup_failed:404: job not found'


@pytest.mark.parametrize("terminal", ["completed", "failed"])
@pytest.mark.asyncio
async def test_source_lookup_does_not_retry_for_a_terminal_job(lab, monkeypatch, terminal):
    from fastapi import HTTPException
    from services import control_plane_job_store as store

    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-404-terminal'))
    assert response.status_code == 200
    job_id = response.json()['jobId']
    cp._update_job(job_id, status=terminal, clips=[{'proof': 'unchanged'}], error='fixture')
    saved = cp._load_jobs()['jobs'][job_id]
    monkeypatch.setattr(store, '_SETUP_RETRY_DELAY_SECONDS', 0)
    calls = []

    def lost(target):
        calls.append(target)
        raise HTTPException(status_code=404, detail='job not found')

    monkeypatch.setattr(store, '_get_job_or_404', lost)
    await cp._guarded_job_runner(cp._run_dossier_source, job_id, 'source_setup_failed')
    assert calls == [job_id]
    assert cp._load_jobs()['jobs'][job_id] == saved


def test_job_lookup_rereads_behind_the_store_lock_before_answering_404(lab, monkeypatch):
    from services import control_plane_job_store as store

    client, _, _ = lab
    response = client.post('/api/control-plane/v1/jobs', json=job_body(1), headers=headers('source-404-reread'))
    job_id = response.json()['jobId']
    real = store._load_jobs
    reads = []

    def racy():
        reads.append(1)
        data = real()
        if len(reads) == 1:
            return {**data, 'jobs': {}}
        return data

    monkeypatch.setattr(store, '_load_jobs', racy)
    assert store._get_job_or_404(job_id)['jobId'] == job_id
    assert len(reads) == 2
