"""Real synthetic-file preservation controls for the off switch on every page."""
import subprocess
import sys
import types

import pytest

from services import post_render as render, post_render_jobs as jobs
from tests.test_good_boy_crop import CROP, PAGES, PETAL, source
from tests.test_post_render import NOW, request


@pytest.mark.parametrize('page', [*PAGES, PETAL, 'warner-shaped-page'])
def test_off_after_saved_targets_preserves_render_bytes(source, tmp_path, monkeypatch, page):
    store = jobs.PostRenderJobs(tmp_path / 'jobs')
    monkeypatch.setenv('CONTENT_LAB_GOOD_BOY_CROP_ENABLED', '1')
    for editable in PAGES:
        store.set_crop_target(editable, render.PageCrop(**CROP))
    monkeypatch.setenv('CONTENT_LAB_GOOD_BOY_CROP_ENABLED', '0')
    text = subprocess.run(['git', 'show', '4e64c9f:services/post_render.py'],
                          check=True, capture_output=True, text=True).stdout
    baseline = types.ModuleType('_crop_rollback_main_renderer')
    baseline.__file__ = render.__file__
    sys.modules[baseline.__name__] = baseline
    try:
        exec(compile(text, '<main renderer>', 'exec'), baseline.__dict__)
        payload = request(render.sha256(source.read_bytes()), page_id=page)
        original = baseline.PostRenderRequest.model_validate(payload.model_dump(by_alias=True))
        before = baseline.render_post(source, tmp_path / 'before', original, clock_ms=lambda: NOW)
        after = render.render_post(source, tmp_path / 'after', payload, clock_ms=lambda: NOW)
        assert before.final_path.read_bytes() == after.final_path.read_bytes()
        assert before.receipt_json == after.receipt_json
        assert before.qa_frame_path.read_bytes() == after.qa_frame_path.read_bytes()
    finally:
        sys.modules.pop(baseline.__name__, None)
