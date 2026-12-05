"""Review regressions: current targets, identity, durability and final framing."""
import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError

from tests.test_good_boy_crop import (CROP, CLIENT, PAGES, crop_request, crop_submission, source)
from tests.test_post_render import NOW
from tests.test_post_render_jobs import _write_fake_render
from services import post_render as render, post_render_jobs as jobs
from routers import post_renders as routes


def store_at(root, **kwargs):
    def renderer(source, output, request, *, clock_ms, **unused):
        _write_fake_render(output, request, clock_ms=clock_ms,
                           final=str(request.crop.page_revision).encode())
        path = output / 'receipt.json'
        data = json.loads(path.read_text())
        data['crop'] = request.crop.model_dump()
        path.write_text(json.dumps(data))
    return jobs.PostRenderJobs(root, renderer=renderer, clock_ms=lambda: NOW,
        fetcher=lambda req, path: path.write_bytes(b'source'), **kwargs)


@pytest.mark.parametrize('zoom', [1.0, 1.5, 3.0])
def test_late_crop_is_kept_aside_after_new_target(tmp_path, monkeypatch, zoom):
    store = store_at(tmp_path / 'jobs')
    monkeypatch.setattr(store, 'save_crop_image', lambda *a, **k: None)
    with pytest.raises(jobs.RenderJobError, match='crop_target_required'):
        store.enqueue(crop_submission(), 'old-crop-key')
    store.set_crop_target(PAGES[0], render.PageCrop(**CROP))
    a = store.enqueue(crop_submission(), 'old-crop-key')
    target = dict(CROP, zoom=zoom, page_revision=8)
    store.set_crop_target(PAGES[0], render.PageCrop(**target))
    assert store.run_one()
    reopened = store_at(store.root)
    result = reopened.status(a['id'])
    assert result['crop'] == CROP
    assert result['crop_current'] is False
    assert result['state'] == 'kept_aside'
    assert 'artifacts' not in result and 'final_sha256' not in result
    for kind in ('final', 'burned_final', 'qa', 'receipt'):
        with pytest.raises(jobs.RenderJobError, match='crop_out_of_date'):
            reopened.artifact(a['id'], kind)
    with pytest.raises(jobs.RenderJobError, match='crop_out_of_date'):
        reopened.acknowledge(a['id'])
    # Late replay must not roll the target backwards.
    assert reopened.enqueue(crop_submission(), 'old-crop-key')['state'] == 'kept_aside'
    assert reopened.set_crop_target(PAGES[0], render.PageCrop(**target)) == target
    with pytest.raises(jobs.RenderJobError, match='crop_revision_conflict'):
        reopened.set_crop_target(PAGES[0], render.PageCrop(**dict(target, zoom=2.5)))
    with pytest.raises(jobs.RenderJobError, match='crop_revision_stale'):
        reopened.set_crop_target(PAGES[0], render.PageCrop(**CROP))
    b = reopened.enqueue(crop_submission(crop=target), 'new-crop-key')
    assert reopened.run_one()
    assert reopened.status(b['id'])['crop_current'] is True
    assert reopened.artifact(b['id'], 'final').read_bytes() == b'8'
    # An already completed result is fenced too when the next commit arrives.
    verify = reopened._verify_output
    def supersede_during_verification(row):
        result = verify(row)
        reopened.set_crop_target(PAGES[0], render.PageCrop(**dict(target, page_revision=9)))
        return result
    monkeypatch.setattr(reopened, '_verify_output', supersede_during_verification)
    with pytest.raises(jobs.RenderJobError, match='crop_out_of_date'):
        reopened.artifact(b['id'], 'final')
    assert reopened.status(b['id'])['state'] == 'kept_aside'


def test_missing_clip_crop_is_validation_error():
    payload = crop_request().model_dump(by_alias=True)
    treatment = json.loads(payload['render_treatment_json'])
    del treatment['clipCrop']
    raw = json.dumps(treatment)
    payload.update(render_treatment_json=raw, treatment_sha256=render.sha256(raw.encode()))
    with pytest.raises(ValidationError, match='clipCrop'):
        render.PostRenderRequest.model_validate(payload)


def test_legacy_status_does_not_revalidate_for_crop(tmp_path, monkeypatch):
    store = store_at(tmp_path / 'jobs')
    from tests.test_post_render_jobs import submission
    job = store.enqueue(submission(), 'legacy-key')
    def refuse(*a, **k):
        raise AssertionError('status reparsed the submission')
    monkeypatch.setattr(jobs.RenderJobSubmission, 'model_validate_json', refuse)
    assert store.status(job['id'])['state'] == 'queued'
    with store._db() as db:
        db.execute("UPDATE jobs SET submission_json=? WHERE id=?", ('{invalid legacy', job['id']))
    assert store_at(store.root).status(job['id'])['state'] == 'queued'


