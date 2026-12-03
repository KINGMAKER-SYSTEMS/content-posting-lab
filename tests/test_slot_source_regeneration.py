"""Exact original-master slot-source repair: wire, authority, queue and render.

The retired-master and foreign-page checks need a captured production parent,
its registered recipe and that parent's Master Pages intent. Those records are
not in this repo, and a synthetic job is not that evidence. Opt in with the
``captured_parent_authority`` marker and the ``real_authority`` fixture:

    CONTENT_LAB_CAPTURED_PARENT_AUTHORITY=/path/to/capture pytest -q -m captured_parent_authority tests/test_slot_source_regeneration.py

``CONTENT_LAB_CAPTURED_PARENT_AUTHORITY`` is a directory containing
``parent-source.json`` (a job store whose ``jobs`` object includes
``cpl-dc0287c3a8d95056``) and ``registered-recipes.json`` (a ``records``
object). One ``registeredRecord`` must match that parent's publication
identity (``recipePublicationPageId`` or ``pageId``, recipe, engine and
version). The parent must be completed, carry a resolvable Master Pages
intent, and name one clip sha256 plus a ``sourceCuts`` list.

Unset, the two checks skip and name that command. ``-m captured_parent_authority``
without the variable fails, and so does any mark expression that selects those
tests only because they carry the marker. A filter that matches them for
another reason, such as ``-m 'not slow'``, keeps the skip. When the variable
is set, a missing directory or either missing file fails and names the path.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
from _pytest.mark.expression import Expression

import routers.control_plane as cp
from services import post_render_jobs as jobs
from services import slot_source_regeneration as regen
from services.master_pages_contract import exact_intent
from services.post_render import sha256
from services.source_treatment import normalized_visual_treatment
from tests.test_control_plane_source_execution import (  # noqa: F401  (pytest fixtures)
    PAGE_ID, _probe_duration, headers, job_body, lab, publication,
)
from tests.source_dna_fixture import isolate_source_dna_registry
from tests.test_post_render import NOW, STYLE, request as render_request
from tests.test_post_render_jobs import client_for, submission


@pytest.fixture(autouse=True)
def _isolated_source_dna(monkeypatch, tmp_path):
    """Retired chase/BTL libraries are deleted, so source-dna tests run against
    an isolated copy of the registry plus the non-retired dirt-bike fixture."""
    isolate_source_dna_registry(monkeypatch, tmp_path)


@pytest.fixture(autouse=True)
def _reset_layer_b_probe_breaker():
    cp._layer_b_probe_unreadable_count = 0
    cp._layer_b_probe_unreadable_times.clear()
    cp._layer_b_probe_unreadable_tripped = False


TOKEN = "only-this-test-service-token"
PARENT_GRADE = {"brightness": 0.7}
DESIRED_GRADE = {"brightness": 0.5}
DESIRED_CROP = {"zoom": 1.63, "focusX": 0.5, "focusY": 0.5}
WINDOW_START_MS, WINDOW_DURATION_MS = 4_000, 6_000
TREATMENT_KEYS = ("filters", "clipSpeed", "clipCrop")


def graded_publication(brightness, version="dossier-slotrepair0000"):
    """The registered page recipe with one real grade (never relabelled later)."""
    import hashlib

    payload = publication(recipe_version=version)
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["renderTreatment"]["filters"] = dict(brightness)
    canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    payload["recipeSpecCanonical"] = canonical
    payload["recipeSpecHash"] = "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()
    return payload


def _visual(filters, crop=None, speed=1.0):
    return normalized_visual_treatment({
        "filters": dict(filters), "clipSpeed": speed, "clipCrop": crop or DESIRED_CROP,
    })


def _treatments():
    desired = _visual(DESIRED_GRADE)
    actual = _visual(PARENT_GRADE)
    desired_json = json.dumps(desired, sort_keys=True, separators=(",", ":"))
    actual_json = json.dumps(actual, sort_keys=True, separators=(",", ":"))
    return {
        # The stored request asks for .5; the delivered source bytes are .7.
        "render_treatment_json": desired_json,
        "treatment_sha256": sha256(desired_json.encode()),
        "source_visual_treatment_json": actual_json,
        "source_visual_treatment_sha256": sha256(actual_json.encode()),
    }


def _write_master(path: Path) -> Path:
    """15 s of light gray with black marker bands at the planned window's ends."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg/ffprobe are required for real render proof")
    overlay = (
        "[1:v]format=rgba,colorchannelmixer=aa=0.999[mark];"
        "[0:v][mark]overlay=enable='between(t,4,4.4)+between(t,9.6,10)'"
    )
    subprocess.run([
        "ffmpeg", "-nostdin", "-y", "-v", "error",
        "-f", "lavfi", "-i", "color=c=0xE6E6E6:s=320x568:rate=30",
        "-f", "lavfi", "-i", "color=c=black:s=320x568:rate=30",
        "-filter_complex", overlay, "-t", "15",
        "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
        "-pix_fmt", "yuv420p", "-r", "30", str(path),
    ], check=True, capture_output=True, text=True, timeout=120)
    return path


def _frame_mean(path: Path, seconds: float) -> float:
    completed = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(path),
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        check=True, capture_output=True, timeout=60,
    )
    pixels = completed.stdout
    assert pixels, "no frame decoded"
    return sum(pixels) / len(pixels)


@pytest.fixture
def source_parent(lab, monkeypatch, tmp_path):
    """A completed parent generation job produced by the real source executor."""
    client, _cp_tmp, _started = lab
    master = _write_master(tmp_path / "master.mp4")
    payload = graded_publication(PARENT_GRADE)
    assert client.post(
        "/api/control-plane/v1/recipes", json=payload,
        headers=headers("slot-repair-register"),
    ).status_code == 200
    response = client.post(
        "/api/control-plane/v1/jobs", json=job_body(1, payload),
        headers=headers("slot-repair-parent"),
    )
    assert response.status_code == 200, response.text
    job_id = response.json()["jobId"]
    store = cp._load_jobs()
    for cut in store["jobs"][job_id]["sourceCuts"]:
        cut.update({
            "slotId": f"{cut['masterSha256']}:{WINDOW_START_MS}:{WINDOW_DURATION_MS}",
            "libraryStartMs": WINDOW_START_MS,
            "startMs": WINDOW_START_MS,
            "durationMs": WINDOW_DURATION_MS,
        })
    cp.atomic_save(cp._jobs_path(), store)

    async def cached_source(*_args):
        return master

    monkeypatch.setattr(cp, "_cached_source_master", cached_source)
    import asyncio

    asyncio.run(cp._run_dossier_source(job_id))
    job = cp._load_jobs()["jobs"][job_id]
    assert job["status"] == "completed", job.get("error")
    clip = Path(job["artifactRoot"]) / job["clips"][0]["path"]
    return {
        "client": client, "job": job, "job_id": job_id, "clip": clip,
        "master": master, "master_pages_root": cp._generation_root(),
    }


@pytest.fixture(autouse=True)
def offline_shipstream_manifest(monkeypatch):
    import services.shipstream_source_manifest as source_manifest

    def unreachable(_url):
        raise source_manifest.ShipStreamSourceUnavailable("ShipStream vault is offline in tests")

    monkeypatch.setattr(source_manifest, "_fetch_manifest", unreachable)


def _wire_treatment(filters, crop):
    """The complete stored request treatment (caption style is not source treatment)."""
    return {"stylePreset": "treated-source-test", "filters": dict(filters),
            "captionStyle": STYLE, "clipSpeed": 1.0, "clipCrop": dict(crop)}


def _submission(source_sha, page_id=PAGE_ID):
    """The real Worker-sent submission shape, bound to one delivered source SHA."""
    from services.post_render import PostRenderRequest

    request_treatment = _wire_treatment(DESIRED_GRADE, DESIRED_CROP)
    treatment = json.dumps(request_treatment, sort_keys=True, separators=(",", ":"))
    visual = json.dumps(normalized_visual_treatment(
        _wire_treatment(PARENT_GRADE, DESIRED_CROP)), sort_keys=True, separators=(",", ":"))
    payload = {
        "schema": "content-lab.post-render-request.v1",
        # The slot identity is unique per source fixture: a different source is
        # a different slot, exactly as the Worker's immutable slot payload is.
        "slot_id": f"slot:slotrepair-{source_sha[:12]}", "slot_payload_sha256": "b" * 64,
        "page_id": page_id,
        "program_id": "playlist:fixture", "device_serial": "fixture-only",
        "account": "fixture.account", "source_sha256": source_sha,
        "caption": "already treated", "caption_sha256": sha256(b"already treated"),
        "render_treatment_json": treatment, "treatment_sha256": sha256(treatment.encode()),
        "source_visual_treatment_json": visual,
        "source_visual_treatment_sha256": sha256(visual.encode()),
        "renderer_id": "content-lab.prepared-post", "renderer_version": "1",
        "created_at_ms": NOW - 1000,
    }
    slot = {"schema_version": 4, "slot_id": payload["slot_id"], "page_id": payload["page_id"],
            "handle": payload["account"], "asset": {"sha256": source_sha},
            "device_hint": {"device_serial": payload["device_serial"]},
            "caption": {"text": payload["caption"]},
            "render_treatment": request_treatment}
    raw = json.dumps(slot, separators=(",", ":"))
    payload["slot_payload_sha256"] = sha256(raw.encode())
    request = PostRenderRequest.model_validate(payload)
    return jobs.RenderJobSubmission.model_validate({
        "schema": jobs.JOB_SCHEMA, "request": request, "slot_payload_json": raw,
        "source_provenance": {
            "schema": "posting-source-treatment/v1",
            "source_sha256": request.source_sha256,
            "source_visual_treatment_sha256": request.source_visual_treatment_sha256,
            "provenance_id": "generation:slot-source-repair-fixture",
        },
    })


def _prepared(worker, source_sha, page_id=PAGE_ID):
    """Submit the stored prepared-post request that needs a source regeneration."""
    created = worker.enqueue(
        _submission(source_sha, page_id), f"prepared-slot-repair-{source_sha[:8]}")
    assert created["state"] == "regeneration_needed", created
    assert created["attempts"] == 0
    return created


def _post(worker, monkeypatch):
    return client_for(worker, monkeypatch)


