"""Lab half of crop: real synthetic pixels, immutable binding and tenant isolation.

Posting owns current-crop admission/claim. These tests never imitate that authority.
"""
import json
import shutil
import subprocess
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, ImageChops, ImageStat
from pydantic import ValidationError

from services import post_render as render
from services import post_render_jobs as jobs
from routers import post_renders as routes
from tests.test_post_render import request, NOW
from tests.test_post_render_jobs import submission, _write_fake_render

PAGES = ('acct:user6390595910283', 'acct:user8696130597870', 'acct:user2524162424686')
PETAL = 'acct:user3771297960159'
CLIENT = '1c99ba5e'
CROP = {'zoom': 2.0, 'focusX': 0.5, 'focusY': 0.5, 'page_revision': 7}


def crop_request(page=PAGES[0], crop=CROP, **changes):
    treatment = json.loads(request().render_treatment_json)
    treatment['clipCrop'] = {k: crop[k] for k in ('zoom', 'focusX', 'focusY')}
    raw = json.dumps(treatment)
    return request(page_id=page, render_treatment_json=raw, treatment_sha256=render.sha256(raw.encode()),
                   source_visual_treatment_json=None, source_visual_treatment_sha256=None,
                   crop=crop, **changes)


@pytest.mark.parametrize('page', PAGES)
def test_nondefault_pool_crop_needs_render(page):
    # Without new metadata, the source check still cannot call cropped footage ready.
    raw = json.loads(request().render_treatment_json)
    raw['clipCrop']['zoom'] = 2
    text = json.dumps(raw)
    payload = request(page_id=page, render_treatment_json=text, treatment_sha256=render.sha256(text.encode()),
                      source_visual_treatment_json=None, source_visual_treatment_sha256=None)
    assert not render.source_visual_matches(payload, allow_pool_supplied_without_provenance=True)


@pytest.mark.parametrize('bad', [dict(CROP, zoom=4), dict(CROP, zoom=True), dict(CROP, focusX=0.1),
    dict(CROP, focusY=1), dict(CROP, page_revision=-1), dict(CROP, page_revision=True), dict(CROP, unknown=0)])
def test_crop_validation(bad):
    # First prove valid metadata is admitted; schema-unknown is not a validation test.
    assert crop_request().crop.model_dump() == CROP
    with pytest.raises(ValidationError):
        crop_request(crop=bad)


@pytest.mark.parametrize('page', [PETAL, 'warner-shaped-page'])
def test_explicit_crop_refused_outside_editable_pages(page):
    crop_request()
    with pytest.raises(ValidationError):
        crop_request(page)


def test_crop_must_match_treatment_and_hashed_slot():
    accepted = crop_request()
    data = accepted.model_dump(by_alias=True)
    data['crop']['zoom'] = 1
    with pytest.raises(ValidationError):
        render.PostRenderRequest.model_validate(data)
    item = submission()
    slot = json.loads(item.slot_payload_json)
    slot.update(page_id=accepted.page_id, render_treatment=json.loads(accepted.render_treatment_json))
    slot['asset']['sha256'] = accepted.source_sha256
    raw = json.dumps(slot)
    data = accepted.model_dump(by_alias=True)
    data.update(slot_id=item.request.slot_id, slot_payload_sha256=render.sha256(raw.encode()))
    body = dict(schema=jobs.JOB_SCHEMA, request=data, slot_payload_json=raw, source_provenance=None)
    with pytest.raises(ValidationError, match='crop'):
        jobs.RenderJobSubmission.model_validate(body)
    slot['crop'] = CROP
    body['slot_payload_json'] = json.dumps(slot)
    data['slot_payload_sha256'] = render.sha256(body['slot_payload_json'].encode())
    assert jobs.RenderJobSubmission.model_validate(body).request.crop == accepted.crop


@pytest.fixture
def source(tmp_path):
    path = tmp_path / 'source.mp4'
    ffmpeg = render.RenderTools().ffmpeg
    if shutil.which(ffmpeg) is None:
        pytest.skip(f'renderer ffmpeg executable absent: {ffmpeg}')
    subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i',
                    'testsrc2=size=432x768:rate=30:duration=0.4', '-an', '-c:v', 'libx264',
                    '-threads', '2', '-pix_fmt', 'yuv420p', str(path)], check=True, capture_output=True)
    return path


@pytest.mark.parametrize('page', PAGES)
def test_real_synthetic_crop_changes_pixels_and_binds_receipt(source, tmp_path, page):
    cropped = crop_request(page, source_sha256=render.sha256(source.read_bytes()))
    treatment = json.loads(cropped.render_treatment_json)
    treatment['captionDelivery'] = 'in_app'
    raw = json.dumps(treatment)
    cropped = render.PostRenderRequest.model_validate({**cropped.model_dump(by_alias=True),
        'render_treatment_json': raw, 'treatment_sha256': render.sha256(raw.encode())})
    result = render._render_post_single(source, tmp_path / 'cropped', cropped,
        clock_ms=lambda: NOW, allow_pool_supplied_without_provenance=True)
    assert json.loads(result.receipt_json)['crop'] == CROP
    neutral = crop_request(page, crop=dict(CROP, zoom=1.0), source_sha256=cropped.source_sha256)
    treatment['clipCrop']['zoom'] = 1
    raw = json.dumps(treatment)
    neutral = render.PostRenderRequest.model_validate({**neutral.model_dump(by_alias=True),
        'render_treatment_json': raw, 'treatment_sha256': render.sha256(raw.encode())})
    other = render._render_post_single(source, tmp_path / 'neutral', neutral,
        clock_ms=lambda: NOW, allow_pool_supplied_without_provenance=True)
    with Image.open(result.qa_frame_path) as a, Image.open(other.qa_frame_path) as b:
        assert max(ImageStat.Stat(ImageChops.difference(a, b)).mean) > 15


