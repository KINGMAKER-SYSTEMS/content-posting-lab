"""Round 2: saved-state recovery, neutral legacy finals, tools and the off switch."""
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from services import post_render as render, post_render_jobs as jobs
from routers import post_renders as routes
from tests.test_good_boy_crop import CROP, CLIENT, PAGES, crop_request, crop_submission
from tests.test_post_render import NOW
from tests.test_post_render_jobs import submission, fake_render

FLAG = 'CONTENT_LAB_GOOD_BOY_CROP_ENABLED'


@pytest.fixture(autouse=True)
def enable_crop(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


def legacy_submission():
    body = crop_submission(crop=dict(CROP, zoom=1)).model_dump(by_alias=True)
    body['request'].pop('crop')
    slot = json.loads(body['slot_payload_json'])
    slot.pop('crop')
    body['slot_payload_json'] = json.dumps(slot)
    body['request']['slot_payload_sha256'] = render.sha256(body['slot_payload_json'].encode())
    return jobs.RenderJobSubmission.model_validate(body)


@pytest.mark.parametrize('bad', [{'zoom': 4}, [], 'broken', {'zoom': 2, 'focusX': 0.5}])
def test_corrupt_crop_backfill_skips_logs_and_continues(tmp_path, caplog, bad):
    store = jobs.PostRenderJobs(tmp_path / 'jobs', clock_ms=lambda: NOW)
    first = store.enqueue(submission(slot_id='slot:bad'), 'bad-legacy-key')
    second = store.enqueue(submission(slot_id='slot:good'), 'good-legacy-key')
    for job, crop in ((first, bad), (second, CROP)):
        saved = json.loads(store._row(job['id'])['submission_json'])
        saved['request'].update(page_id=PAGES[0], crop=crop)
        with store._db() as db:
            db.execute('UPDATE jobs SET submission_json=? WHERE id=?', (json.dumps(saved), job['id']))
    reopened = jobs.PostRenderJobs(store.root)
    assert reopened._row(first['id'])['crop_json'] is None
    assert json.loads(reopened._row(second['id'])['crop_json']) == CROP
    assert 'crop backfill skipped invalid' in caplog.text
    assert first['id'] in caplog.text
    # Preserve the original broken record for diagnosis, never rewrite it.
    assert json.loads(reopened._row(first['id'])['submission_json'])['request']['crop'] == bad
    assert jobs.PostRenderJobs(store.root)._row(first['id'])['crop_json'] is None


def test_neutral_legacy_final_remains_available_for_neutral_target(tmp_path, monkeypatch):
    store = jobs.PostRenderJobs(tmp_path / 'jobs', renderer=fake_render,
        clock_ms=lambda: NOW, fetcher=lambda req, path: path.write_bytes(b'source'))
    # Seed a pre-switch durable row without passing today's enqueue rules.
    queued = store.enqueue(submission(), 'legacy-neutral-key')
    legacy = legacy_submission()
    raw = jobs.submission_json(legacy)
    with store._db() as db:
        db.execute('UPDATE jobs SET submission_json=?,request_hash=?,slot_hash=?,crop_page_id=? WHERE id=?',
            (raw, render.sha256(raw.encode()), legacy.request.slot_payload_sha256, PAGES[0], queued['id']))
    monkeypatch.setattr(store, 'save_crop_image', lambda *a, **k: None)
    assert store.run_one()
    assert store.status(queued['id'])['state'] == 'succeeded'
    final = store.artifact(queued['id'], 'final').read_bytes()
    reopened = jobs.PostRenderJobs(store.root, clock_ms=lambda: NOW)
    reopened.set_crop_target(PAGES[0], render.PageCrop(**dict(CROP, zoom=1, page_revision=9)))
    assert reopened.status(queued['id'])['state'] == 'succeeded'
    assert reopened.artifact(queued['id'], 'final').read_bytes() == final
    reopened.set_crop_target(PAGES[0], render.PageCrop(**dict(CROP, page_revision=10)))
    assert reopened.status(queued['id'])['state'] == 'kept_aside'
    with pytest.raises(jobs.RenderJobError, match='crop_out_of_date'):
        reopened.artifact(queued['id'], 'final')


def test_still_uses_render_tools_binary(tmp_path, monkeypatch):
    tools = render.RenderTools(ffmpeg='/lane-tools/ffmpeg')
    monkeypatch.setattr(jobs, 'RenderTools', lambda: tools)
    seen = []
    def run(args, actual_tools, *, output_file, **kwargs):
        seen.append((args[0], actual_tools))
        Image.new('RGB', (400, 720), 'red').save(output_file)
    monkeypatch.setattr(jobs, '_run', run)
    source = tmp_path / 'source.mp4'
    source.write_bytes(b'source')
    store = jobs.PostRenderJobs(tmp_path / 'jobs')
    store.save_crop_image(source, crop_request(source_sha256=render.sha256(source.read_bytes())), accepted_order=1)
    assert seen == [(tools.ffmpeg, tools)]
    assert store.crop_image(CLIENT, PAGES[0]).is_file()


@pytest.mark.parametrize('value', [None, '', '0', 'false', 'true', 'on'])
def test_crop_off_preserves_old_callers_and_blocks_opt_in(tmp_path, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(FLAG)
    else:
        monkeypatch.setenv(FLAG, value)
    store = jobs.PostRenderJobs(tmp_path / 'jobs', clock_ms=lambda: NOW)
    assert store.enqueue(legacy_submission(), 'legacy-off-key')['state'] == 'queued'
    with pytest.raises(jobs.RenderJobError, match='crop_disabled'):
        store.enqueue(crop_submission(), 'crop-off-key')
    with pytest.raises(jobs.RenderJobError, match='crop_disabled'):
        store.set_crop_target(PAGES[0], render.PageCrop(**CROP))
    with pytest.raises(render.PostRenderError, match='disabled'):
        render._render_post_single(Path('/missing/source'), tmp_path / 'out', crop_request(),
            allow_pool_supplied_without_provenance=True)
    # Disabled still generation must not even read a source file.
    store.save_crop_image(Path('/missing/source'), crop_request(), accepted_order=1)
    assert not (store.root / 'crop-images-v2').exists()
    monkeypatch.setattr(routes, 'service', lambda: store)
    monkeypatch.setenv('CONTROL_PLANE_TOKEN', 'machine')
    monkeypatch.setenv('CONTENT_LAB_CROP_IDENTITIES', json.dumps([
        {'token': 'principal', 'client_id': CLIENT, 'page_ids': list(PAGES)}]))
    app = FastAPI()
    app.include_router(routes.router, prefix='/api/control-plane')
    client = TestClient(app)
    headers = {'Authorization': 'Bearer machine', 'X-RT-Page-Id': PAGES[0], 'X-RT-Crop-Token': 'principal'}
    url = f'/api/control-plane/v1/clients/{CLIENT}/pages/{PAGES[0]}'
    assert client.get(url + '/crop-image', headers=headers).status_code == 503
    assert client.put(url + '/crop-target', headers=headers, json=CROP).status_code == 503


def test_old_caller_job_is_fenced_when_gate_opens_without_restart(tmp_path, monkeypatch):
    store = jobs.PostRenderJobs(tmp_path / 'jobs', clock_ms=lambda: NOW)
    with monkeypatch.context() as m:
        m.delenv(FLAG)
        queued = store.enqueue(legacy_submission(), 'legacy-before-enable')
    store.set_crop_target(PAGES[0], render.PageCrop(**dict(CROP, zoom=1)))
    assert store.status(queued['id'])['crop_current'] is True
    store.set_crop_target(PAGES[0], render.PageCrop(**dict(CROP, page_revision=8)))
    assert store.status(queued['id'])['state'] == 'kept_aside'