def _repair_headers(job_id, *, page_id=PAGE_ID, parent_id="cpl0000000000000000", key="slot-repair-command-1"):
    return {
        "Authorization": f"Bearer {TOKEN}", "X-RT-Page-Id": page_id,
        "Idempotency-Key": key,
    }, {"schema": regen.REQUEST_SCHEMA, "parent_generation_job_id": parent_id}


def test_regenerate_source_route_requires_auth_page_and_closed_body(source_parent, tmp_path, monkeypatch):
    worker = jobs.PostRenderJobs(tmp_path / "post", fetcher=lambda *_: pytest.fail("no media IO"),
                                clock_ms=lambda: NOW)
    client = _post(worker, monkeypatch)
    prepared = _prepared(worker, source_parent["job"]["clips"][0]["sha256"])
    url = f"/api/control-plane/v1/post-renders/{prepared['id']}/regenerate-source"
    good_headers, body = _repair_headers(prepared["id"], parent_id=source_parent["job_id"])

    assert client.post(url, json=body, headers={**good_headers, "Authorization": ""}).status_code == 401
    assert client.post(url, json=body, headers={**good_headers, "X-RT-Page-Id": "tt-other-page"}).status_code == 404
    assert client.post(url, json=body, headers={**good_headers, "Idempotency-Key": ""}).status_code == 400
    assert client.post(url, json={**body, "source_url": "https://example.test/a.mp4"},
                       headers=good_headers).status_code == 422
    assert client.post(url, json={"schema": "content-lab.source-regeneration-request.v0"},
                       headers=good_headers).status_code == 422
    # Never reached the queue: the submission stays exactly as the Worker sent it.
    assert worker.status(prepared["id"])["state"] == "regeneration_needed"
    assert regen.pending_command(worker._row(prepared["id"])) is None


@pytest.mark.parametrize("case", [
    "foreign_page", "not_completed", "source_hash", "forged_cut", "two_clips", "no_provenance",
])
def test_regenerate_source_refuses_unprovable_parent_before_media_io(
    source_parent, tmp_path, monkeypatch, case,
):
    worker = jobs.PostRenderJobs(tmp_path / "post", fetcher=lambda *_: pytest.fail("no media IO"),
                                clock_ms=lambda: NOW, source_regenerator=fail_regenerator)
    client = _post(worker, monkeypatch)
    parent_id = source_parent["job_id"]
    source_sha = source_parent["job"]["clips"][0]["sha256"]
    prepared = _prepared(worker, source_sha)
    store = cp._load_jobs()
    parent = store["jobs"][parent_id]
    if case == "not_completed":
        parent["status"] = "failed"
        parent["error"] = "provider_generation_failed"
        cp.atomic_save(cp._jobs_path(), store)
    elif case == "forged_cut":
        parent["clips"][0]["source"]["cutWindow"]["libraryStartMs"] = WINDOW_START_MS + 500
        parent["clips"][0]["source"]["cutWindow"]["libraryEndMs"] = (
            WINDOW_START_MS + 500 + WINDOW_DURATION_MS)
        cp.atomic_save(cp._jobs_path(), store)
    elif case == "two_clips":
        parent["clips"].append(dict(parent["clips"][0]))
        cp.atomic_save(cp._jobs_path(), store)
    elif case == "no_provenance":
        parent["clips"][0].pop("source")
        cp.atomic_save(cp._jobs_path(), store)
    expected_page = "tt-other-page" if case == "foreign_page" else PAGE_ID
    if case == "source_hash":
        prepared = _prepared(worker, "b" * 64, page_id=PAGE_ID)
    headers_now, body = _repair_headers(prepared["id"], page_id=expected_page, parent_id=parent_id)
    response = client.post(
        f"/api/control-plane/v1/post-renders/{prepared['id']}/regenerate-source",
        json=body, headers=headers_now,
    )
    if case == "foreign_page":
        assert response.status_code == 404
    else:
        assert response.status_code == 409, response.text
        assert response.json()["detail"].startswith("source_regeneration_")
    row = worker._row(prepared["id"])
    assert row["state"] == "regeneration_needed"
    assert row["attempts"] == 0
    assert regen.pending_command(row) is None


class FailRenderer:
    def __call__(self, *_args, **_kwargs):
        raise AssertionError("the prepared renderer must never run the source lane")


def fail_regenerator(*_args, **_kwargs):
    raise AssertionError("the source lane must not run for a refused parent")


def fake_regenerator(command, work_dir, *, job_id, attempt_id):
    work_dir.mkdir(parents=True, exist_ok=True)
    path = work_dir / regen.ARTIFACT_NAME
    path.write_bytes(b"repaired:" + job_id.encode() + b":" + attempt_id.encode())
    digest = sha256(path.read_bytes())
    return {
        "schema": regen.ENVELOPE_SCHEMA,
        "receipt": {
            "schema": regen.RECEIPT_SCHEMA,
            "regeneration_job_id": job_id,
            "attempt_id": attempt_id,
            "page_id": command["pageId"],
            "slot_id": command["slotId"],
            "slot_payload_sha256": command["slotPayloadSha256"],
            "parent_generation_job_id": command["parentGenerationJobId"],
            "parent_source_sha256": command["parentSourceSha256"],
            "parent_recipe_id": command["parentRecipeId"],
            "parent_recipe_version": command["parentRecipeVersion"],
            "master_sha256": command["master"]["sha256"],
            "source_library_id": command["sourceLibraryId"],
            "source_library_version": command["sourceLibraryVersion"],
            "cut": dict(command["cut"]),
            "visual_treatment_json": command["requestedVisualJson"],
            "visual_treatment_sha256": command["requestedVisualSha256"],
            "source_sha256": digest,
            "completed_at_ms": NOW,
        },
        "artifact": {
            "sha256": digest,
            "byte_length": path.stat().st_size,
            "object_key": regen.object_key(job_id, attempt_id),
            "mime_type": regen.ARTIFACT_MIME_TYPE,
            "width": 1080, "height": 1920, "duration_ms": WINDOW_DURATION_MS,
        },
    }


def _queued_worker(tmp_path, monkeypatch, source_parent, *, regenerator=fake_regenerator):
    worker = jobs.PostRenderJobs(
        tmp_path / "post", renderer=FailRenderer(),
        fetcher=lambda *_: pytest.fail("the prepared source grant must not be fetched"),
        clock_ms=lambda: NOW, source_regenerator=regenerator,
    )
    client = _post(worker, monkeypatch)
    prepared = _prepared(worker, source_parent["job"]["clips"][0]["sha256"])
    headers_now, body = _repair_headers(prepared["id"], parent_id=source_parent["job_id"])
    response = client.post(
        f"/api/control-plane/v1/post-renders/{prepared['id']}/regenerate-source",
        json=body, headers=headers_now,
    )
    assert response.status_code == 202, response.text
    return worker, client, prepared, headers_now, body


def test_queue_is_atomic_for_one_parent_and_replays_the_same_key(source_parent, tmp_path, monkeypatch):
    worker = jobs.PostRenderJobs(
        tmp_path / "post", renderer=FailRenderer(),
        fetcher=lambda *_: pytest.fail("the prepared source grant must not be fetched"),
        clock_ms=lambda: NOW, source_regenerator=fake_regenerator,
    )
    client = _post(worker, monkeypatch)
    prepared = _prepared(worker, source_parent["job"]["clips"][0]["sha256"])
    url = f"/api/control-plane/v1/post-renders/{prepared['id']}/regenerate-source"
    headers_now, body = _repair_headers(prepared["id"], parent_id=source_parent["job_id"])

    first = client.post(url, json=body, headers=headers_now)
    assert first.status_code == 202, first.text
    assert first.json()["state"] == "queued"
    command = regen.pending_command(worker._row(prepared["id"]))
    assert command["parentGenerationJobId"] == source_parent["job_id"]
    assert command["cut"] == {"start_ms": WINDOW_START_MS,
                              "end_ms": WINDOW_START_MS + WINDOW_DURATION_MS,
                              "duration_ms": WINDOW_DURATION_MS}
    # The immutable submission is untouched and no final render is claimed.
    row = worker._row(prepared["id"])
    stored = json.loads(row["submission_json"])["request"]["render_treatment_json"]
    assert stored == _submission(source_parent["job"]["clips"][0]["sha256"]).request.render_treatment_json
    assert json.loads(stored)["filters"] == DESIRED_GRADE

    replay = client.post(url, json=body, headers=headers_now)
    assert replay.status_code == 202
    assert replay.json()["state"] == "queued"
    other_key = client.post(url, json=body, headers={**headers_now, "Idempotency-Key": "slot-repair-command-2"})
    assert other_key.status_code == 409
    assert other_key.json()["detail"] == "source_regeneration_pending"
    # A provenance revision may not hijack the queued repair.
    with pytest.raises(jobs.RenderJobError) as blocked:
        worker.provide_provenance(prepared["id"], _submission("e" * 64, PAGE_ID))
    assert blocked.value.code == "source_regeneration_pending"
    # Nor may a fresh idempotency key reset the queued repair's attempts.
    with pytest.raises(jobs.RenderJobError) as reset:
        worker.enqueue(_submission(source_parent["job"]["clips"][0]["sha256"], PAGE_ID),
                       "fresh-key-must-not-reset")
    assert reset.value.code == "source_regeneration_pending"