def test_scoped_identity_and_missing_image(tmp_path, monkeypatch):
    store = store_at(tmp_path / 'jobs')
    monkeypatch.setattr(routes, 'service', lambda: store)
    monkeypatch.setenv('CONTROL_PLANE_TOKEN', 'machine')
    monkeypatch.setenv('CONTENT_LAB_CROP_IDENTITIES', json.dumps([
        {'token': 'good-principal', 'client_id': CLIENT, 'page_ids': list(PAGES)},
        {'token': 'warner-principal', 'client_id': 'c5dc9de7', 'page_ids': ['warner-page']},
    ]))
    app = FastAPI()
    app.include_router(routes.router, prefix='/api/control-plane')
    client = TestClient(app)
    url = f'/api/control-plane/v1/clients/{CLIENT}/pages/{PAGES[0]}/crop-image'
    headers = {'Authorization': 'Bearer machine', 'X-RT-Page-Id': PAGES[0]}
    image = store.root / 'crop-images-v2' / f'{PAGES[0]}.jpg'
    good = {**headers, 'X-RT-Crop-Token': 'good-principal'}
    assert client.get(url, headers=good).status_code == 404  # before source job
    image.parent.mkdir()
    Image.new('RGB', (20, 20), 'red').save(image)
    assert client.get(url, headers=good).status_code == 200
    assert client.get(url, headers=headers).status_code == 401
    assert client.get(url, headers={**headers, 'X-RT-Crop-Token': 'warner-principal'}).status_code == 404
    target_url = url.replace('/crop-image', '/crop-target')
    assert client.put(target_url, headers=good, json=CROP).status_code == 200
    assert client.put(target_url, headers={**headers, 'X-RT-Crop-Token': 'warner-principal'}, json=CROP).status_code == 404
    monkeypatch.delenv('CONTENT_LAB_CROP_IDENTITIES')
    assert client.get(url, headers=good).status_code == 503


@pytest.mark.parametrize('interrupt', ['before_replace', 'after_replace', 'none'])
def test_still_durable_order_uses_server_sequence(source, tmp_path, monkeypatch, interrupt):
    store = store_at(tmp_path / 'jobs')
    payload = crop_request(source_sha256=render.sha256(source.read_bytes()))
    store.save_crop_image(source, payload, accepted_order=10)
    image = store.crop_image(CLIENT, PAGES[0])
    old = image.read_bytes()
    # Different pixels for competing writers, while old caller time is far in future.
    other = tmp_path / 'red.mp4'
    import subprocess
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
        'color=red:size=432x768:rate=30:duration=0.4', '-c:v', 'libx264', '-threads', '2', str(other)], check=True)
    new = payload.model_copy(update={'source_sha256': render.sha256(other.read_bytes()), 'created_at_ms': 0})
    real_replace, real_fsync = os.replace, os.fsync
    events = []
    def sync(fd):
        events.append('sync')
        real_fsync(fd)
    def replace(a, b):
        events.append('replace')
        if interrupt == 'before_replace':
            raise OSError('interrupted before replace')
        real_replace(a, b)
        if interrupt == 'after_replace':
            raise OSError('interrupted after replace')
    with monkeypatch.context() as m:
        m.setattr(jobs.os, 'fsync', sync)
        m.setattr(jobs.os, 'replace', replace)
        if interrupt == 'none':
            store.save_crop_image(other, new, accepted_order=20)
            assert events.index('sync') < events.index('replace') < len(events) - 1
        else:
            with pytest.raises(OSError):
                store.save_crop_image(other, new, accepted_order=20)
    # A failed rename leaves the complete old file; a failure after rename leaves
    # the complete new file. Neither point exposes partial JPEG bytes.
    if interrupt == 'before_replace':
        assert image.read_bytes() == old
    else:
        assert image.read_bytes() != old
    with Image.open(image) as frame:
        frame.verify()
    # Retry after interruption, then deliver an older writer concurrently.
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda args: store.save_crop_image(*args[:2], accepted_order=args[2]),
                      [(other, new, 20), (source, payload, 10)]))
    assert image.read_bytes() != old
    with Image.open(image) as frame:
        r, g, b = frame.convert('RGB').getpixel((100, 100))
        assert r > 200 and g < 30 and b < 30
    assert image.stat().st_mtime_ns == 20
    assert not list(image.parent.glob('*.tmp.jpg'))
    # Even a no-op retry must finish a directory flush interrupted after rename.
    events.clear()
    with monkeypatch.context() as m:
        m.setattr(jobs.os, 'fsync', sync)
        store.save_crop_image(other, new, accepted_order=20)
    assert events == ['sync', 'sync']


