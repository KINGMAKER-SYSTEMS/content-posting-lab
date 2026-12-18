"""Finished-clip intake.

Real ffprobe, ordinal intake, authenticated download and readback use the
committed silent clip tests/fixtures/finished-clips/silent-h264-1080x1920-6s.mp4.
That file is synthetic black H.264, 1080x1920, six seconds, no audio. Its
sha256 is not the booked burnt-mill custody body, so a passing run does not
prove those custody bytes.

The custody check is opt-in:

    FINISHED_CLIP_CUSTODY_DIR=/path/to/custody pytest -q -m finished_clip_custody tests/test_finished_clips.py

The directory must contain 3fc6a5414216274fc6bc0d8eb78757516782f453e4120356379fbb0344779a43.mp4.
Unset, the check is skipped and names that command. Selecting
``-m finished_clip_custody`` without the variable fails, and so does any mark
expression that selects the test only because it carries that marker. A filter
that matches for another reason, such as ``-m 'not slow'``, keeps the skip.
When FINISHED_CLIP_CUSTODY_DIR is set, a missing directory or missing clip fails.
"""
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
from _pytest.mark.expression import Expression
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from routers import finished_clips

REAL_PROBE = finished_clips._probe
REAL_BOOKED = finished_clips._booked
ENV = 'FINISHED_CLIP_CUSTODY_DIR'
MARKER = 'finished_clip_custody'
CUSTODY_SHA = '3fc6a5414216274fc6bc0d8eb78757516782f453e4120356379fbb0344779a43'
CUSTODY_COMMAND = (
    'FINISHED_CLIP_CUSTODY_DIR=/path/to/custody '
    'pytest -q -m finished_clip_custody tests/test_finished_clips.py'
)
CUSTODY_TEST = 'tests/test_finished_clips.py::test_booked_custody_clip_matches_its_sha'
FIXTURE_SHA = '700bc7eae8a141540699e90c79e3910e7f2e585a0d38e5f48d2cef6939309115'
_ROOT = Path(__file__).resolve().parents[1]
_FIXTURE_DIR = Path(__file__).resolve().parent / 'fixtures' / 'finished-clips'
FIXTURE = _FIXTURE_DIR / 'silent-h264-1080x1920-6s.mp4'
FIXTURE_NOTE = _FIXTURE_DIR / 'README.md'


@dataclass(frozen=True)
class _CustodyResolution:
    body: bytes = b''
    failure: str = ''
    skip: str = ''


def _configured_custody_dir(environ: Mapping[str, str]) -> Path | None:
    raw = str(environ.get(ENV, '')).strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _explicit_custody_opt_in(markexpr: str) -> bool:
    """The expression selects this test only because it carries the marker.

    Pytest ``-m`` keeps every matching test. ``not slow`` matches a test that
    is not marked ``slow``, including this one, without naming the custody clip.
    That incidental match stays a skip when the directory is unset. The run
    fails for a missing clip only when dropping this marker would drop the test.
    """
    expr = (markexpr or '').strip()
    if not expr:
        return False
    compiled = Expression.compile(expr)
    carried = frozenset({MARKER})

    def matches(marks: frozenset[str]) -> bool:
        return bool(compiled.evaluate(lambda name, **_kwargs: name in marks))

    return matches(carried) and not matches(frozenset())