def test_completed_repair_serves_exact_source_bytes_and_stays_regeneration_needed(
    source_parent, tmp_path, monkeypatch,
):
    worker, client, prepared, headers_now, _body = _queued_worker(
        tmp_path, monkeypatch, source_parent)
    assert worker.run_one()
    job = worker.status(prepared["id"])
    assert job["state"] == "regeneration_needed"
    assert "artifacts" not in job and "final_sha256" not in job
    envelope = job["source_regeneration"]
    assert envelope["schema"] == regen.ENVELOPE_SCHEMA
    receipt = envelope["receipt"]
    assert receipt["parent_generation_job_id"] == source_parent["job_id"]
    assert receipt["parent_recipe_id"] == "pov-dirt-bike:master"
    assert receipt["master_sha256"] == source_parent["job"]["clips"][0]["source"]["master"]["sha256"]
    assert receipt["cut"]["start_ms"] == WINDOW_START_MS

    download = client.get(
        f"/api/control-plane/v1/post-renders/{prepared['id']}/artifacts/source",
        headers=headers_now,
    )
    assert download.status_code == 200
    assert download.headers["content-type"] == "video/mp4"
    assert sha256(download.content) == envelope["artifact"]["sha256"]
    assert len(download.content) == envelope["artifact"]["byte_length"]
    # A restart whose state write never landed resumes the same attempt from its
    # already-published envelope instead of rendering the master again.
    calls = []
    real = worker.source_regenerator

    def counting(command, work_dir, *, job_id, attempt_id):
        calls.append(attempt_id)
        return real(command, work_dir, job_id=job_id, attempt_id=attempt_id)

    worker.source_regenerator = counting
    row = worker._row(prepared["id"])
    with worker._db() as db:
        db.execute("UPDATE jobs SET state='running',available_at_ms=?,updated_at_ms=? WHERE id=?",
                   (NOW - 1, NOW, prepared["id"]))
        db.execute("UPDATE attempts SET state='running',ended_at_ms=NULL WHERE id=?", (row["attempt_id"],))
    assert worker.run_one()
    assert calls == []
    resumed = worker.status(prepared["id"])
    assert resumed["state"] == "regeneration_needed"
    assert resumed["source_regeneration"] == envelope
    bad = client.get(
        f"/api/control-plane/v1/post-renders/{prepared['id']}/artifacts/source",
        headers={**headers_now, "X-RT-Page-Id": "tt-other-page"},
    )
    assert bad.status_code == 404
    worker.artifact(prepared["id"], "source").write_bytes(b"tampered")
    assert client.get(
        f"/api/control-plane/v1/post-renders/{prepared['id']}/artifacts/source",
        headers=headers_now,
    ).status_code == 409
    assert not worker.run_one()


def test_failed_repair_retains_the_command_for_the_existing_retry_door(
    source_parent, tmp_path, monkeypatch,
):
    calls = []

    def broken(command, work_dir, *, job_id, attempt_id):
        calls.append(attempt_id)
        raise jobs.RenderJobError("source_regeneration_decode_unavailable")

    worker, client, prepared, headers_now, _body = _queued_worker(
        tmp_path, monkeypatch, source_parent, regenerator=broken)
    assert worker.run_one()
    job = worker.status(prepared["id"])
    assert job["state"] == "failed"
    assert job["error_code"] == "source_regeneration_decode_unavailable"
    assert job["retryable"] is True
    assert regen.pending_command(worker._row(prepared["id"])) is not None
    worker.source_regenerator = fake_regenerator
    retried = client.post(
        f"/api/control-plane/v1/post-renders/{prepared['id']}/retry", headers=headers_now)
    assert retried.status_code == 202
    assert worker.run_one()
    assert worker.status(prepared["id"])["state"] == "regeneration_needed"
    assert len(calls) == 1


def test_ordinary_prepared_jobs_never_enter_the_source_lane(tmp_path, monkeypatch):
    rendered = []

    def render(source, output, request, **_kwargs):
        rendered.append(request.slot_id)
        from tests.test_post_render_jobs import _write_fake_render
        _write_fake_render(output, request, clock_ms=lambda: NOW, final=b"final")

    worker = jobs.PostRenderJobs(
        tmp_path / "post", renderer=render,
        fetcher=lambda _request, path: path.write_bytes(b"source"),
        clock_ms=lambda: NOW, source_regenerator=fail_regenerator,
    )
    created = worker.enqueue(submission(), "ordinary-prepared-job")
    assert created["state"] == "queued"
    assert worker.run_one()
    assert worker.status(created["id"])["state"] == "succeeded"
    assert rendered == [created["slot_id"]]
    assert "source_regeneration" not in worker.status(created["id"])


def test_real_repair_cuts_the_same_window_from_the_original_master_once(
    source_parent, tmp_path, monkeypatch, source_loop,
):
    """The delivered bytes are the master window @ .5, never the .7 cut regraded.

    The parent fixture registers a synthetic master, so the bytes here stand in
    for that registered master file: the command's master identity is replaced
    with the fixture file's own SHA/bytes before the cut. The synthetic-parent
    authority tests separately check the registered identity and retirement.
    Captured retired-parent receipts remain historical evidence, not permission
    to regenerate their footage.
    """
    master = source_parent["master"]
    master_sha = sha256(master.read_bytes())
    master_bytes = master.stat().st_size
    clip = source_parent["job"]["clips"][0]
    request = _submission(clip["sha256"], PAGE_ID).request
    command = regen.resolve_parent_authority(
        page_id=PAGE_ID, parent_generation_job_id=source_parent["job_id"], request=request,
    )
    assert command["parentSourceSha256"] == request.source_sha256
    assert command["requestedVisualSha256"] == sha256(command["requestedVisualJson"].encode())
    command["submissionSha256"] = sha256(command["requestedVisualJson"].encode())
    command["master"].update({"sha256": master_sha, "bytes": master_bytes})

    cache = source_parent["master_pages_root"] / "_source_dna"
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    cached = cache / f"{master_sha}.mp4"
    shutil.copyfile(master, cached)
    before = (cached.stat().st_size, sha256(cached.read_bytes()))

    root = tmp_path / "repair"
    work_dir = root / "attempts" / "render_fixture" / ("a" * 32) / "source-regeneration"
    envelope = regen.regenerate(command, work_dir, job_id="render_fixture",
                                attempt_id="a" * 32, clock_ms=lambda: NOW, loop=source_loop)
    artifact, receipt = envelope["artifact"], envelope["receipt"]
    path = regen.artifact_path(root, "render_fixture", "a" * 32)
    assert regen.verify_envelope(envelope, root=root, job_id="render_fixture",
                                 attempt_id="a" * 32) == path
    assert (artifact["width"], artifact["height"]) == (1080, 1920)
    assert abs(artifact["duration_ms"] - WINDOW_DURATION_MS) <= 34
    assert _probe_duration(path) == pytest.approx(6.0, abs=0.05)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
         "-of", "default=nokey=1:noprint_wrappers=1", str(path)],
        check=True, capture_output=True, text=True,
    )
    assert probe.stdout.split() == ["video"], "the repaired clip must be silent"

    # The exact planned window: black marker bands only at 4.0-4.4 s and 9.6-10 s.
    assert _frame_mean(path, 0.2) < 25
    assert _frame_mean(path, 5.8) < 25
    light = _frame_mean(path, 3.0)
    assert 85 <= light <= 120, light
    # The parent cut is the same window graded at .7; regrading it would land far lower.
    parent_light = _frame_mean(source_parent["clip"], 3.0)
    assert parent_light == pytest.approx(153, abs=20), parent_light
    assert parent_light - light > 30

    desired = normalized_visual_treatment(json.loads(receipt["visual_treatment_json"]))
    assert set(desired) == set(TREATMENT_KEYS)
    assert desired["filters"]["brightness"] == 0.5
    assert desired["clipCrop"]["zoom"] == 1.63
    assert receipt["visual_treatment_sha256"] == sha256(receipt["visual_treatment_json"].encode())
    assert receipt["cut"] == {"start_ms": WINDOW_START_MS,
                              "end_ms": WINDOW_START_MS + WINDOW_DURATION_MS,
                              "duration_ms": WINDOW_DURATION_MS}
    assert receipt["source_sha256"] == artifact["sha256"] == sha256(path.read_bytes())
    assert receipt["master_sha256"] == master_sha
    # The verified cache is read-only evidence and is never mutated.
    assert (cached.stat().st_size, sha256(cached.read_bytes())) == before
    # No scratch master survives the attempt.
    assert sorted(entry.name for entry in path.parent.iterdir()) == [regen.ARTIFACT_NAME]


ROOT = Path(__file__).resolve().parents[1]
ENV = "CONTENT_LAB_CAPTURED_PARENT_AUTHORITY"
MARKER = "captured_parent_authority"
SOURCE_FILENAME = "parent-source.json"
RECIPE_FILENAME = "registered-recipes.json"
REAL_PARENT_ID = "cpl-dc0287c3a8d95056"
CAPTURED_RECIPE_ID = "pov-night-core:master"
CAPTURED_COMMAND = (
    "CONTENT_LAB_CAPTURED_PARENT_AUTHORITY=/path/to/capture "
    "pytest -q -m captured_parent_authority tests/test_slot_source_regeneration.py"
)
_CAPTURED_TESTS = (
    "tests/test_slot_source_regeneration.py::"
    "test_real_captured_retired_parent_keeps_history_but_refuses_regeneration",
    "tests/test_slot_source_regeneration.py::test_real_captured_parent_refuses_a_foreign_page",
)


class _CaptureError(Exception):
    """The opt-in capture directory is set and cannot be used."""


@dataclass(frozen=True)
class _CaptureResolution:
    job: dict | None = None
    jobs: dict | None = None
    records: dict | None = None
    failure: str = ""
    skip: str = ""


def _configured_capture_dir(environ: Mapping[str, str]) -> Path | None:
    raw = str(environ.get(ENV, "")).strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _marker_is_the_reason(markexpr: str) -> bool:
    """The expression selects the captured checks only because they carry the marker.

    Pytest ``-m`` keeps every matching test. ``not slow`` matches these checks
    without naming the capture. That incidental match stays a skip when the
    directory is unset. The run fails for a missing directory only when dropping
    this marker would drop the test.
    """
    expr = (markexpr or "").strip()
    if not expr:
        return False
    compiled = Expression.compile(expr)
    carried = frozenset({MARKER})

    def matches(marks: frozenset[str]) -> bool:
        return bool(compiled.evaluate(lambda name, **_kwargs: name in marks))

    return matches(carried) and not matches(frozenset())