@pytest.mark.parametrize('crop_enabled', ['0', '1'])
def test_warner_shaped_render_matches_main_bytes(source, tmp_path, monkeypatch, crop_enabled):
    monkeypatch.setenv('CONTENT_LAB_GOOD_BOY_CROP_ENABLED', crop_enabled)
    # Load the whole renderer at the pinned main commit, not a hand-copied graph.
    text = subprocess.run(['git', 'show', '4e64c9f:services/post_render.py'],
                          check=True, capture_output=True, text=True).stdout
    baseline = types.ModuleType('_crop_main_baseline')
    baseline.__file__ = render.__file__
    sys.modules[baseline.__name__] = baseline
    try:
        exec(compile(text, '<main renderer>', 'exec'), baseline.__dict__)
        payload = request(render.sha256(source.read_bytes()), page_id='warner-shaped-page')
        original = baseline.PostRenderRequest.model_validate(payload.model_dump(by_alias=True))
        before = baseline.render_post(source, tmp_path / 'before', original, clock_ms=lambda: NOW)
        after = render.render_post(source, tmp_path / 'after', payload, clock_ms=lambda: NOW)
        assert before.final_path.read_bytes() == after.final_path.read_bytes()
        assert before.receipt_json == after.receipt_json
        assert before.qa_frame_path.read_bytes() == after.qa_frame_path.read_bytes()
        assert 'crop' not in payload.model_dump(by_alias=True)
    finally:
        sys.modules.pop(baseline.__name__, None)


def test_source_still_is_uncropped_small_and_scoped(source, tmp_path, monkeypatch):
    payload = crop_request(source_sha256=render.sha256(source.read_bytes()))
    root = tmp_path / 'jobs'
    store = jobs.PostRenderJobs(root)
    store.save_crop_image(source, payload, accepted_order=20)
    image = store.crop_image(CLIENT, PAGES[0])
    with Image.open(image) as picture:
        assert picture.format == 'JPEG' and picture.height <= 720
        assert picture.width / picture.height == pytest.approx(9 / 16, abs=0.004)
    assert 0 < image.stat().st_size <= 60_000
    reference = tmp_path / 'uncropped.jpg'
    subprocess.run(['ffmpeg', '-v', 'error', '-i', str(source), '-vf',
                    'scale=-2:720:force_original_aspect_ratio=decrease,setsar=1',
                    '-frames:v', '1', '-q:v', '4', '-update', '1', str(reference)],
                   check=True, capture_output=True)
    with Image.open(image) as a, Image.open(reference) as b:
        assert max(ImageStat.Stat(ImageChops.difference(a, b)).mean) < 5
    app = FastAPI()
    app.include_router(routes.router, prefix='/api/control-plane')
    monkeypatch.setenv('CONTROL_PLANE_TOKEN', 'crop-test-token')
    monkeypatch.setattr(routes, 'service', lambda: store)
    client = TestClient(app)
    url = f'/api/control-plane/v1/clients/{CLIENT}/pages/{PAGES[0]}/crop-image'
    monkeypatch.setenv('CONTENT_LAB_CROP_IDENTITIES', json.dumps([{'token': 'tenant-token', 'client_id': CLIENT, 'page_ids': list(PAGES)}]))
    headers = {'Authorization': 'Bearer crop-test-token', 'X-RT-Page-Id': PAGES[0], 'X-RT-Crop-Token': 'tenant-token'}
    assert client.get(url).status_code == 401
    assert client.get(url, headers=headers).status_code == 200
    assert client.get(url.replace(CLIENT, 'c5dc9de7'), headers=headers).status_code == 404
    assert client.get(url.replace(PAGES[0], PETAL), headers={**headers, 'X-RT-Page-Id': PETAL}).status_code == 404
    assert client.get(url, headers={**headers, 'X-RT-Page-Id': PAGES[1]}).status_code == 404
    with pytest.raises(jobs.RenderJobError):
        store.crop_image(CLIENT, '../escape')


def test_source_still_verifies_source_hash(source, tmp_path):
    store = jobs.PostRenderJobs(tmp_path / 'jobs')
    with pytest.raises(render.PostRenderError, match='hash'):
        store.save_crop_image(source, crop_request(), accepted_order=1)
    assert not list(store.root.rglob('*.jpg'))