def _resolve_custody_clip(environ: Mapping[str, str], markexpr: str) -> _CustodyResolution:
    """Decide what the opt-in custody check should do. The test applies skip or fail."""
    directory = _configured_custody_dir(environ)
    if directory is None:
        if _explicit_custody_opt_in(markexpr):
            return _CustodyResolution(failure=(
                f'{ENV} is not set. Marker {MARKER} checks booked custody body {CUSTODY_SHA}. '
                f'Command: {CUSTODY_COMMAND}'
            ))
        return _CustodyResolution(skip=(
            'The booked custody clip is outside this checkout. '
            f'The committed silent fixture does not prove custody body {CUSTODY_SHA}. '
            f'Opt in with marker {MARKER}: {CUSTODY_COMMAND}'
        ))
    if not directory.is_dir():
        return _CustodyResolution(failure=f'{ENV} is not a directory: {directory}')
    clip = directory / f'{CUSTODY_SHA}.mp4'
    if not clip.is_file():
        return _CustodyResolution(failure=(
            f'{ENV} is missing the booked custody clip {CUSTODY_SHA}: {clip}'
        ))
    try:
        body = clip.read_bytes()
    except OSError as exc:
        return _CustodyResolution(failure=f'{ENV} custody clip could not be read: {clip}: {exc}')
    digest = hashlib.sha256(body).hexdigest()
    if digest != CUSTODY_SHA:
        return _CustodyResolution(failure=(
            f'{ENV} clip {clip} sha256 {digest} is not booked custody body {CUSTODY_SHA}. '
            'The committed silent fixture does not prove those bytes.'
        ))
    return _CustodyResolution(body=body)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('CONTROL_PLANE_TOKEN', 'test-token')
    monkeypatch.setattr(finished_clips, '_root', lambda: tmp_path)
    monkeypatch.setattr(finished_clips, '_probe', lambda path, audio: {
        'width': 1080, 'height': 1920, 'codec': 'h264', 'durationSeconds': 20, 'hasAudio': audio,
    })
    if hasattr(finished_clips, '_booked'):
        monkeypatch.setattr(finished_clips, '_booked', lambda page, sha: True)
    app = FastAPI()
    app.include_router(finished_clips.router)
    return TestClient(app)


def booking(body, page='acct:burnt-mill-rd', **extra):
    data = {'pageId': page, 'publicationId': 'publication-1', 'masterPagesHash': 'sha256:' + 'a' * 64,
            'bookedDateTime': '2026-11-16T11:00:00-05:00', 'bookedSha256': hashlib.sha256(body).hexdigest(),
            'bytes': len(body), 'hasAudio': False,
            'treatment': {'textMode': 'blank', 'captionMode': 'in_app'}}
    data.update(extra)
    return data


def submit(client, body, data, key='request-1', page='acct:burnt-mill-rd'):
    return client.post('/v1/finished-clips', content=body, headers={
        'Authorization': 'Bearer test-token', 'X-RT-Page-Id': page,
        'Idempotency-Key': key, 'X-RT-Finished-Clip-Booking': json.dumps(data),
    })


def test_silent_burnt_optional_evidence_and_readback(client):
    body = b'mp4 fixture bytes'
    data = booking(body)
    result = submit(client, body, data)
    assert result.status_code == 200
    assert result.json()['provenance'] == 'finished_clip_booked'
    assert result.json()['booking'] == data
    assert submit(client, body, data).json() == result.json()
    read = client.get('/v1/finished-clips/' + data['bookedSha256'], headers={
        'Authorization': 'Bearer test-token', 'X-RT-Page-Id': data['pageId']})
    assert read.json() == result.json()
    with_evidence = booking(b'other bytes', qaReceiptPath='qa/receipt.json', qaReceiptSha256='b' * 64)
    echoed = submit(client, b'other bytes', with_evidence).json()
    assert echoed['booking']['qaReceiptPath'] == 'qa/receipt.json'


def test_no_slot_ordinal_only_and_booking_change_is_a_conflict(client):
    body = b'ordinal stock'
    data = booking(body, ordinal=1)
    del data['bookedDateTime']
    first = submit(client, body, data)
    assert first.status_code == 200
    assert first.json()['booking'] == data
    changed = {**data, 'bookedDateTime': '2026-11-16T11:00:00-05:00'}
    retry = submit(client, body, changed)
    assert retry.status_code == 409
    assert retry.json()['detail'] == 'finished_clip_booking_conflict'
    read = client.get('/v1/finished-clips/' + data['bookedSha256'], headers={
        'Authorization': 'Bearer test-token', 'X-RT-Page-Id': data['pageId']})
    assert read.json() == first.json()