def _read_json_object(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise _CaptureError(f"{ENV} could not be read: {path}: {exc}") from exc
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise _CaptureError(f"{ENV} is not JSON: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise _CaptureError(f"{ENV} JSON is not an object: {path}")
    return value


def _publication_identity(job: dict) -> tuple:
    page_id = job.get("recipePublicationPageId") or job.get("pageId")
    return (page_id, job.get("recipeId"), job.get("engine"), job.get("recipeVersion"))


def _matching_records(records: dict, identity: tuple) -> list[dict]:
    matches = []
    for key, row in records.items():
        if not isinstance(row, dict) or not isinstance(row.get("registeredRecord"), dict):
            raise _CaptureError(f"{ENV} records[{key!r}] has no registeredRecord object")
        record = row["registeredRecord"]
        found = (
            record.get("pageId"), record.get("recipeId"),
            record.get("engine"), record.get("recipeVersion"),
        )
        if found == identity:
            matches.append(record)
    return matches


def _require_parent(store: dict, source_path: Path) -> dict:
    jobs_by_id = store.get("jobs")
    if not isinstance(jobs_by_id, dict):
        raise _CaptureError(f"{ENV} parent store has no jobs object: {source_path}")
    job = jobs_by_id.get(REAL_PARENT_ID)
    if not isinstance(job, dict):
        raise _CaptureError(f"{ENV} captured parent {REAL_PARENT_ID} is not in {source_path}")
    if job.get("jobId") != REAL_PARENT_ID:
        raise _CaptureError(
            f"{ENV} captured parent jobId is {job.get('jobId')!r}, expected {REAL_PARENT_ID}"
        )
    if job.get("status") != "completed":
        raise _CaptureError(
            f"{ENV} captured parent {REAL_PARENT_ID} status is {job.get('status')!r}, "
            "expected 'completed'"
        )
    page_id = job.get("pageId")
    if not isinstance(page_id, str) or not page_id.strip():
        raise _CaptureError(f"{ENV} captured parent {REAL_PARENT_ID} has no pageId")
    if exact_intent(
        job.get("masterPages"), job.get("masterPagesHash"), expected_page_id=page_id,
    ) is None:
        raise _CaptureError(
            f"{ENV} captured parent {REAL_PARENT_ID} intent does not resolve for {page_id}"
        )
    clips = job.get("clips")
    if not isinstance(clips, list) or not clips or not isinstance(clips[0], dict):
        raise _CaptureError(f"{ENV} captured parent {REAL_PARENT_ID} has no clip")
    if not isinstance(clips[0].get("sha256"), str) or not clips[0]["sha256"]:
        raise _CaptureError(f"{ENV} captured parent {REAL_PARENT_ID} clip has no sha256")
    if not isinstance(job.get("sourceCuts"), list):
        raise _CaptureError(f"{ENV} captured parent {REAL_PARENT_ID} has no sourceCuts list")
    return job


def _load_capture(directory: Path) -> _CaptureResolution:
    if not directory.exists():
        raise _CaptureError(f"{ENV} directory is not present: {directory}")
    if not directory.is_dir():
        raise _CaptureError(f"{ENV} is not a directory: {directory}")
    source_path = directory / SOURCE_FILENAME
    recipe_path = directory / RECIPE_FILENAME
    absent = [path for path in (source_path, recipe_path) if not path.is_file()]
    if absent:
        listed = ", ".join(str(path) for path in absent)
        raise _CaptureError(f"{ENV} is missing captured input file(s): {listed}")
    store = _read_json_object(source_path)
    recipe_doc = _read_json_object(recipe_path)
    job = _require_parent(store, source_path)
    records = recipe_doc.get("records")
    if not isinstance(records, dict):
        raise _CaptureError(f"{ENV} recipe store has no records object: {recipe_path}")
    identity = _publication_identity(job)
    if not _matching_records(records, identity):
        raise _CaptureError(
            f"{ENV} has no registeredRecord for publication {identity!r}: {recipe_path}"
        )
    return _CaptureResolution(job=job, jobs=store["jobs"], records=records)


def _resolve_captured_parent(environ: Mapping[str, str], markexpr: str) -> _CaptureResolution:
    """Decide what the captured-parent checks should do. The fixture applies it."""
    directory = _configured_capture_dir(environ)
    if directory is None:
        if _marker_is_the_reason(markexpr):
            return _CaptureResolution(failure=(
                f"{ENV} is not set. Marker {MARKER} checks the captured parent "
                f"{REAL_PARENT_ID}, its registered recipe and its intent. "
                f"Command: {CAPTURED_COMMAND}"
            ))
        return _CaptureResolution(skip=(
            "Captured production parent authority is outside this checkout. "
            "Synthetic records are not that evidence. "
            f"Opt in with marker {MARKER}: {CAPTURED_COMMAND}"
        ))
    try:
        return _load_capture(directory)
    except _CaptureError as exc:
        return _CaptureResolution(failure=str(exc))


@pytest.fixture
def real_authority(monkeypatch, tmp_path, request):
    """The captured a323 parent job plus its registered recipe.

    Only file and registry transport is stubbed. The job store and the
    registered recipe record come from the configured capture, and
    ``_current_master_pages_intent`` answers from that captured intent. The
    source resolver must refuse the retired master before cut planning. These
    bytes are historical evidence, not fresh authority. An unset directory
    skips. A configured location with either file absent fails.
    """
    resolved = _resolve_captured_parent(os.environ, request.config.option.markexpr or "")
    if resolved.skip:
        pytest.skip(resolved.skip)
    if resolved.failure:
        pytest.fail(resolved.failure)
    jobs_by_id = resolved.jobs
    records = resolved.records
    monkeypatch.setattr(cp, "_load_jobs", lambda: {"jobs": jobs_by_id})
    monkeypatch.setattr(cp, "_generation_root", lambda: tmp_path / "generated")

    def registered(page_id, recipe_id, engine, recipe_version):
        for record in (row["registeredRecord"] for row in records.values()):
            if (record["pageId"], record["recipeId"], record["engine"], record["recipeVersion"]) == (
                page_id, recipe_id, engine, recipe_version):
                return record
        raise AssertionError("registered recipe is not in the captured authority")

    monkeypatch.setattr(cp, "load_registered_recipe", registered)

    def current(page_id, asserted=None):
        job = jobs_by_id[REAL_PARENT_ID]
        intent = cp.exact_intent(job["masterPages"], job["masterPagesHash"], expected_page_id=page_id)
        return None if intent is None or page_id != job["pageId"] else (intent, job["masterPagesHash"])

    monkeypatch.setattr(cp, "_current_master_pages_intent", current)
    return jobs_by_id[REAL_PARENT_ID]


def test_completed_parent_loses_regeneration_authority_when_its_master_is_retired(
    source_parent, monkeypatch,
):
    """Authority-only checks at queue and execution; no repair render runs."""
    import services.control_plane_sources as sources
    import services.source_dna_registry as registry

    job = source_parent["job"]
    clip = job["clips"][0]
    lineage = clip["source"]
    master_sha = lineage["master"]["sha256"]
    request = _submission(clip["sha256"], page_id=job["pageId"]).request
    args = dict(page_id=job["pageId"], parent_generation_job_id=source_parent["job_id"], request=request)
    command = regen.resolve_parent_authority(**args)
    assert command["schema"] == regen.COMMAND_SCHEMA
    assert command["parentGenerationJobId"] == source_parent["job_id"]
    assert command["parentRecipeId"] == job["recipeId"]
    assert command["parentRecipeVersion"] == job["recipeVersion"]
    assert command["sourceLibraryId"] == job["sourceLibraryId"]
    assert command["sourceLibraryVersion"] == lineage["sourceLibraryVersion"]
    assert command["master"]["sha256"] == master_sha
    assert command["master"]["bytes"] == lineage["master"]["bytes"]
    assert command["cut"] == {
        "start_ms": lineage["cutWindow"]["libraryStartMs"],
        "end_ms": lineage["cutWindow"]["libraryEndMs"],
        "duration_ms": lineage["cutWindow"]["durationMs"],
    }
    assert normalized_visual_treatment(json.loads(command["requestedVisualJson"]))["filters"][
        "brightness"] == DESIRED_GRADE["brightness"]
    recipe, master = regen._reload_planned_cut(command)
    assert recipe.source_library_id == job["sourceLibraryId"]
    assert master.sha256 == master_sha

    before = registry.load_source_dna_library(job["sourceLibraryId"])
    assert len(before.masters) == 1 and before.masters[0].role == "primary"
    retired = registry.RETIRED_MASTER_SHAS | {master_sha}
    # The resolver imports this immutable set at startup. Update both real
    # enforcement bindings to model a release retiring this exact master.
    monkeypatch.setattr(registry, "RETIRED_MASTER_SHAS", retired)
    monkeypatch.setattr(sources, "RETIRED_MASTER_SHAS", retired)
    # Retirement keeps the original single-primary record readable as history.
    assert registry.load_source_dna_library(job["sourceLibraryId"]) == before
    with pytest.raises(regen.SourceRegenerationError) as queue_refusal:
        regen.resolve_parent_authority(**args)
    assert queue_refusal.value.code == "source_regeneration_recipe_unavailable"
    with pytest.raises(regen.SourceRegenerationError) as execution_refusal:
        regen._reload_planned_cut(command)
    assert execution_refusal.value.code == "source_regeneration_recipe_unavailable"


@pytest.mark.captured_parent_authority
def test_real_captured_retired_parent_keeps_history_but_refuses_regeneration(real_authority):
    import services.source_dna_registry as registry

    job = real_authority
    clip = job["clips"][0]
    lineage = clip["source"]
    assert len(job["clips"]) == len(job["sourceCuts"]) == 10
    assert job["jobId"] == REAL_PARENT_ID
    assert job["recipeId"] == lineage["recipeId"] == CAPTURED_RECIPE_ID
    assert job["recipeVersion"] == "dossier-30e6bbaffb8d18ca"
    assert job["sourceLibraryId"] == lineage["sourceLibraryId"]
    assert lineage["sourceLibraryVersion"] == f"sha256:{job['sourceLibraryHash']}"
    master = lineage["master"]
    assert master["sha256"] == "3816ff5c4c79d73eff1694cc21f3644aff18bb68c3a97ca5b8306316feda1314"
    assert master["sha256"] in registry.RETIRED_MASTER_SHAS
    assert master["bytes"] > 0
    window = lineage["cutWindow"]
    assert window["libraryEndMs"] == window["libraryStartMs"] + window["durationMs"]
    assert window["originalStartMs"] == master["sourceOffsetMs"] + window["libraryStartMs"]
    assert window["originalEndMs"] == master["sourceOffsetMs"] + window["libraryEndMs"]
    matching = [cut for cut in job["sourceCuts"]
                if cut["masterSha256"] == master["sha256"]
                and cut["startMs"] == cut["libraryStartMs"] == window["libraryStartMs"]
                and cut["durationMs"] == window["durationMs"]]
    assert len(matching) == 1
    request = _submission(clip["sha256"], page_id=job["pageId"]).request
    with pytest.raises(regen.SourceRegenerationError) as refused:
        regen.resolve_parent_authority(
            page_id=job["pageId"], parent_generation_job_id=REAL_PARENT_ID, request=request,
        )
    assert refused.value.code == "source_regeneration_recipe_unavailable"


@pytest.mark.captured_parent_authority
def test_real_captured_parent_refuses_a_foreign_page(real_authority):
    job = real_authority
    # The refusal is about this captured parent, not any job that has a page id.
    assert job["jobId"] == REAL_PARENT_ID
    assert job["recipeId"] == CAPTURED_RECIPE_ID
    clip = job["clips"][0]
    request = _submission(clip["sha256"], page_id=job["pageId"]).request
    with pytest.raises(regen.SourceRegenerationError) as foreign:
        regen.resolve_parent_authority(
            page_id="acct:some-other-page", parent_generation_job_id=REAL_PARENT_ID, request=request,
        )
    assert foreign.value.code == "source_regeneration_parent_foreign_page"


# ---------------------------------------------------------------------------
# Captured-parent loading. The stand-in binds a parent, recipe and intent.
# It is not the captured production parent and must not satisfy those checks.
# ---------------------------------------------------------------------------


def _stand_in_job(
    page_id="acct:loader-stand-in", *, status="completed", intent_hash_override=None,
    publication_page=None,
):
    """A structural parent for the loader. Not the captured a323 job."""
    from tests.master_pages_fixtures import master_pages

    intent, digest = master_pages(page_id, handle="loader.stand.in")
    if intent_hash_override is not None:
        digest = intent_hash_override
    job = {
        "jobId": REAL_PARENT_ID,
        "pageId": page_id,
        "status": status,
        "recipeId": "loader-stand-in:not-a-capture",
        "engine": "loader-stand-in",
        "recipeVersion": "stand-in-version",
        "masterPages": intent,
        "masterPagesHash": digest,
        "clips": [{
            "sha256": "a" * 64,
            "source": {"recipeId": "loader-stand-in:not-a-capture"},
        }],
        "sourceCuts": [],
    }
    if publication_page is not None:
        job["recipePublicationPageId"] = publication_page
    return job


def _stand_in_records(job):
    page_id = job.get("recipePublicationPageId") or job["pageId"]
    return {
        "stand-in": {
            "registeredRecord": {
                "pageId": page_id,
                "recipeId": job["recipeId"],
                "engine": job["engine"],
                "recipeVersion": job["recipeVersion"],
            },
        },
    }


def _write_capture(directory: Path, job: dict, records: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / SOURCE_FILENAME).write_text(
        json.dumps({"jobs": {REAL_PARENT_ID: job}}), encoding="utf-8")
    (directory / RECIPE_FILENAME).write_text(
        json.dumps({"records": records}), encoding="utf-8")
    return directory


def _write_stand_in(tmp_path: Path) -> Path:
    job = _stand_in_job()
    return _write_capture(tmp_path / "capture", job, _stand_in_records(job))


def _mark_names(func) -> list[str]:
    marks = getattr(func, "pytestmark", [])
    if not isinstance(marks, list):
        marks = [marks]
    return [mark.name for mark in marks]


def test_the_opt_in_marker_is_registered(pytestconfig):
    names = [line.split(":", 1)[0].strip() for line in pytestconfig.getini("markers")]
    assert MARKER in names


def test_the_captured_parent_command_is_documented():
    guide = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    compact = " ".join(guide.split())
    assert " ".join(CAPTURED_COMMAND.split()) in compact
    assert MARKER in guide and ENV in guide and "real_authority" in guide
    assert CAPTURED_COMMAND in __doc__
    assert SOURCE_FILENAME in __doc__ and RECIPE_FILENAME in __doc__


def test_the_captured_checks_carry_the_opt_in_marker():
    for func in (
        test_real_captured_retired_parent_keeps_history_but_refuses_regeneration,
        test_real_captured_parent_refuses_a_foreign_page,
    ):
        assert MARKER in _mark_names(func)


def test_default_run_skips_and_names_the_command():
    resolved = _resolve_captured_parent({}, "")
    assert resolved.failure == ""
    assert MARKER in resolved.skip
    assert CAPTURED_COMMAND in resolved.skip
    assert "Synthetic records are not that evidence" in resolved.skip


def test_selecting_the_marker_without_a_directory_fails():
    resolved = _resolve_captured_parent({}, MARKER)
    assert resolved.skip == ""
    assert f"{ENV} is not set" in resolved.failure
    assert CAPTURED_COMMAND in resolved.failure


def test_excluding_the_marker_does_not_opt_in():
    resolved = _resolve_captured_parent({}, f"not {MARKER}")
    assert resolved.failure == ""
    assert resolved.skip


@pytest.mark.parametrize("markexpr", [
    "not slow",
    "not integration",
    "not slow and not integration",
    "slow or not slow",
])
def test_an_unrelated_marker_filter_keeps_the_unconfigured_skip(markexpr):
    resolved = _resolve_captured_parent({}, markexpr)
    assert resolved.failure == ""
    assert MARKER in resolved.skip
    assert CAPTURED_COMMAND in resolved.skip
    assert "is not set" not in resolved.skip


@pytest.mark.parametrize("markexpr", [
    f"{MARKER} and not slow",
    f"{MARKER} or slow",
    f"({MARKER})",
])
def test_an_expression_that_needs_the_marker_fails_without_a_directory(markexpr):
    resolved = _resolve_captured_parent({}, markexpr)
    assert resolved.skip == ""
    assert f"{ENV} is not set" in resolved.failure
    assert CAPTURED_COMMAND in resolved.failure


def test_a_blank_variable_is_unset():
    resolved = _resolve_captured_parent({ENV: "  \n"}, "")
    assert resolved.failure == ""
    assert resolved.skip


def test_a_missing_configured_directory_fails(tmp_path):
    missing = tmp_path / "absent-capture"
    resolved = _resolve_captured_parent({ENV: str(missing)}, "")
    assert resolved.skip == ""
    assert "directory is not present" in resolved.failure
    assert str(missing) in resolved.failure


def test_a_file_configured_as_the_directory_fails(tmp_path):
    path = tmp_path / "not-a-directory"
    path.write_text("{}", encoding="utf-8")
    resolved = _resolve_captured_parent({ENV: str(path)}, MARKER)
    assert "is not a directory" in resolved.failure
    assert str(path) in resolved.failure
    assert resolved.skip == ""


@pytest.mark.parametrize("present", [(), (SOURCE_FILENAME,), (RECIPE_FILENAME,)])
def test_a_configured_directory_missing_either_file_fails(tmp_path, present):
    directory = tmp_path / "capture"
    directory.mkdir()
    for name in present:
        (directory / name).write_text("{}", encoding="utf-8")
    resolved = _resolve_captured_parent({ENV: str(directory)}, "")
    assert resolved.skip == "" and resolved.job is None
    assert "is missing captured input file" in resolved.failure
    for name in (SOURCE_FILENAME, RECIPE_FILENAME):
        path = str(directory / name)
        if name in present:
            assert path not in resolved.failure
        else:
            assert path in resolved.failure


def test_a_loader_stand_in_binds_parent_recipe_and_intent(tmp_path):
    """The loader binds parent, registered recipe and intent. This is not the capture."""
    job = _stand_in_job()
    directory = _write_capture(tmp_path / "capture", job, _stand_in_records(job))
    resolved = _resolve_captured_parent({ENV: str(directory)}, "")
    assert resolved.failure == "" and resolved.skip == ""
    assert resolved.job["jobId"] == REAL_PARENT_ID
    assert resolved.job["recipeId"] == "loader-stand-in:not-a-capture"
    assert resolved.job["recipeId"] != CAPTURED_RECIPE_ID
    assert exact_intent(
        resolved.job["masterPages"], resolved.job["masterPagesHash"],
        expected_page_id=resolved.job["pageId"],
    )["pageId"] == resolved.job["pageId"]
    identity = _publication_identity(resolved.job)
    assert _matching_records(resolved.records, identity)[0]["recipeId"] == job["recipeId"]
    assert resolved.jobs[REAL_PARENT_ID] is resolved.job


def test_a_publication_page_binds_the_registered_record(tmp_path):
    job = _stand_in_job(publication_page="acct:publication-stand-in")
    directory = _write_capture(tmp_path / "capture", job, _stand_in_records(job))
    resolved = _resolve_captured_parent({ENV: str(directory)}, "")
    assert resolved.failure == "" and resolved.skip == ""
    assert _publication_identity(resolved.job)[0] == "acct:publication-stand-in"
    assert _matching_records(resolved.records, _publication_identity(resolved.job))


def test_a_registered_record_for_the_wrong_page_fails(tmp_path):
    job = _stand_in_job()
    records = _stand_in_records(job)
    records["stand-in"]["registeredRecord"]["pageId"] = "acct:someone-else"
    directory = _write_capture(tmp_path / "capture", job, records)
    resolved = _resolve_captured_parent({ENV: str(directory)}, "")
    assert "no registeredRecord" in resolved.failure
    assert str(directory / RECIPE_FILENAME) in resolved.failure
    assert resolved.job is None


def test_a_record_without_a_registered_record_fails(tmp_path):
    job = _stand_in_job()
    directory = _write_capture(tmp_path / "capture", job, {"stand-in": {"other": {}}})
    resolved = _resolve_captured_parent({ENV: str(directory)}, "")
    assert "has no registeredRecord object" in resolved.failure
    assert resolved.job is None


def test_a_missing_parent_id_fails(tmp_path):
    directory = tmp_path / "capture"
    directory.mkdir()
    (directory / SOURCE_FILENAME).write_text(json.dumps({"jobs": {}}), encoding="utf-8")
    (directory / RECIPE_FILENAME).write_text(json.dumps({"records": {}}), encoding="utf-8")
    resolved = _resolve_captured_parent({ENV: str(directory)}, "")
    assert REAL_PARENT_ID in resolved.failure
    assert str(directory / SOURCE_FILENAME) in resolved.failure
    assert resolved.skip == "" and resolved.job is None


def test_an_unresolved_intent_fails(tmp_path):
    job = _stand_in_job(intent_hash_override="sha256:" + ("0" * 64))
    directory = _write_capture(tmp_path / "capture", job, _stand_in_records(job))
    resolved = _resolve_captured_parent({ENV: str(directory)}, "")
    assert "intent does not resolve" in resolved.failure
    assert "acct:loader-stand-in" in resolved.failure
    assert resolved.job is None


def test_a_parent_that_is_not_completed_fails(tmp_path):
    job = _stand_in_job(status="failed")
    directory = _write_capture(tmp_path / "capture", job, _stand_in_records(job))
    resolved = _resolve_captured_parent({ENV: str(directory)}, "")
    assert "expected 'completed'" in resolved.failure
    assert "'failed'" in resolved.failure
    assert resolved.job is None


def test_invalid_json_fails(tmp_path):
    directory = _write_stand_in(tmp_path)
    source = directory / SOURCE_FILENAME
    source.write_text("{", encoding="utf-8")
    resolved = _resolve_captured_parent({ENV: str(directory)}, "")
    assert "is not JSON" in resolved.failure
    assert str(source) in resolved.failure
    assert resolved.skip == ""


def test_an_unreadable_configured_file_fails(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root reads chmod 000 files")
    directory = _write_stand_in(tmp_path)
    source = directory / SOURCE_FILENAME
    source.chmod(0)
    try:
        resolved = _resolve_captured_parent({ENV: str(directory)}, "")
        assert "could not be read" in resolved.failure
        assert str(source) in resolved.failure
        assert resolved.skip == ""
    finally:
        source.chmod(0o644)


def _run_captured_tests(env: dict[str, str], *extra: str) -> subprocess.CompletedProcess[str]:
    child_env = os.environ.copy()
    child_env.pop(ENV, None)
    child_env.pop("PYTEST_ADDOPTS", None)
    child_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
         *_CAPTURED_TESTS, *extra],
        cwd=ROOT,
        env=child_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=240,
    )


def test_an_unconfigured_pytest_run_skips_the_captured_checks():
    proc = _run_captured_tests({})
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "2 skipped" in combined
    assert CAPTURED_COMMAND in combined


def test_a_marker_only_pytest_run_fails_when_the_directory_is_unset():
    proc = _run_captured_tests({}, "-m", MARKER)
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, combined
    assert f"{ENV} is not set" in combined
    assert CAPTURED_COMMAND in combined
    assert "2 skipped" not in combined


def test_an_unrelated_exclusion_pytest_run_skips_when_the_directory_is_unset():
    proc = _run_captured_tests({}, "-m", "not slow")
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "2 skipped" in combined
    assert CAPTURED_COMMAND in combined
    assert f"{ENV} is not set" not in combined


def test_a_configured_pytest_run_fails_when_either_file_is_absent(tmp_path):
    directory = tmp_path / "capture"
    directory.mkdir()
    (directory / SOURCE_FILENAME).write_text("{}", encoding="utf-8")
    proc = _run_captured_tests({ENV: str(directory)})
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, combined
    assert RECIPE_FILENAME in combined
    assert "is missing captured input file" in combined
    assert "skipped" not in combined.lower()


def test_a_loader_stand_in_does_not_pass_as_captured_production_evidence(tmp_path):
    directory = _write_stand_in(tmp_path)
    proc = _run_captured_tests({ENV: str(directory)})
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, combined
    assert "skipped" not in combined.lower()
    assert CAPTURED_RECIPE_ID in combined
    assert "loader-stand-in:not-a-capture" in combined


def test_unretired_parent_refuses_an_internally_consistent_rebound_window(source_parent, monkeypatch):
    job = source_parent["job"]
    clip = job["clips"][0]
    request = _submission(clip["sha256"], page_id=job["pageId"]).request
    args = dict(page_id=job["pageId"], parent_generation_job_id=source_parent["job_id"], request=request)
    assert regen.resolve_parent_authority(**args)["master"]["sha256"] == clip["source"]["master"]["sha256"]
    rebound = json.loads(json.dumps(job))
    # Preserve local/original provenance consistency, but choose a window
    # absent from the immutable parent sourceCuts. Use an unretired parent so
    # the earlier retirement refusal cannot mask this planned-window check.
    window = rebound["clips"][0]["source"]["cutWindow"]
    for field in ("libraryStartMs", "libraryEndMs", "originalStartMs", "originalEndMs"):
        window[field] += 333
    monkeypatch.setattr(cp, "_load_jobs", lambda: {"jobs": {source_parent["job_id"]: rebound}})
    with pytest.raises(regen.SourceRegenerationError) as refused:
        regen.resolve_parent_authority(**args)
    assert refused.value.code == "source_regeneration_cut_unplanned"


# ---------------------------------------------------------------------------
# Subsequent-human-edit ancestry: a prior render_<id> parent walks back to the
# terminal Control Plane job, keeping the original master/window as authority.
# ---------------------------------------------------------------------------

import asyncio
import threading

RENDER_ID = "render_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


@pytest.fixture
def source_loop():
    """A long-lived loop in its own thread, like the ASGI loop in production."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        yield loop
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
        loop.close()


def _terminal_identity(source_parent):
    clip = source_parent["job"]["clips"][0]
    lineage = clip["source"]
    return {
        "master_sha": lineage["master"]["sha256"],
        "cut": {"start_ms": WINDOW_START_MS,
                "end_ms": WINDOW_START_MS + WINDOW_DURATION_MS,
                "duration_ms": WINDOW_DURATION_MS},
        "clip_sha": clip["sha256"],
        "cp_id": source_parent["job_id"],
    }


def _ancestor_envelope(source_parent, *, source_sha, parent_generation_job_id,
                       parent_source_sha, master_sha, cut, page_id=PAGE_ID,
                       job_id=RENDER_ID, attempt_id=None, slot_id="slot:ancestor",
                       slot_hash=None):
    attempt_id = attempt_id or ("c" * 32)
    slot_hash = slot_hash or ("b" * 64)
    return {
        "schema": regen.ENVELOPE_SCHEMA,
        "receipt": {
            "schema": regen.RECEIPT_SCHEMA,
            "regeneration_job_id": job_id,
            "attempt_id": attempt_id,
            "page_id": page_id,
            "slot_id": slot_id,
            "slot_payload_sha256": slot_hash,
            "parent_generation_job_id": parent_generation_job_id,
            "parent_source_sha256": parent_source_sha,
            "parent_recipe_id": "pov-dirt-bike:master",
            "parent_recipe_version": source_parent["job"]["recipeVersion"],
            "master_sha256": master_sha,
            "source_library_id": source_parent["job"]["sourceLibraryId"],
            "source_library_version": f"sha256:{source_parent['job']['sourceLibraryHash']}",
            "cut": dict(cut),
            "visual_treatment_json": "{}",
            "visual_treatment_sha256": "x",
            "source_sha256": source_sha,
            "completed_at_ms": NOW,
        },
        "artifact": {
            "sha256": source_sha,
            "byte_length": 1,
            "object_key": regen.object_key(job_id, attempt_id),
            "mime_type": regen.ARTIFACT_MIME_TYPE,
            "width": 1080, "height": 1920, "duration_ms": cut["duration_ms"],
        },
    }


def _ancestor_row(envelope, *, account="fixture.account"):
    return {
        "id": envelope["receipt"]["regeneration_job_id"],
        "slot_id": envelope["receipt"]["slot_id"],
        "slot_hash": envelope["receipt"]["slot_payload_sha256"],
        "attempt_id": envelope["receipt"]["attempt_id"],
        "submission_json": json.dumps({"request": {
            "page_id": envelope["receipt"]["page_id"],
            "account": account,
        }}),
        "output_authority_json": regen.canonical_json(envelope),
    }


def _single_hop_loader(render_id, envelope):
    def loader(job_id):
        return _ancestor_row(envelope) if job_id == render_id else None
    return loader


def test_subsequent_human_edit_resolves_the_prior_render_parent_to_the_same_original_window(
    source_parent, tmp_path, monkeypatch,
):
    worker, client, prepared, headers_now, _body = _queued_worker(
        tmp_path, monkeypatch, source_parent, regenerator=fake_regenerator)
    assert worker.run_one()
    output_a_sha = worker.status(prepared["id"])["source_regeneration"]["artifact"]["sha256"]

    second = _prepared(worker, output_a_sha)
    headers2, body2 = _repair_headers(second["id"], parent_id=prepared["id"], key="slot-repair-command-2")
    response = client.post(
        f"/api/control-plane/v1/post-renders/{second['id']}/regenerate-source",
        json=body2, headers=headers2,
    )
    assert response.status_code == 202, response.text
    command = regen.pending_command(worker._row(second["id"]))
    assert command is not None
    # Honest direct parent stays the prior render, while authority remains the
    # original master/window (never a rebound .5 * .25 window).
    assert command["parentGenerationJobId"] == prepared["id"]
    assert command["master"]["sha256"] == source_parent["job"]["clips"][0]["source"]["master"]["sha256"]
    assert command["cut"]["start_ms"] == WINDOW_START_MS
    assert command["cut"]["duration_ms"] == WINDOW_DURATION_MS


def test_ancestry_refuses_cycle(source_parent):
    ident = _terminal_identity(source_parent)
    envelope = _ancestor_envelope(
        source_parent, source_sha=ident["clip_sha"],
        parent_generation_job_id=RENDER_ID, parent_source_sha=ident["clip_sha"],
        master_sha=ident["master_sha"], cut=ident["cut"],
    )
    request = _submission(ident["clip_sha"], PAGE_ID).request
    with pytest.raises(regen.SourceRegenerationError) as caught:
        regen.resolve_parent_authority(
            page_id=PAGE_ID, parent_generation_job_id=RENDER_ID, request=request,
            prior_row_loader=_single_hop_loader(RENDER_ID, envelope),
        )
    assert caught.value.code == "source_regeneration_ancestor_cycle"


def test_ancestry_refuses_foreign_page(source_parent):
    ident = _terminal_identity(source_parent)
    envelope = _ancestor_envelope(
        source_parent, source_sha=ident["clip_sha"],
        parent_generation_job_id=ident["cp_id"], parent_source_sha=ident["clip_sha"],
        master_sha=ident["master_sha"], cut=ident["cut"], page_id="tt-other-page",
    )
    request = _submission(ident["clip_sha"], PAGE_ID).request
    with pytest.raises(regen.SourceRegenerationError) as caught:
        regen.resolve_parent_authority(
            page_id=PAGE_ID, parent_generation_job_id=RENDER_ID, request=request,
            prior_row_loader=_single_hop_loader(RENDER_ID, envelope),
        )
    assert caught.value.code == "source_regeneration_ancestor_foreign_page"


def test_ancestry_refuses_source_mismatch(source_parent):
    ident = _terminal_identity(source_parent)
    envelope = _ancestor_envelope(
        source_parent, source_sha="a" * 64,
        parent_generation_job_id=ident["cp_id"], parent_source_sha="a" * 64,
        master_sha=ident["master_sha"], cut=ident["cut"],
    )
    request = _submission("e" * 64, PAGE_ID).request
    with pytest.raises(regen.SourceRegenerationError) as caught:
        regen.resolve_parent_authority(
            page_id=PAGE_ID, parent_generation_job_id=RENDER_ID, request=request,
            prior_row_loader=_single_hop_loader(RENDER_ID, envelope),
        )
    assert caught.value.code == "source_regeneration_ancestor_source_mismatch"


def test_ancestry_refuses_spliced_window(source_parent):
    ident = _terminal_identity(source_parent)
    spliced = {"start_ms": WINDOW_START_MS + 333,
               "end_ms": WINDOW_START_MS + 333 + WINDOW_DURATION_MS,
               "duration_ms": WINDOW_DURATION_MS}
    envelope = _ancestor_envelope(
        source_parent, source_sha=ident["clip_sha"],
        parent_generation_job_id=ident["cp_id"], parent_source_sha=ident["clip_sha"],
        master_sha=ident["master_sha"], cut=spliced,
    )
    request = _submission(ident["clip_sha"], PAGE_ID).request
    with pytest.raises(regen.SourceRegenerationError) as caught:
        regen.resolve_parent_authority(
            page_id=PAGE_ID, parent_generation_job_id=RENDER_ID, request=request,
            prior_row_loader=_single_hop_loader(RENDER_ID, envelope),
        )
    assert caught.value.code == "source_regeneration_ancestor_cut_mismatch"


def test_default_source_regenerator_fails_closed_without_a_shared_loop(
    source_parent, tmp_path, monkeypatch,
):
    worker = jobs.PostRenderJobs(
        tmp_path / "post", renderer=FailRenderer(),
        fetcher=lambda *_: pytest.fail("the prepared source grant must not be fetched"),
        clock_ms=lambda: NOW,  # source_regenerator defaults to slot_source.regenerate
    )
    client = _post(worker, monkeypatch)
    prepared = _prepared(worker, source_parent["job"]["clips"][0]["sha256"])
    headers_now, body = _repair_headers(prepared["id"], parent_id=source_parent["job_id"])
    response = client.post(
        f"/api/control-plane/v1/post-renders/{prepared['id']}/regenerate-source",
        json=body, headers=headers_now,
    )
    assert response.status_code == 202, response.text
    assert worker.run_one()
    job = worker.status(prepared["id"])
    assert job["state"] == "failed"
    assert job["error_code"] == "source_regeneration_runtime_unavailable"


def _minimal_command():
    return {
        "schema": regen.COMMAND_SCHEMA,
        "submissionSha256": "a" * 64,
        "parentGenerationJobId": "cpl-minimal",
        "parentAuthorityJobId": "cpl-minimal",
        "cutSlotId": "f" * 64 + ":0:6000",
        "pageId": PAGE_ID,
        "slotId": "slot:minimal",
        "slotPayloadSha256": "b" * 64,
        "parentSourceSha256": "c" * 64,
        "parentRecipeId": "pov-dirt-bike:master",
        "parentRecipeVersion": "v",
        "sourceLibraryId": "lib",
        "sourceLibraryVersion": "sha256:" + "d" * 64,
        "requestedVisualJson": "{}",
        "requestedVisualSha256": "a" * 64,
        "requestedSourceVisualSha256": "e" * 64,
        "master": {"sha256": "f" * 64, "bytes": 10, "storageKey": "k",
                   "filename": "m.mp4", "mimeType": "video/mp4",
                   "durationMs": 10000, "sourceOffsetMs": 0},
        "cut": {"start_ms": 0, "end_ms": 6000, "duration_ms": 6000},
        "render": {"playbackSpeed": 1.0,
                   "clipCrop": {"zoom": 1.0, "focusX": 0.5, "focusY": 0.5},
                   "filters": {"brightness": 0.5}, "encodePreset": "tiktok_delivery_v1",
                   "outputWidth": 1080, "outputHeight": 1920, "frame": None},
        "createdAtMs": 0,
    }


def test_two_source_repairs_share_one_loop_and_serialize_on_the_gate(monkeypatch, tmp_path, source_loop):
    """The old private-loop asyncio.run would raise once the gate binds elsewhere."""
    from services import ffmpeg

    async def _bind():
        # Force the gate to bind to this loop: hold it while a second acquire
        # blocks, which is the only path that sets Semaphore._loop.
        gate = ffmpeg._COLOR_CORRECT_GATE
        await gate.acquire()
        loop = asyncio.get_running_loop()
        async def _waiter():
            await gate.acquire()
        task = asyncio.create_task(_waiter())
        await asyncio.sleep(0)
        gate.release()
        await task
        gate.release()
    asyncio.run_coroutine_threadsafe(_bind(), source_loop).result(timeout=5)
    assert ffmpeg._COLOR_CORRECT_GATE._loop is source_loop

    loops_seen = []
    active = 0
    max_active = 0
    lock = threading.Lock()

    class Reader:
        async def read(self, _size=-1):
            return b""

    class Proc:
        def __init__(self, out):
            self.returncode = None
            self.stderr = Reader()
            self.out = out
        async def wait(self):
            nonlocal active, max_active
            with lock:
                active += 1
                max_active = max(max_active, active)
            await asyncio.sleep(0)
            self.returncode = 0
            Path(self.out).write_bytes(b"x" * 64)
            with lock:
                active -= 1
            return 0

    async def fake_exec(*args, **_kwargs):
        loops_seen.append(asyncio.get_running_loop())
        return Proc(args[-1])

    monkeypatch.setattr(ffmpeg.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(ffmpeg, "_probe_input_color",
                        lambda _path: {"color_space": "bt709", "color_transfer": "bt709",
                                       "color_primaries": "bt709", "color_range": "tv"})
    monkeypatch.setattr(regen, "fetch_master",
                        lambda master, destination, *, page_id: destination.write_bytes(b"m" * 10) or destination)
    monkeypatch.setattr(regen, "_probe_artifact",
                        lambda _path: {"width": 1080, "height": 1920, "duration_ms": 6000,
                                       "video_codec": "h264", "pixel_format": "yuv420p",
                                       "frame_rate": 30.0})
    monkeypatch.setattr(regen, "_reload_planned_cut",
                        lambda command: (object(), object()))
    from services.control_plane_sources import source_cut_is_planned
    monkeypatch.setattr("services.control_plane_sources.source_cut_is_planned",
                        lambda *a, **k: True)

    start = threading.Barrier(2)
    results = []

    def run(index):
        start.wait(timeout=5)
        results.append(regen.regenerate(
            _minimal_command(), tmp_path / f"w{index}",
            job_id=f"render_x{index}", attempt_id="0" * 32, loop=source_loop,
        ))

    threads = [threading.Thread(target=run, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert len(results) == 2
    assert all(result["schema"] == regen.ENVELOPE_SCHEMA for result in results)
    assert loops_seen == [source_loop, source_loop]
    assert max_active == 1


RENDER_TIMEOUT = "source_regeneration_render_timeout"


class _RenderReached(regen.SourceRegenerationError):
    pass


def _hung_then_reached_render(monkeypatch):
    """First dispatched render never returns; later ones prove they got in.

    Each test gets its own _RENDER_LOCK so a hang (the pre-fix behaviour) can
    never leak a held lock into other tests. The wait bound is shrunk to half a
    second; raising=False keeps the hang observable on code without the bound.
    """
    monkeypatch.setattr(regen, "_RENDER_LOCK", threading.Lock())
    monkeypatch.setattr(regen, "_render_wait_timeout_s", lambda _command: 0.5, raising=False)
    monkeypatch.setattr(regen, "fetch_master",
                        lambda master, destination, *, page_id: destination.write_bytes(b"m" * 10) or destination)
    calls = []
    cancelled = threading.Event()

    async def render(command, master_path, output_path):
        calls.append(output_path)
        if len(calls) == 1:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
        raise _RenderReached("render_reached")

    monkeypatch.setattr(regen, "_render", render)
    return calls, cancelled


def _in_thread(target, timeout=10):
    """Run target in a daemon thread; return (finished, exception, seconds)."""
    outcome = {}

    def run():
        try:
            target()
        except BaseException as error:  # noqa: BLE001 - reported to the test
            outcome["error"] = error
    started = time.monotonic()
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout=timeout)
    return not thread.is_alive(), outcome.get("error"), time.monotonic() - started


def test_render_wait_bound_is_the_cut_encode_timeout_plus_grace():
    from services import ffmpeg

    command = _minimal_command()  # a 6 s cut: the encode timeout is its 600 s floor
    assert regen._render_wait_timeout_s(command) == (
        ffmpeg._encode_timeout_seconds(6.0) + regen.RENDER_WAIT_GRACE_S
    ) == 900.0
    assert jobs.RETRY_CODES >= {RENDER_TIMEOUT}


def test_hung_source_render_fails_by_name_and_frees_the_lock_for_the_next_repair(
    monkeypatch, tmp_path, source_loop,
):
    calls, cancelled = _hung_then_reached_render(monkeypatch)

    finished, error, seconds = _in_thread(lambda: regen.regenerate(
        _minimal_command(), tmp_path / "hung", job_id="render_hung",
        attempt_id="0" * 32, loop=source_loop,
    ))
    assert finished, "regenerate is still blocked on a render that never returns"
    assert isinstance(error, regen.SourceRegenerationError)
    assert error.code == RENDER_TIMEOUT
    assert seconds < 5
    assert cancelled.wait(timeout=5), "the hung render was not cancelled on the loop"
    assert not regen._RENDER_LOCK.locked()

    # A later, different repair is not stuck behind the hung one.
    finished, error, _ = _in_thread(lambda: regen.regenerate(
        _minimal_command(), tmp_path / "next", job_id="render_next",
        attempt_id="1" * 32, loop=source_loop,
    ))
    assert finished, "the next repair is blocked on _RENDER_LOCK"
    assert isinstance(error, _RenderReached)
    assert len(calls) == 2


def test_hung_source_render_requeues_the_job_and_the_retry_reaches_the_renderer(
    source_parent, tmp_path, monkeypatch, source_loop,
):
    calls, _cancelled = _hung_then_reached_render(monkeypatch)
    worker, _client, prepared, _headers, _body = _queued_worker(
        tmp_path, monkeypatch, source_parent, regenerator=None,
    )
    worker.set_source_loop(source_loop)

    finished, error, seconds = _in_thread(worker.run_one)
    assert finished, "the job worker is still blocked on a render that never returns"
    assert error is None
    assert seconds < 5
    job = worker.status(prepared["id"])
    assert (job["state"], job["error_code"], job["attempts"]) == ("queued", RENDER_TIMEOUT, 1)
    with worker._db() as db:
        attempt = db.execute("SELECT state,error_code,ended_at_ms FROM attempts WHERE job_id=?",
                             (prepared["id"],)).fetchone()
    assert (attempt["state"], attempt["error_code"]) == ("failed", RENDER_TIMEOUT)
    assert attempt["ended_at_ms"] is not None

    # Past the retry backoff the same job runs again and gets into the renderer.
    worker.clock_ms = lambda: NOW + 60_000
    finished, error, _ = _in_thread(worker.run_one)
    assert finished and error is None
    assert len(calls) == 2
    job = worker.status(prepared["id"])
    assert (job["state"], job["error_code"], job["attempts"]) == ("failed", "render_reached", 2)



def test_completed_repair_same_key_replays_completed_status(source_parent, tmp_path, monkeypatch):
    """A same-key replay of a COMPLETED regeneration returns 202 same status."""
    worker, client, prepared, headers_now, body = _queued_worker(
        tmp_path, monkeypatch, source_parent)
    assert worker.run_one()
    job = worker.status(prepared["id"])
    assert job["state"] == "regeneration_needed"
    assert job["source_regeneration"]["schema"] == regen.ENVELOPE_SCHEMA

    url = f"/api/control-plane/v1/post-renders/{prepared['id']}/regenerate-source"
    replay = client.post(url, json=body, headers=headers_now)
    assert replay.status_code == 202, replay.text
    assert replay.json()["state"] == "regeneration_needed"
    assert replay.json()["source_regeneration"] == job["source_regeneration"]
    # A different key still observes a conflict, never a fresh repair.
    other = client.post(url, json=body, headers={**headers_now, "Idempotency-Key": "slot-repair-command-2"})
    assert other.status_code == 409


def test_source_ack_body_and_gc_retain_envelope_but_remove_media(source_parent, tmp_path, monkeypatch):
    """The closed ACK body admits a completed source-only attempt; GC frees its media."""
    now = [NOW]
    worker = jobs.PostRenderJobs(
        tmp_path / "post", renderer=FailRenderer(),
        fetcher=lambda *_: pytest.fail("the prepared source grant must not be fetched"),
        clock_ms=lambda: now[0], source_regenerator=fake_regenerator,
    )
    client = _post(worker, monkeypatch)
    prepared = _prepared(worker, source_parent["job"]["clips"][0]["sha256"])
    headers_now, body = _repair_headers(prepared["id"], parent_id=source_parent["job_id"])
    url = f"/api/control-plane/v1/post-renders/{prepared['id']}/regenerate-source"
    assert client.post(url, json=body, headers=headers_now).status_code == 202
    assert worker.run_one()
    job = worker.status(prepared["id"])
    envelope = job["source_regeneration"]
    row = worker._row(prepared["id"])
    ack = {
        "schema": regen.SOURCE_ACK_SCHEMA,
        "attempt_id": row["attempt_id"],
        "source_sha256": envelope["receipt"]["source_sha256"],
        "slot_payload_sha256": row["slot_hash"],
    }
    ack_url = f"/api/control-plane/v1/post-renders/{prepared['id']}/acknowledge"
    acked = client.post(ack_url, json=ack, headers=headers_now)
    assert acked.status_code == 202, acked.text
    assert acked.json()["acknowledged_at_ms"] is not None
    assert acked.json()["source_regeneration"] == envelope
    # Exact identity is required: a wrong source SHA is refused.
    bad = dict(ack, source_sha256="f" * 64)
    assert client.post(ack_url, json=bad, headers=headers_now).status_code == 409

    artifact = regen.artifact_path(worker.root, prepared["id"], row["attempt_id"])
    assert artifact.exists()
    now[0] += jobs._retire_after_ms() + 1
    worker._gc()
    assert not artifact.exists()
    status = worker.status(prepared["id"])
    assert status["retired_at_ms"] is not None
    assert status["source_regeneration"] == envelope  # authority retained
    # Replay after retirement is metadata-only exact validation.
    replay = client.post(ack_url, json=ack, headers=headers_now)
    assert replay.status_code == 202, replay.text
    assert replay.json()["acknowledged_at_ms"] == acked.json()["acknowledged_at_ms"]


def test_malformed_authority_fails_closed_before_any_io(source_parent, tmp_path, monkeypatch):
    """A nonblank authority that is none of the typed variants must never fall through."""
    worker, client, prepared, headers_now, _body = _queued_worker(
        tmp_path, monkeypatch, source_parent)
    with worker._db() as db:
        db.execute("UPDATE jobs SET output_authority_json=? WHERE id=?", ("{not json", prepared["id"]))
    assert worker.run_one()
    job = worker.status(prepared["id"])
    assert job["state"] == "failed"
    assert job["error_code"] == "source_regeneration_authority_corrupt"
    # No media IO: the prepared grant was never fetched and no repair rendered.
    assert regen.pending_command(worker._row(prepared["id"])) is None


def test_parent_strategy_flip_after_queue_refuses_before_io(source_parent, tmp_path, monkeypatch):
    """Revalidate the terminal parent's intent before media IO and completion."""
    worker, client, prepared, headers_now, _body = _queued_worker(
        tmp_path, monkeypatch, source_parent)
    store = cp._load_jobs()
    store["jobs"][source_parent["job_id"]]["status"] = "failed"
    store["jobs"][source_parent["job_id"]]["error"] = "provider_generation_failed"
    cp.atomic_save(cp._jobs_path(), store)
    assert worker.run_one()
    job = worker.status(prepared["id"])
    assert job["state"] == "failed"
    assert job["error_code"] == "source_regeneration_parent_changed"


def _master_with_origin(monkeypatch, **changes):
    from dataclasses import replace

    origin = {
        "originSourceId": "vt5im2TRAKw",
        "originStartMs": 120_000,
        "originEndMs": 300_000,
    }
    resolve = cp._dossier_source_recipe

    def with_origin(payload):
        recipe = resolve(payload)
        return replace(recipe, masters=tuple(
            replace(master, origin=dict(origin), **changes) for master in recipe.masters
        ))

    monkeypatch.setattr(cp, "_dossier_source_recipe", with_origin)


def test_flag_on_receipt_from_before_the_flip_still_resolves(source_parent, monkeypatch):
    """A receipt written before CONTENT_LAB_ADVERTISE_ORIGIN was turned on.

    The master now records an origin and the flag is on, but the stored
    lineage predates the flag and carries no origin leg. It is the same
    master, so a repair of that ready post must still resolve (turning the
    flag on must never refuse posts that were already made).
    """
    monkeypatch.setenv(cp.ADVERTISE_ORIGIN_ENV, "1")
    _master_with_origin(monkeypatch)
    clip = source_parent["job"]["clips"][0]
    assert "origin" not in clip["source"]["master"]
    request = _submission(clip["sha256"], PAGE_ID).request
    command = regen.resolve_parent_authority(
        page_id=PAGE_ID,
        parent_generation_job_id=source_parent["job_id"],
        request=request,
    )
    assert command["masterSha256"] == clip["source"]["master"]["sha256"]


def test_flag_on_receipt_without_origin_still_refuses_any_other_master_change(
    source_parent, monkeypatch,
):
    """Only the origin leg may be missing: every other master field must match."""
    monkeypatch.setenv(cp.ADVERTISE_ORIGIN_ENV, "1")
    _master_with_origin(monkeypatch, storage_key="vault/other/masters/moved.mp4")
    clip = source_parent["job"]["clips"][0]
    request = _submission(clip["sha256"], PAGE_ID).request
    with pytest.raises(regen.SourceRegenerationError) as refused:
        regen.resolve_parent_authority(
            page_id=PAGE_ID,
            parent_generation_job_id=source_parent["job_id"],
            request=request,
        )
    assert refused.value.code == "source_regeneration_master_mismatch"


def test_legacy_receipt_without_origin_still_matches_a_master_without_origin(source_parent):
    """A legacy receipt (no origin) still resolves against a no-origin master."""
    clip = source_parent["job"]["clips"][0]
    assert "origin" not in clip["source"]["master"]
    request = _submission(clip["sha256"], PAGE_ID).request
    command = regen.resolve_parent_authority(
        page_id=PAGE_ID,
        parent_generation_job_id=source_parent["job_id"],
        request=request,
    )
    assert command["masterSha256"] == clip["source"]["master"]["sha256"]


def test_flag_off_receipt_without_origin_matches_a_master_with_origin(
    source_parent, monkeypatch,
):
    """Flag OFF, the other half of the G39 gate on the lineage comparison.

    The recipe's master records an origin (o-origin-restore) while the flag
    is off, so the stored receipt legitimately lacks it: resolution must NOT
    refuse. Deleting the advertise_origin() term in expected_master_lineage
    would raise source_regeneration_master_mismatch here.
    """
    from dataclasses import replace

    monkeypatch.delenv(cp.ADVERTISE_ORIGIN_ENV, raising=False)
    origin = {
        "originSourceId": "vt5im2TRAKw",
        "originStartMs": 120_000,
        "originEndMs": 300_000,
    }
    resolve = cp._dossier_source_recipe

    def with_origin(payload):
        recipe = resolve(payload)
        return replace(recipe, masters=tuple(
            replace(master, origin=dict(origin)) for master in recipe.masters
        ))

    monkeypatch.setattr(cp, "_dossier_source_recipe", with_origin)
    clip = source_parent["job"]["clips"][0]
    assert "origin" not in clip["source"]["master"]
    request = _submission(clip["sha256"], PAGE_ID).request
    command = regen.resolve_parent_authority(
        page_id=PAGE_ID,
        parent_generation_job_id=source_parent["job_id"],
        request=request,
    )
    assert command["masterSha256"] == clip["source"]["master"]["sha256"]