def crop_submission(source=b"source", crop=CROP):
    item = submission(source=source)
    payload = crop_request(crop=crop, source_sha256=item.request.source_sha256,
                           slot_id=item.request.slot_id)
    slot = json.loads(item.slot_payload_json)
    slot.update(page_id=payload.page_id, render_treatment=json.loads(payload.render_treatment_json), crop=crop)
    raw = json.dumps(slot)
    payload = render.PostRenderRequest.model_validate({**payload.model_dump(by_alias=True),
        'slot_payload_sha256': render.sha256(raw.encode())})
    return jobs.RenderJobSubmission.model_validate(dict(schema=jobs.JOB_SCHEMA, request=payload,
        slot_payload_json=raw, source_provenance=None))


@pytest.mark.parametrize('tamper', [False, True])
def test_durable_result_binds_crop_and_replays_without_work(tmp_path, monkeypatch, tamper):
    def renderer(source, output, request, *, clock_ms, **kwargs):
        _write_fake_render(output, request, clock_ms=clock_ms, final=b'crop-final')
        path = output / 'receipt.json'
        receipt = json.loads(path.read_text())
        receipt['crop'] = dict(CROP, page_revision=6) if tamper else CROP
        path.write_text(json.dumps(receipt))
    store = jobs.PostRenderJobs(tmp_path / 'jobs', renderer=renderer,
        fetcher=lambda req, path: path.write_bytes(b'source'), clock_ms=lambda: NOW)
    monkeypatch.setattr(store, 'save_crop_image', lambda *args, **kwargs: None)
    body = crop_submission()
    store.set_crop_target(PAGES[0], render.PageCrop(**CROP))
    queued = store.enqueue(body, 'crop-idempotency')
    assert queued['crop'] == CROP and queued['state'] == 'queued'
    assert store.run_one()
    result = store.status(queued['id'])
    assert result['state'] == ('failed' if tamper else 'succeeded')
    if tamper:
        assert result['error_code'] == 'receipt_binding_mismatch'
    assert store.enqueue(body, 'crop-idempotency')['attempts'] == 1
    reopened = jobs.PostRenderJobs(store.root, clock_ms=lambda: NOW)
    assert reopened.status(queued['id'])['crop'] == CROP
    changed = crop_submission(crop=dict(CROP, page_revision=8))
    with pytest.raises(jobs.RenderJobError, match='idempotency_conflict'):
        store.enqueue(changed, 'crop-idempotency')


def test_older_source_does_not_replace_still(source, tmp_path):
    store = jobs.PostRenderJobs(tmp_path / 'jobs')
    payload = crop_request(source_sha256=render.sha256(source.read_bytes()))
    store.save_crop_image(source, payload, accepted_order=20)
    path = store.crop_image(CLIENT, PAGES[0])
    before = path.read_bytes()
    # Earlier job finishes later. No new ffmpeg call should replace the newer frame.
    earlier = payload.model_copy(update={'created_at_ms': payload.created_at_ms - 1000})
    store.save_crop_image(source, earlier, accepted_order=10)
    assert path.read_bytes() == before
    assert path.stat().st_mtime_ns == 20


def test_crop_reference_matches_burned_pixels(source, tmp_path):
    payload = crop_request(source_sha256=render.sha256(source.read_bytes()))
    result = render.render_post(source, tmp_path / 'render', payload,
        allow_pool_supplied_without_provenance=True, clock_ms=lambda: NOW)
    assert json.loads(result.receipt_json)['crop'] == CROP
    assert json.loads((tmp_path / 'render' / 'decode.json').read_text())['caption_ink_share'] > 0.4


def test_missing_crop_metadata_refused_before_io(tmp_path):
    treatment = json.loads(request().render_treatment_json)
    treatment['clipCrop']['zoom'] = 2
    raw = json.dumps(treatment)
    payload = request(page_id=PAGES[0], render_treatment_json=raw,
        treatment_sha256=render.sha256(raw.encode()), source_visual_treatment_json=None,
        source_visual_treatment_sha256=None)
    with pytest.raises(render.PostRenderError) as failure:
        render.render_post(tmp_path / 'missing', tmp_path / 'output', payload,
            allow_pool_supplied_without_provenance=True, clock_ms=lambda: NOW)
    assert failure.value.code == 'crop_metadata_required'
    assert not (tmp_path / 'output').exists()


def test_worker_makes_page_still_during_real_synthetic_job(source, tmp_path):
    content = source.read_bytes()
    store = jobs.PostRenderJobs(tmp_path / 'jobs', clock_ms=lambda: NOW,
        fetcher=lambda req, path: path.write_bytes(content))
    store.set_crop_target(PAGES[0], render.PageCrop(**CROP))
    result = store.enqueue(crop_submission(source=content), 'crop-real-worker')
    assert store.run_one()
    assert store.status(result['id'])['state'] == 'succeeded'
    assert store.status(result['id'])['crop'] == CROP
    assert store.crop_image(CLIENT, PAGES[0]).is_file()
    assert not list(store.root.rglob('*.tmp.jpg'))


@pytest.fixture(autouse=True)
def crop_release_enabled(monkeypatch):
    monkeypatch.setenv('CONTENT_LAB_GOOD_BOY_CROP_ENABLED', '1')