@pytest.mark.parametrize('page, change', [
    ('acct:burnt-mill-rd', {'publicationId': 'publication-2'}),
    ('acct:burnt-mill-rd', {'masterPagesHash': 'sha256:' + 'b' * 64}),
    ('acct:burnt-mill-rd', {'qaReceiptPath': 'qa/receipt.json', 'qaReceiptSha256': 'c' * 64}),
    ('acct:burnt-mill-rd', {'clearance914Ref': 'clearance-914-2'}),
    ('acct:burnt-mill-rd', {'clearanceEmRef': 'clearance-em-2'}),
    ('acct:burnt-mill-rd', {'bookedDateTime': '2026-11-16T12:00:00-05:00'}),
    ('acct:burnt-mill-rd', {'ordinal': 2}),
    ('acct:culture-core-1', {'treatment': {'textMode': 'blank', 'captionMode': 'none'}}),
])
def test_replay_with_a_different_booking_is_refused(client, page, change):
    body = b'different booking bytes'
    data = booking(body, page=page)
    first = submit(client, body, data, page=page)
    assert first.status_code == 200, first.text
    assert submit(client, body, data, page=page).json() == first.json()
    conflict = submit(client, body, {**data, **change}, page=page)
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()['detail'] == 'finished_clip_booking_conflict'
    read = client.get('/v1/finished-clips/' + data['bookedSha256'], headers={
        'Authorization': 'Bearer test-token', 'X-RT-Page-Id': page})
    assert read.json() == first.json()


def test_replay_with_another_idempotency_key_is_refused(client):
    body = b'another key bytes'
    data = booking(body)
    first = submit(client, body, data)
    assert first.status_code == 200
    conflict = submit(client, body, data, key='another-request')
    assert conflict.status_code == 409
    assert conflict.json()['detail'] == 'finished_clip_booking_conflict'
    read = client.get('/v1/finished-clips/' + data['bookedSha256'], headers={
        'Authorization': 'Bearer test-token', 'X-RT-Page-Id': data['pageId']})
    assert read.json() == first.json()


def test_present_malformed_time_and_audio_refused(client):
    body = b'bad-time'
    for value in ('invalid', '2026-11-16T11:00:00', None):
        assert submit(client, body, booking(body, bookedDateTime=value)).status_code == 400
    assert submit(client, body, booking(body, hasAudio=True)).status_code == 400
    assert submit(client, body, booking(body, page='acct:culture-core-1', hasAudio=True), page='acct:culture-core-1').status_code == 400


def test_custody_scope():
    assert finished_clips._booked('acct:burnt-mill-rd', '3fc6a5414216274fc6bc0d8eb78757516782f453e4120356379fbb0344779a43')
    assert not finished_clips._booked('acct:other', '3fc6a5414216274fc6bc0d8eb78757516782f453e4120356379fbb0344779a43')


def test_unbooked_sha_refused_at_route(client, monkeypatch):
    monkeypatch.setattr(finished_clips, '_booked', REAL_BOOKED)
    body = b'non-custody synthetic bytes'
    response = submit(client, body, booking(body))
    assert response.status_code == 400
    assert response.json()['detail'] == 'clip_not_booked'


def _assert_probe_intake_download_and_readback(client, monkeypatch, body: bytes) -> None:
    monkeypatch.setattr(finished_clips, '_probe', REAL_PROBE)
    data = booking(body, ordinal=1)
    del data['bookedDateTime']
    response = submit(client, body, data)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt['provenance'] == 'finished_clip_booked'
    assert receipt['booking']['ordinal'] == 1
    assert 'bookedDateTime' not in receipt['booking']
    media = receipt['media']
    assert media['hasAudio'] is False
    assert media['codec'] == 'h264'
    assert media['width'] == 1080 and media['height'] == 1920
    assert 5 <= media['durationSeconds'] <= 30
    sha = data['bookedSha256']
    assert sha == hashlib.sha256(body).hexdigest()
    headers = {'Authorization': 'Bearer test-token', 'X-RT-Page-Id': data['pageId']}
    read = client.get(f'/v1/finished-clips/{sha}', headers=headers)
    assert read.status_code == 200
    assert read.json() == receipt
    download = client.get(f'/v1/finished-clips/{sha}/download', headers=headers)
    assert download.status_code == 200
    assert download.content == body
    anonymous = client.get(
        f'/v1/finished-clips/{sha}/download', headers={'X-RT-Page-Id': data['pageId']})
    assert anonymous.status_code == 401


