"""Round-three startup, replay, rollback and portable proof regressions."""
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from services import post_render as render, post_render_jobs as jobs
from tests.test_good_boy_crop import CROP, PAGES, PETAL, crop_submission, source
from tests.test_crop_round2 import legacy_submission
from tests.test_post_render import NOW
from tests.test_post_render_jobs import submission, fake_render

FLAG = 'CONTENT_LAB_GOOD_BOY_CROP_ENABLED'


@pytest.mark.parametrize('enabled', ['0', '1'])
@pytest.mark.parametrize('saved', [
    {'request': {'page_id': []}}, {'request': {'page_id': {}}},
    {'request': {'page_id': None}}, {'request': {'page_id': 42}},
    {'request': []}, [], None, '{broken',
    {'request': {'page_id': PAGES[0], 'crop': []}},
])
def test_startup_guards_all_legacy_fields(tmp_path, monkeypatch, caplog, enabled, saved):
    monkeypatch.setenv(FLAG, enabled)
    store = jobs.PostRenderJobs(tmp_path / 'jobs', clock_ms=lambda: NOW)
    bad = store.enqueue(submission(slot_id='slot:bad'), 'bad-legacy-key')
    good = store.enqueue(submission(slot_id='slot:good'), 'good-legacy-key')
    raw = saved if isinstance(saved, str) else json.dumps(saved)
    valid = json.dumps({'request': {'page_id': PAGES[0], 'crop': CROP}})
    with store._db() as db:
        db.execute('UPDATE jobs SET submission_json=? WHERE id=?', (raw, bad['id']))
        db.execute('UPDATE jobs SET submission_json=? WHERE id=?', (valid, good['id']))
    reopened = jobs.PostRenderJobs(store.root, clock_ms=lambda: NOW)
    assert reopened._row(bad['id'])['submission_json'] == raw
    assert reopened._row(bad['id'])['crop_json'] is None
    assert json.loads(reopened._row(good['id'])['crop_json']) == CROP
    assert 'crop backfill skipped invalid' in caplog.text and bad['id'] in caplog.text
    caplog.clear()
    again = jobs.PostRenderJobs(store.root, clock_ms=lambda: NOW)
    assert again._row(bad['id'])['submission_json'] == raw
    assert 'crop backfill skipped invalid' not in caplog.text
    assert again.enqueue(submission(slot_id='slot:unrelated'), 'unrelated-key')['state'] == 'queued'


def test_backfill_never_reparses_completed_rows(tmp_path, monkeypatch):
    store = jobs.PostRenderJobs(tmp_path / 'jobs', clock_ms=lambda: NOW)
    queued = store.enqueue(submission(), 'ordinary-legacy-key')
    jobs.PostRenderJobs(store.root)
    # If startup scans the completed ordinary row, the damaged JSON is parsed.
    with store._db() as db:
        db.execute('UPDATE jobs SET submission_json=? WHERE id=?', ('BACKFILL-MUST-NOT-PARSE', queued['id']))
    original = jobs.json.loads
    def guarded(value, *args, **kwargs):
        assert value != 'BACKFILL-MUST-NOT-PARSE', 'completed row rescanned'
        return original(value, *args, **kwargs)
    monkeypatch.setattr(jobs.json, 'loads', guarded)
    jobs.PostRenderJobs(store.root)


@pytest.mark.parametrize('complete', [False, True])
def test_stale_replay_with_new_key_is_kept_aside(tmp_path, monkeypatch, complete):
    monkeypatch.setenv(FLAG, '1')
    from tests.test_crop_review import store_at
    store = store_at(tmp_path / 'jobs')
    monkeypatch.setattr(store, 'save_crop_image', lambda *a, **k: None)
    store.set_crop_target(PAGES[0], render.PageCrop(**CROP))
    body = crop_submission()
    queued = store.enqueue(body, 'initial-crop-key')
    if complete:
        assert store.run_one()
    store.set_crop_target(PAGES[0], render.PageCrop(**dict(CROP, page_revision=8)))
    reopened = store_at(store.root)
    for key in ('initial-crop-key', 'fresh-crop-key', 'fresh-crop-key'):
        result = reopened.enqueue(body, key)
        assert result['id'] == queued['id'] and result['state'] == 'kept_aside'
        assert result['error_code'] == 'crop_out_of_date'
        assert result['attempts'] == int(complete)
    with pytest.raises(jobs.RenderJobError, match='idempotency_conflict'):
        reopened.enqueue(crop_submission(crop=dict(CROP, page_revision=8)), 'fresh-crop-key')
    with pytest.raises(jobs.RenderJobError, match='crop_out_of_date'):
        reopened.enqueue(crop_submission(crop=dict(CROP, page_revision=6)), 'new-stale-crop-key')


@pytest.mark.parametrize('page', [*PAGES, PETAL, 'warner-shaped-page'])
def test_switch_off_after_saved_targets_matches_main_bytes(tmp_path, monkeypatch, page):
    text = subprocess.run(['git', 'show', '4e64c9f:services/post_render_jobs.py'],
                          check=True, capture_output=True, text=True).stdout
    baseline = types.ModuleType('_crop_main_jobs')
    baseline.__file__ = jobs.__file__
    sys.modules[baseline.__name__] = baseline
    try:
        exec(compile(text, '<main jobs>', 'exec'), baseline.__dict__)
        body = submission(page_id=page)
        kwargs = dict(clock_ms=lambda: NOW, renderer=fake_render,
                      fetcher=lambda req, path: path.write_bytes(b'source'))
        before = baseline.PostRenderJobs(tmp_path / 'before', **kwargs)
        after = jobs.PostRenderJobs(tmp_path / 'after', **kwargs)
        monkeypatch.setenv(FLAG, '1')
        for editable in PAGES:
            after.set_crop_target(editable, render.PageCrop(**CROP))
        monkeypatch.setenv(FLAG, '0')
        a = before.enqueue(baseline.RenderJobSubmission.model_validate(body.model_dump(by_alias=True)), 'rollback-key')
        b = after.enqueue(body, 'rollback-key')
        assert json.dumps(a, sort_keys=True).encode() == json.dumps(b, sort_keys=True).encode()
        assert before.run_one() and after.run_one()
        after = jobs.PostRenderJobs(after.root, **kwargs)
        for kind in ('final', 'receipt', 'qa'):
            assert before.artifact(a['id'], kind).read_bytes() == after.artifact(b['id'], kind).read_bytes()
        assert before.status(a['id']) == after.status(b['id'])
        assert before.acknowledge(a['id']) == after.acknowledge(b['id'])
        # The target is retained and the fence resumes without a restart.
        monkeypatch.setenv(FLAG, '1')
        if page in PAGES:
            assert after.status(b['id'])['state'] == 'kept_aside'
    finally:
        sys.modules.pop(baseline.__name__, None)


def test_source_fixture_skips_clearly_without_renderer_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setenv('PATH', '')
    with pytest.raises(pytest.skip.Exception, match='ffmpeg.*absent'):
        source.__wrapped__(tmp_path)


def test_source_fixture_uses_renderer_ffmpeg(tmp_path, monkeypatch):
    import tests.test_good_boy_crop as proof
    tools = render.RenderTools(ffmpeg=sys.executable)
    monkeypatch.setattr(render, 'RenderTools', lambda: tools)
    commands = []
    monkeypatch.setattr(proof.subprocess, 'run', lambda args, **kwargs: commands.append(args))
    source.__wrapped__(tmp_path)
    assert commands[0][0] == tools.ffmpeg