@pytest.mark.parametrize('zoom', [1.0, 1.5, 3.0])
def test_final_mp4_landmarks_prove_centered_zoom(tmp_path, zoom):
    import subprocess
    landmark = tmp_path / 'landmarks.png'
    picture = Image.new('RGB', (432, 768), 'yellow')
    from PIL import ImageDraw
    draw = ImageDraw.Draw(picture)
    draw.rectangle((108, 0, 171, 767), fill=(240, 20, 20))
    draw.rectangle((172, 0, 259, 767), fill=(20, 240, 20))
    draw.rectangle((260, 0, 323, 767), fill=(20, 20, 240))
    picture.save(landmark)
    source = tmp_path / 'landmarks.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-loop', '1', '-i', str(landmark), '-t', '0.4',
                    '-r', '30', '-c:v', 'libx264', '-threads', '2', '-pix_fmt', 'yuv420p', str(source)], check=True)
    payload = crop_request(crop=dict(CROP, zoom=zoom), source_sha256=render.sha256(source.read_bytes()))
    treatment = json.loads(payload.render_treatment_json)
    treatment['captionDelivery'] = 'in_app'
    raw = json.dumps(treatment)
    payload = render.PostRenderRequest.model_validate({**payload.model_dump(by_alias=True),
        'render_treatment_json': raw, 'treatment_sha256': render.sha256(raw.encode())})
    result = render.render_post(source, tmp_path / 'final', payload, clock_ms=lambda: NOW,
        allow_pool_supplied_without_provenance=True)
    frame = tmp_path / 'decoded.png'
    subprocess.run(['ffmpeg', '-v', 'error', '-i', str(result.final_path), '-frames:v', '1', str(frame)], check=True)
    with Image.open(frame) as decoded:
        pixels = decoded.convert('RGB')
        y = decoded.height // 2
        green = [x for x in range(decoded.width) if (lambda p: p[1] > 180 and p[0] < 60 and p[2] < 60)(pixels.getpixel((x, y)))]
        assert min(green) / decoded.width == pytest.approx(0.5 - (0.5 - 172 / 432) * zoom, abs=0.007)
        assert (max(green) + 1) / decoded.width == pytest.approx(0.5 + (260 / 432 - 0.5) * zoom, abs=0.007)
        assert (min(green) + max(green)) / (2 * decoded.width) == pytest.approx(0.5, abs=0.007)


@pytest.mark.parametrize('config', ['bad-json', '{}', '[]', '[{}]',
    '[{"token":"x","client_id":"1c99ba5e","page_ids":"bad"}]',
    '[{"token":"x","client_id":"1c99ba5e","page_ids":["p"]},{"token":"x","client_id":"c5dc9de7","page_ids":["q"]}]'])
def test_malformed_identity_configuration_fails_closed(monkeypatch, config):
    from fastapi import HTTPException
    monkeypatch.setenv('CONTENT_LAB_CROP_IDENTITIES', config)
    with pytest.raises(HTTPException) as failure:
        routes._crop_identity('x', CLIENT, PAGES[0])
    assert failure.value.status_code == 503


@pytest.mark.parametrize('page', ['acct:user3771297960159', 'warner-page'])
def test_crop_target_cannot_be_set_for_fixed_or_other_pages(tmp_path, page):
    with pytest.raises(jobs.RenderJobError, match='artifact_not_found'):
        store_at(tmp_path / 'jobs').set_crop_target(page, render.PageCrop(**CROP))


def test_new_neutral_editable_job_requires_crop_metadata(tmp_path):
    from tests.test_post_render_jobs import submission
    body = submission(page_id=PAGES[0])
    with pytest.raises(jobs.RenderJobError, match='crop_metadata_required'):
        store_at(tmp_path / 'jobs').enqueue(body, 'missing-crop-record')


@pytest.fixture(autouse=True)
def crop_release_enabled(monkeypatch):
    monkeypatch.setenv('CONTENT_LAB_GOOD_BOY_CROP_ENABLED', '1')