def test_real_silent_clip_probe_and_ordinal_intake(client, monkeypatch):
    """Real ffprobe and ordinal intake of the committed silent fixture.

    The fixture sha is not the booked custody body. This test does not prove
    those custody bytes.
    """
    body = FIXTURE.read_bytes()
    digest = hashlib.sha256(body).hexdigest()
    assert digest == FIXTURE_SHA
    assert digest != CUSTODY_SHA
    assert not REAL_BOOKED(booking(body)['pageId'], digest)
    _assert_probe_intake_download_and_readback(client, monkeypatch, body)


@pytest.mark.finished_clip_custody
def test_booked_custody_clip_matches_its_sha(client, monkeypatch, request):
    resolution = _resolve_custody_clip(os.environ, request.config.option.markexpr or '')
    if resolution.skip:
        pytest.skip(resolution.skip)
    if resolution.failure:
        pytest.fail(resolution.failure)
    assert hashlib.sha256(resolution.body).hexdigest() == CUSTODY_SHA
    monkeypatch.setattr(finished_clips, '_booked', REAL_BOOKED)
    _assert_probe_intake_download_and_readback(client, monkeypatch, resolution.body)


def test_orphan_video_retry_completes_receipt(client, monkeypatch):
    body = b'orphan video bytes'
    data = booking(body)
    save = finished_clips.atomic_save
    calls = 0
    def fail_once(path, receipt):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError('simulated receipt write failure')
        return save(path, receipt)
    monkeypatch.setattr(finished_clips, 'atomic_save', fail_once)
    with pytest.raises(OSError):
        submit(client, body, data)
    assert submit(client, body, data).status_code == 200


@pytest.mark.parametrize('change,body,page,status', [
    ({'pageId': 'acct:culture-core-1'}, b'first', 'acct:burnt-mill-rd', 400),
    ({'bookedSha256': '0' * 64}, b'first', 'acct:burnt-mill-rd', 422),
    ({'bytes': 3}, b'first', 'acct:burnt-mill-rd', 422),
    ({'hasAudio': True}, b'first', 'acct:burnt-mill-rd', 400),
])
def test_refuses_mismatch(client, change, body, page, status):
    assert submit(client, body, booking(body, **change), page=page).status_code == status


def test_replay_different_bytes_and_media_failure(client, monkeypatch):
    body = b'original'
    data = booking(body)
    assert submit(client, body, data).status_code == 200
    assert submit(client, b'changed!', data).status_code == 422
    monkeypatch.setattr(finished_clips, '_probe', lambda path, audio: (_ for _ in ()).throw(HTTPException(422, 'media_video_mismatch')))
    assert submit(client, b'new body', booking(b'new body')).status_code == 422


def _post(client, content, data, headers=None):
    all_headers = {
        'Authorization': 'Bearer test-token', 'X-RT-Page-Id': 'acct:burnt-mill-rd',
        'Idempotency-Key': 'request-1', 'X-RT-Finished-Clip-Booking': json.dumps(data),
    }
    all_headers.update(headers or {})
    return client.post('/v1/finished-clips', content=content, headers=all_headers)


def _stored(tmp_path, body, page='acct:burnt-mill-rd'):
    sha = hashlib.sha256(body).hexdigest()
    folder = tmp_path / hashlib.sha256(page.encode()).hexdigest()
    return sha, folder / f'{sha}.json', folder / f'{sha}.mp4'


def test_streamed_body_over_cap_is_refused_without_content_length(client, monkeypatch, tmp_path):
    monkeypatch.setattr(finished_clips, 'MAX_BYTES', 16)
    body = b'x' * 17
    data = booking(body, bytes=16)

    def pieces():  # a generator body is sent chunked: no Content-Length to pre-check
        for start in range(0, len(body), 4):
            yield body[start:start + 4]

    response = _post(client, pieces(), data)
    assert response.status_code == 413
    assert response.json()['detail'] == 'clip_too_large'
    assert not list(tmp_path.rglob('*.mp4')) and not list(tmp_path.rglob('*.json'))


def test_streamed_cap_counts_bytes_not_the_declared_length(client, monkeypatch):
    monkeypatch.setattr(finished_clips, 'MAX_BYTES', 16)
    body = b'x' * 17
    # A Content-Length under the cap does not license a longer body.
    response = _post(client, body, booking(body, bytes=16), headers={'Content-Length': '16'})
    assert response.status_code == 413
    assert response.json()['detail'] == 'clip_too_large'
    # A body of exactly the cap, streamed in pieces, is accepted.
    exact = b'y' * 16
    assert _post(client, iter([exact[:8], exact[8:]]), booking(exact)).status_code == 200


def test_content_length_over_cap_is_refused_before_reading(client, monkeypatch, tmp_path):
    monkeypatch.setattr(finished_clips, 'MAX_BYTES', 16)
    body = b'x' * 17
    response = _post(client, body, booking(body, bytes=16))
    assert response.status_code == 413
    assert response.json()['detail'] == 'clip_too_large'
    assert not list(tmp_path.rglob('*.mp4'))


def test_invalid_content_length_is_refused(client):
    body = b'small body'
    response = _post(client, body, booking(body), headers={'Content-Length': 'abc'})
    assert response.status_code == 400
    assert response.json()['detail'] == 'content_length_invalid'


def test_replay_after_stored_video_overwritten_is_a_storage_mismatch(client, tmp_path):
    body = b'original clip bytes'
    data = booking(body)
    assert submit(client, body, data).status_code == 200
    sha, receipt, video = _stored(tmp_path, body)
    video.write_bytes(b'something else!!!!')
    receipt_before = receipt.read_bytes()
    response = submit(client, body, data)
    assert response.status_code == 409
    assert response.json()['detail'] == 'finished_clip_storage_mismatch'
    assert receipt.read_bytes() == receipt_before
    assert video.read_bytes() == b'something else!!!!'
    # Same-size substitution is caught by the hash, not only by the size.
    video.write_bytes(b'z' * len(body))
    assert submit(client, body, data).status_code == 409
    assert video.read_bytes() == b'z' * len(body)
    assert receipt.read_bytes() == receipt_before


def test_orphan_video_with_other_bytes_is_refused(client, tmp_path):
    body = b'booked clip bytes'
    sha, receipt, video = _stored(tmp_path, body)
    video.parent.mkdir(parents=True)
    video.write_bytes(b'q' * len(body))  # renamed video, receipt never written
    response = submit(client, body, booking(body))
    assert response.status_code == 409
    assert response.json()['detail'] == 'finished_clip_storage_mismatch'
    assert not receipt.exists()
    assert video.read_bytes() == b'q' * len(body)
    assert not list(video.parent.glob('*.part'))


def test_download_after_stored_video_overwritten_is_a_storage_mismatch(client, tmp_path):
    body = b'download me'
    assert submit(client, body, booking(body)).status_code == 200
    sha, receipt, video = _stored(tmp_path, body)
    headers = {'Authorization': 'Bearer test-token', 'X-RT-Page-Id': 'acct:burnt-mill-rd'}
    ok = client.get(f'/v1/finished-clips/{sha}/download', headers=headers)
    assert ok.status_code == 200 and ok.content == body
    video.write_bytes(b'tampered!!!')
    response = client.get(f'/v1/finished-clips/{sha}/download', headers=headers)
    assert response.status_code == 409
    assert response.json()['detail'] == 'finished_clip_storage_mismatch'


def test_authentication_required(client):
    body = b'private bytes'
    response = client.post('/v1/finished-clips', content=body, headers={
        'X-RT-Page-Id': 'acct:burnt-mill-rd', 'Idempotency-Key': 'request-1',
        'X-RT-Finished-Clip-Booking': json.dumps(booking(body)),
    })
    assert response.status_code == 401


def test_the_committed_silent_fixture_is_described_and_is_not_custody():
    note = FIXTURE_NOTE.read_text(encoding='utf-8')
    assert FIXTURE.name in note
    assert FIXTURE_SHA in note
    assert CUSTODY_SHA in note
    assert 'does not prove' in note
    assert 'silent' in note.lower()
    assert 'no audio' in note.lower()
    assert '1080x1920' in note
    assert 'H.264' in note
    body = FIXTURE.read_bytes()
    assert hashlib.sha256(body).hexdigest() == FIXTURE_SHA
    assert FIXTURE_SHA != CUSTODY_SHA


def test_the_opt_in_marker_is_registered(pytestconfig):
    names = [line.split(':', 1)[0].strip() for line in pytestconfig.getini('markers')]
    assert MARKER in names


def test_the_custody_command_is_documented():
    guide = (_ROOT / 'AGENTS.md').read_text(encoding='utf-8')
    compact_guide = ' '.join(guide.split())
    assert ' '.join(CUSTODY_COMMAND.split()) in compact_guide
    assert MARKER in guide and ENV in guide and CUSTODY_SHA in guide
    assert 'does not prove' in guide
    assert CUSTODY_COMMAND in __doc__


def test_the_custody_check_carries_the_opt_in_marker():
    marks = getattr(test_booked_custody_clip_matches_its_sha, 'pytestmark', [])
    if not isinstance(marks, list):
        marks = [marks]
    assert any(mark.name == MARKER for mark in marks)


def test_default_run_skips_and_names_the_command():
    resolution = _resolve_custody_clip({}, '')
    assert resolution.failure == '' and resolution.body == b''
    assert MARKER in resolution.skip
    assert CUSTODY_COMMAND in resolution.skip
    assert CUSTODY_SHA in resolution.skip
    assert 'does not prove' in resolution.skip


def test_selecting_the_marker_without_a_directory_fails():
    resolution = _resolve_custody_clip({}, MARKER)
    assert resolution.skip == '' and resolution.body == b''
    assert f'{ENV} is not set' in resolution.failure
    assert CUSTODY_COMMAND in resolution.failure
    assert CUSTODY_SHA in resolution.failure


def test_excluding_the_marker_does_not_opt_in():
    resolution = _resolve_custody_clip({}, f'not {MARKER}')
    assert resolution.failure == ''
    assert resolution.skip


@pytest.mark.parametrize('markexpr', [
    'not slow',
    'not integration',
    'not slow and not integration',
    'slow or not slow',
])
def test_an_unrelated_marker_filter_keeps_the_unconfigured_skip(markexpr):
    resolution = _resolve_custody_clip({}, markexpr)
    assert resolution.failure == ''
    assert MARKER in resolution.skip
    assert CUSTODY_COMMAND in resolution.skip
    assert 'is not set' not in resolution.skip


@pytest.mark.parametrize('markexpr', [
    f'{MARKER} and not slow',
    f'{MARKER} or slow',
    f'({MARKER})',
])
def test_an_expression_that_needs_the_marker_fails_without_a_directory(markexpr):
    resolution = _resolve_custody_clip({}, markexpr)
    assert resolution.skip == ''
    assert f'{ENV} is not set' in resolution.failure
    assert CUSTODY_COMMAND in resolution.failure


def test_a_blank_custody_dir_is_unset():
    resolution = _resolve_custody_clip({ENV: '  \n'}, '')
    assert resolution.failure == ''
    assert resolution.skip
    assert CUSTODY_COMMAND in resolution.skip


def test_a_tilde_custody_dir_is_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    missing = tmp_path / 'custody'
    resolution = _resolve_custody_clip({ENV: '~/custody'}, '')
    assert resolution.skip == ''
    assert 'is not a directory' in resolution.failure
    assert str(missing) in resolution.failure


def test_a_missing_configured_directory_fails(tmp_path):
    missing = tmp_path / 'custody'
    resolution = _resolve_custody_clip({ENV: str(missing)}, '')
    assert 'is not a directory' in resolution.failure
    assert str(missing) in resolution.failure
    assert resolution.skip == '' and resolution.body == b''


def test_a_file_configured_as_the_directory_fails(tmp_path):
    path = tmp_path / 'not-a-dir'
    path.write_bytes(b'x')
    resolution = _resolve_custody_clip({ENV: str(path)}, '')
    assert 'is not a directory' in resolution.failure
    assert str(path) in resolution.failure
    assert resolution.skip == ''


def test_a_configured_directory_missing_the_clip_fails(tmp_path):
    clip = tmp_path / f'{CUSTODY_SHA}.mp4'
    resolution = _resolve_custody_clip({ENV: str(tmp_path)}, '')
    assert 'missing' in resolution.failure
    assert str(clip) in resolution.failure
    assert CUSTODY_SHA in resolution.failure
    assert resolution.skip == '' and resolution.body == b''


def test_a_configured_clip_path_that_is_a_directory_fails(tmp_path):
    clip = tmp_path / f'{CUSTODY_SHA}.mp4'
    clip.mkdir()
    resolution = _resolve_custody_clip({ENV: str(tmp_path)}, '')
    assert 'missing' in resolution.failure
    assert str(clip) in resolution.failure
    assert resolution.skip == '' and resolution.body == b''


def test_an_unreadable_configured_clip_fails(tmp_path):
    if os.geteuid() == 0:
        pytest.skip('root reads chmod 000 files')
    clip = tmp_path / f'{CUSTODY_SHA}.mp4'
    clip.write_bytes(b'hidden')
    clip.chmod(0)
    try:
        resolution = _resolve_custody_clip({ENV: str(tmp_path)}, '')
        assert 'could not be read' in resolution.failure
        assert str(clip) in resolution.failure
        assert resolution.skip == '' and resolution.body == b''
    finally:
        clip.chmod(0o644)


@pytest.mark.parametrize('body', [b'', b'not-custody'])
def test_a_configured_clip_with_other_bytes_fails(tmp_path, body):
    clip = tmp_path / f'{CUSTODY_SHA}.mp4'
    clip.write_bytes(body)
    resolution = _resolve_custody_clip({ENV: str(tmp_path)}, '')
    digest = hashlib.sha256(body).hexdigest()
    assert resolution.skip == '' and resolution.body == b''
    assert digest in resolution.failure
    assert CUSTODY_SHA in resolution.failure
    assert 'does not prove' in resolution.failure


def test_the_committed_fixture_is_not_accepted_as_custody(tmp_path):
    clip = tmp_path / f'{CUSTODY_SHA}.mp4'
    clip.write_bytes(FIXTURE.read_bytes())
    resolution = _resolve_custody_clip({ENV: str(tmp_path)}, '')
    assert resolution.skip == '' and resolution.body == b''
    assert FIXTURE_SHA in resolution.failure
    assert CUSTODY_SHA in resolution.failure
    assert 'does not prove' in resolution.failure


def _run_custody_test(env: dict[str, str], *extra: str) -> subprocess.CompletedProcess[str]:
    child_env = os.environ.copy()
    child_env.pop(ENV, None)
    child_env.pop('PYTEST_ADDOPTS', None)
    child_env.update(env)
    return subprocess.run(
        [sys.executable, '-m', 'pytest', '-q', '-rs', '-p', 'no:cacheprovider', CUSTODY_TEST, *extra],
        cwd=_ROOT,
        env=child_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def test_an_unconfigured_pytest_run_skips_the_custody_check():
    proc = _run_custody_test({})
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert '1 skipped' in combined
    assert CUSTODY_COMMAND in combined
    assert 'SKIPPED' in combined


def test_a_marker_only_pytest_run_fails_when_the_directory_is_unset():
    proc = _run_custody_test({}, '-m', MARKER)
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, combined
    assert f'{ENV} is not set' in combined
    assert '1 failed' in combined
    assert '1 error' not in combined


def test_an_unrelated_exclusion_pytest_run_skips_when_the_directory_is_unset():
    proc = _run_custody_test({}, '-m', 'not slow')
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert '1 skipped' in combined
    assert CUSTODY_COMMAND in combined
    assert f'{ENV} is not set' not in combined
    assert 'failed' not in combined.lower()


def test_a_configured_pytest_run_fails_for_a_missing_clip(tmp_path):
    proc = _run_custody_test({ENV: str(tmp_path)})
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, combined
    assert 'missing' in combined
    assert CUSTODY_SHA in combined
    assert '1 failed' in combined
    assert 'skipped' not in combined.lower()
