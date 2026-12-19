import concurrent.futures
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from routers import post_renders as routes
from services import post_render_jobs as jobs
from services.post_render import PostRenderRequest, sha256, source_visual_matches
from services.pool_supplied_pages import is_pool_supplied
from services import slot_source_regeneration as slot_source
from tests.test_post_render import NOW, actual_source, request as render_request


def _iso_ms(ms: int) -> str:
    """The real Worker-sent shape: an ISO 8601 string with milliseconds and a `Z` suffix."""
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"


def submission(*, slot_id="slot:fixture-a", source=b"source", program_id="playlist:fixture",
               planned_at=None, planned_at_ms=None, **treatment):
    request = render_request(sha256(source), slot_id=slot_id, program_id=program_id, **treatment)
    slot = {"schema_version": 4, "slot_id": request.slot_id, "page_id": request.page_id,
            "handle": request.account, "asset": {"sha256": request.source_sha256},
            "device_hint": {"device_serial": request.device_serial},
            "caption": {"text": request.caption}, "render_treatment": json.loads(request.render_treatment_json)}
    if planned_at is not None:
        slot["planned_at"] = planned_at
    if planned_at_ms is not None:
        slot["planned_at_ms"] = planned_at_ms
    raw = json.dumps(slot, separators=(",", ":"))
    request = PostRenderRequest.model_validate({**request.model_dump(by_alias=True), "slot_payload_sha256": sha256(raw.encode())})
    return jobs.RenderJobSubmission.model_validate({"schema": jobs.JOB_SCHEMA, "request": request,
        "slot_payload_json": raw, "source_provenance": {"schema": "posting-source-treatment/v1",
        "source_sha256": request.source_sha256, "source_visual_treatment_sha256": request.source_visual_treatment_sha256,
        "provenance_id": "generation:explicit-fixture"}})


def test_explicit_upright_submission_retains_exact_slot_and_treatment_hashes():
    payload = submission().model_dump(by_alias=True)
    slot = json.loads(payload["slot_payload_json"])
    slot["render_treatment"]["captionStyle"]["inverted"] = False
    treatment = json.dumps(slot["render_treatment"], sort_keys=True, separators=(",", ":"))
    payload["slot_payload_json"] = json.dumps(slot, separators=(",", ":"))
    payload["request"].update(
        render_treatment_json=treatment,
        treatment_sha256=sha256(treatment.encode()),
        slot_payload_sha256=sha256(payload["slot_payload_json"].encode()),
    )
    accepted = jobs.RenderJobSubmission.model_validate(payload)
    assert accepted.request.render_treatment_json == treatment
    assert accepted.request.treatment_sha256 == sha256(treatment.encode())
    assert accepted.slot_payload_json == payload["slot_payload_json"]
    assert accepted.request.slot_payload_sha256 == sha256(accepted.slot_payload_json.encode())


def _write_fake_render(output, request, *, clock_ms, final, qa=b"qa frame"):
    output.mkdir()
    (output / "final.mp4").write_bytes(final)
    (output / "qa.jpg").write_bytes(qa)
    receipt = {key: getattr(request, key) for key in ("slot_id", "slot_payload_sha256", "page_id", "program_id",
        "device_serial", "account", "source_sha256", "caption_sha256", "treatment_sha256", "renderer_id", "renderer_version")}
    receipt.update(schema="posting-prepared-artifact/v1", final_sha256=sha256(final), final_byte_length=len(final),
                   qa_frame_sha256=sha256(qa), final_object_key=f"posting/final/{sha256(final)}.mp4", mime_type="video/mp4",
                   width=1080, height=1920, duration_ms=1000, completed_at_ms=clock_ms())
    (output / "receipt.json").write_text(json.dumps(receipt, separators=(",", ":")))
    (output / "decode.json").write_text(json.dumps({"final_sha256": sha256(final), "qa_frame_sha256": sha256(qa),
        "decoded_video_frames": 30, "final_probe": {"duration_ms": 1000}}))


def fake_render(source, output, request, *, clock_ms, **_kwargs):
    _write_fake_render(
        output,
        request,
        clock_ms=clock_ms,
        final=b"final:" + request.slot_id.encode() + b":" + request.caption.encode(),
    )


def service(tmp_path, *, renderer=fake_render, fetcher=None, clock=None):
    return jobs.PostRenderJobs(tmp_path, renderer=renderer,
        fetcher=fetcher or (lambda _request, path: path.write_bytes(b"source")), clock_ms=clock or (lambda: NOW))


def test_enqueue_survives_new_instance_and_duplicate_requests_are_one_job(tmp_path):
    first = service(tmp_path)
    payload = submission()
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: first.enqueue(payload, "same-request"), range(8)))
    assert len({result["id"] for result in results}) == 1
    second = service(tmp_path)
    assert second.status(results[0]["id"])["state"] == "queued"
    assert second.run_one()
    assert second.status(results[0]["id"])["state"] == "succeeded"
    assert not second.run_one()
    assert first.enqueue(payload, "different-key")["id"] == results[0]["id"]
    with pytest.raises(jobs.RenderJobError) as error:
        first.enqueue(submission(program_id="playlist:changed"), "same-request")
    assert error.value.code == "idempotency_conflict"
    with pytest.raises(jobs.RenderJobError):
        first.enqueue(submission(slot_id="slot:other"), "different-key")


class Crash(BaseException):
    pass


@pytest.mark.parametrize("stage", ["fetch", "render", "success"])
def test_attempt_cleans_source_scratch_without_removing_output(tmp_path, stage):
    def fetch(_request, path):
        path.write_bytes(b"source")
        if stage == "fetch":
            raise jobs.RenderJobError("source_unavailable")

    def render(source, output, request, **kwargs):
        assert source.read_bytes() == b"source"
        fake_render(source, output, request, **kwargs)
        if stage == "render":
            raise ValueError("render verification failed")

    worker = service(tmp_path, fetcher=fetch, renderer=render)
    job = worker.enqueue(submission(), "scratch-cleanup")
    assert worker.run_one()
    row = worker._row(job["id"])
    assert not (worker._output(row).parent / "source.mp4").exists()
    assert row["state"] == {"fetch": "queued", "render": "failed", "success": "succeeded"}[stage]
    if stage != "fetch":
        assert (worker._output(row) / "final.mp4").exists()
        assert (worker._output(row) / "receipt.json").exists()


def test_restart_recovers_completed_uncommitted_result_without_rendering_twice(tmp_path, monkeypatch):
    calls = []
    def renderer(*args, **kwargs):
        calls.append(1)
        return fake_render(*args, **kwargs)
    first = service(tmp_path, renderer=renderer)
    job = first.enqueue(submission(), "crash-after-output")
    monkeypatch.setattr(first, "_finish", lambda *_: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):
        first.run_one()
    assert first.status(job["id"])["state"] == "running"
    second = service(tmp_path, renderer=renderer)
    assert second.run_one()
    assert second.status(job["id"])["state"] == "succeeded"
    assert second.status(job["id"])["attempts"] == 1
    assert calls == [1]


def test_restart_fences_incomplete_attempt_and_never_serves_partial_bytes(tmp_path):
    def interrupted(_source, output, _request, **_kwargs):
        output.mkdir()
        (output / "final.mp4").write_bytes(b"partial")
        raise Crash()
    first = service(tmp_path, renderer=interrupted)
    job = first.enqueue(submission(), "crash-partial-output")
    with pytest.raises(Crash):
        first.run_one()
    old = first._row(job["id"])
    with pytest.raises(jobs.RenderJobError):
        first.artifact(job["id"], "final")
    second = service(tmp_path)
    assert second.run_one()
    current = second._row(job["id"])
    assert current["attempt_id"] != old["attempt_id"]
    assert current["attempts"] == 2
    assert second.artifact(job["id"], "final").read_bytes().startswith(b"final:")
    assert first._output(old).joinpath("final.mp4").read_bytes() == b"partial"


def test_busy_job_does_not_block_another_and_cannot_be_claimed_twice(tmp_path):
    entered, release = threading.Event(), threading.Event()
    def renderer(source, output, request, **kwargs):
        if request.slot_id == "slot:slow":
            entered.set()
            assert release.wait(5)
        fake_render(source, output, request, **kwargs)
    first = service(tmp_path, renderer=renderer)
    slow = first.enqueue(submission(slot_id="slot:slow"), "slow-request")
    fast = first.enqueue(submission(slot_id="slot:fast"), "fast-request")
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(first.run_one)
        assert entered.wait(2)
        second = service(tmp_path, renderer=renderer)
        assert second.run_one()
        assert second.status(fast["id"])["state"] == "succeeded"
        assert second.status(slow["id"])["attempts"] == 1
        release.set()
        assert future.result(timeout=2)


@pytest.mark.parametrize("raw,expected", [
    (None, 2), ("1", 1), ("2", 2), ("4", 4), ("0", 2), ("5", 2), ("-1", 2), ("abc", 2), (" 3 ", 3),
])
def test_worker_count_env_clamped_1_to_4_with_fallback_on_invalid(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv("CONTENT_LAB_POST_RENDER_WORKERS", raising=False)
    else:
        monkeypatch.setenv("CONTENT_LAB_POST_RENDER_WORKERS", raw)
    assert jobs._worker_count() == expected


def test_worker_count_drives_both_permit_count_and_thread_count(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_WORKERS", "3")
    worker = service(tmp_path)
    assert worker.worker_count == 3
    worker.start()
    try:
        assert len(worker._threads) == 3
        assert all(thread.is_alive() for thread in worker._threads)
    finally:
        worker.stop()


def test_worker_count_of_one_limits_concurrent_permits_to_one(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_WORKERS", "1")
    entered, release = threading.Event(), threading.Event()
    def renderer(source, output, request, **kwargs):
        if request.slot_id == "slot:slow":
            entered.set()
            assert release.wait(5)
        fake_render(source, output, request, **kwargs)
    first = service(tmp_path, renderer=renderer)
    assert first.worker_count == 1
    slow = first.enqueue(submission(slot_id="slot:slow"), "slow-request")
    fast = first.enqueue(submission(slot_id="slot:fast"), "fast-request")
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(first.run_one)
        assert entered.wait(2)
        second = service(tmp_path, renderer=renderer)
        assert second.worker_count == 1
        # The single configured permit is already held by `first`; a second
        # worker configured the same way must not be able to acquire one.
        assert second.run_one() is False
        release.set()
        assert future.result(timeout=2)
    assert first.status(slow["id"])["state"] == "succeeded"
    assert first.status(fast["id"])["state"] == "queued"


def test_planned_at_iso_string_is_parsed_from_a_realistic_worker_payload_fragment():
    # The real cp_schedule_slots.payload_json shape the Worker sends as slot_payload_json:
    # a top-level ISO 8601 `planned_at` with a trailing Z, not `planned_at_ms`.
    fragment = json.dumps({"planned_at": "2026-09-25T18:20:00.000Z",
                            "expires_at": "2026-09-25T19:20:00.000Z", "format": "truck-scenic"})
    expected = int(datetime(2026, 9, 25, 18, 20, 0, tzinfo=timezone.utc).timestamp() * 1000)
    assert jobs._planned_at_ms(fragment) == expected


@pytest.mark.parametrize("slot_json,expected", [
    (json.dumps({"planned_at_ms": 123}), 123),
    (json.dumps({"planned_at": "not-a-timestamp", "planned_at_ms": 456}), 456),
    (json.dumps({"planned_at": "not-a-timestamp"}), None),
    (json.dumps({}), None),
    ("not json", None),
    (json.dumps([1, 2, 3]), None),
    (json.dumps({"planned_at_ms": -5}), None),
    (json.dumps({"planned_at_ms": True}), None),
    (json.dumps({"planned_at": None, "planned_at_ms": 789}), 789),
])
def test_planned_at_ms_is_the_fallback_and_malformed_input_returns_none(slot_json, expected):
    assert jobs._planned_at_ms(slot_json) == expected


def test_earlier_planned_job_claimed_before_older_created_later_planned_job(tmp_path):
    now = [NOW]
    worker = service(tmp_path, clock=lambda: now[0])
    older_but_far = worker.enqueue(submission(slot_id="slot:far-deadline", planned_at=_iso_ms(NOW + 10_000_000)), "far-deadline")
    now[0] += 60_000
    newer_but_near = worker.enqueue(submission(slot_id="slot:near-deadline", planned_at=_iso_ms(NOW + 1_000)), "near-deadline")
    assert worker.status(older_but_far["id"])["created_at_ms"] < worker.status(newer_but_near["id"])["created_at_ms"]

    assert worker.run_one()
    assert worker.status(newer_but_near["id"])["state"] == "succeeded"
    assert worker.status(older_but_far["id"])["state"] == "queued"

    assert worker.run_one()
    assert worker.status(older_but_far["id"])["state"] == "succeeded"


def test_jobs_without_planned_at_fall_back_to_created_at_ms_fifo_and_sort_after_planned(tmp_path):
    now = [NOW]
    worker = service(tmp_path, clock=lambda: now[0])
    unplanned_first = worker.enqueue(submission(slot_id="slot:unplanned-first"), "unplanned-first")
    now[0] += 1_000
    planned = worker.enqueue(submission(slot_id="slot:planned", planned_at=_iso_ms(NOW + 500_000)), "planned-job")
    now[0] += 1_000
    unplanned_second = worker.enqueue(submission(slot_id="slot:unplanned-second"), "unplanned-second")

    # Any job carrying a parseable planned_at is claimed before unplanned (NULL) jobs,
    # regardless of creation order; unplanned jobs then fall back to created_at_ms FIFO
    # among themselves.
    assert worker.run_one()
    assert worker.status(planned["id"])["state"] == "succeeded"
    assert worker.status(unplanned_first["id"])["state"] == "queued"
    assert worker.status(unplanned_second["id"])["state"] == "queued"

    assert worker.run_one()
    assert worker.status(unplanned_first["id"])["state"] == "succeeded"
    assert worker.status(unplanned_second["id"])["state"] == "queued"

    assert worker.run_one()
    assert worker.status(unplanned_second["id"])["state"] == "succeeded"


def test_running_restart_recovery_row_is_claimed_before_a_near_deadline_queued_job(tmp_path):
    now = [NOW]
    worker = service(tmp_path, clock=lambda: now[0])
    stuck = worker.enqueue(submission(slot_id="slot:stuck-running"), "stuck-running")
    with worker._db() as db:
        db.execute("UPDATE jobs SET state='running', attempt_id=? WHERE id=?", ("stale-attempt", stuck["id"]))
    now[0] += 1_000
    near_deadline = worker.enqueue(submission(slot_id="slot:near-deadline-queued", planned_at=_iso_ms(NOW + 1_000)), "near-deadline-queued")

    # _execute() treats a 'running' row it can't recover as a fresh attempt; either
    # way it must be picked ahead of a queued job with an earlier planned_at.
    assert worker.run_one()
    assert worker.status(stuck["id"])["state"] in {"running", "succeeded", "failed"}
    assert worker.status(near_deadline["id"])["state"] == "queued"


_LEGACY_JOBS_SCHEMA = """
    CREATE TABLE jobs (
        id TEXT PRIMARY KEY, slot_id TEXT NOT NULL, slot_hash TEXT NOT NULL,
        request_hash TEXT NOT NULL, submission_json TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','failed','regeneration_needed')),
        attempt_id TEXT, attempts INTEGER NOT NULL DEFAULT 0,
        available_at_ms INTEGER NOT NULL, created_at_ms INTEGER NOT NULL,
        updated_at_ms INTEGER NOT NULL, error_code TEXT, receipt_sha256 TEXT,
        UNIQUE(slot_id,slot_hash));
    CREATE TABLE idempotency (
        key TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id), request_hash TEXT NOT NULL);
    CREATE TABLE provenance_updates (
        id INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
        old_submission_json TEXT NOT NULL, new_request_hash TEXT NOT NULL, updated_at_ms INTEGER NOT NULL);
    CREATE TABLE attempts (
        id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
        state TEXT NOT NULL, started_at_ms INTEGER NOT NULL, ended_at_ms INTEGER, error_code TEXT);
"""


def test_old_schema_db_backfills_planned_at_ms_on_next_init_and_skips_bad_rows(tmp_path):
    import sqlite3
    good_payload = submission(slot_id="slot:pre-deploy", planned_at=_iso_ms(NOW + 1_000)).model_dump_json(by_alias=True)
    connection = sqlite3.connect(tmp_path / "jobs.sqlite")
    connection.executescript(_LEGACY_JOBS_SCHEMA)
    connection.executemany(
        "INSERT INTO jobs(id,slot_id,slot_hash,request_hash,submission_json,state,available_at_ms,created_at_ms,updated_at_ms) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        [("render_pre_deploy", "slot:pre-deploy", "legacy-hash-a", "legacy-request-a", good_payload, "queued", NOW, NOW, NOW),
         ("render_pre_deploy_bad", "slot:pre-deploy-bad", "legacy-hash-b", "legacy-request-b", "not valid json", "failed", NOW, NOW, NOW)])
    connection.commit()
    connection.close()

    worker = service(tmp_path)

    with worker._db() as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)").fetchall()}
    assert "planned_at_ms" in columns
    assert worker._row("render_pre_deploy")["planned_at_ms"] == NOW + 1_000
    assert worker._row("render_pre_deploy_bad")["planned_at_ms"] is None

    # A restart (a second init against the same durable root) must be idempotent:
    # the already-backfilled row and the already-attempted bad row are left alone.
    again = service(tmp_path)
    assert again._row("render_pre_deploy")["planned_at_ms"] == NOW + 1_000
    assert again._row("render_pre_deploy_bad")["planned_at_ms"] is None


def test_transient_retries_back_off_and_stop_after_three_attempts(tmp_path):
    now = [NOW]
    def unavailable(_request, _path):
        raise jobs.RenderJobError("source_unavailable")
    worker = service(tmp_path, fetcher=unavailable, clock=lambda: now[0])
    job = worker.enqueue(submission(), "bounded-retry")
    for attempt in range(1, 4):
        assert worker.run_one()
        state = worker.status(job["id"])
        assert state["attempts"] == attempt
        assert state["state"] == ("failed" if attempt == 3 else "queued")
        assert not worker.run_one()
        now[0] += 60_000
    assert not worker.status(job["id"])["retryable"]
    with pytest.raises(jobs.RenderJobError):
        worker.retry(job["id"])


def test_fresh_key_reopens_exhausted_source_response_job_once(tmp_path):
    def rejected(_request, _path):
        raise jobs.RenderJobError("source_response_rejected")
    worker = service(tmp_path, fetcher=rejected)
    request = submission()
    job = worker.enqueue(request, "original-source-request")
    for attempt in range(1, 4):
        assert worker.run_one()
        assert worker.status(job["id"])["attempts"] == attempt
        if attempt < 3:
            worker.retry(job["id"])
    assert worker.status(job["id"])["error_code"] == "source_response_rejected"

    recovered = worker.enqueue(request, "source-route-repaired")
    assert recovered["state"] == "queued"
    assert recovered["attempts"] == 0
    worker.fetcher = lambda _request, path: path.write_bytes(b"source")
    assert worker.run_one()
    assert worker.status(job["id"])["state"] == "succeeded"

    # The recovery key is durable. Its replay observes success and cannot
    # reset the same job a second time.
    replay = service(tmp_path).enqueue(request, "source-route-repaired")
    assert replay["state"] == "succeeded"
    assert replay["attempts"] == 1


@pytest.mark.parametrize("change", ["wrong_source", "wrong_treatment", "slot_binding", "malformed_slot"])
def test_missing_or_rebound_provenance_and_slot_are_rejected(change):
    payload = submission().model_dump(by_alias=True)
    if change == "missing":
        del payload["source_provenance"]
    elif change == "wrong_source":
        payload["source_provenance"]["source_sha256"] = "0" * 64
    elif change == "wrong_treatment":
        payload["source_provenance"]["source_visual_treatment_sha256"] = "0" * 64
    elif change == "slot_binding":
        payload["request"]["account"] = "another.account"
    else:
        payload["slot_payload_json"] = "[]"
        payload["request"]["slot_payload_sha256"] = sha256(b"[]")
    with pytest.raises(ValidationError):
        jobs.RenderJobSubmission.model_validate(payload)


def client_for(worker, monkeypatch):
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "only-this-test-service-token")
    monkeypatch.setattr(routes, "service", lambda: worker)
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/control-plane")
    return TestClient(app)


def test_all_job_and_artifact_routes_require_auth_and_preserve_readiness(tmp_path, monkeypatch):
    worker = service(tmp_path)
    client = client_for(worker, monkeypatch)
    path = "/api/control-plane/v1/post-renders"
    payload = submission().model_dump(by_alias=True)
    assert client.post(path, json=payload).status_code == 401
    headers = {"Authorization": "Bearer only-this-test-service-token", "X-RT-Page-Id": "page-a", "Idempotency-Key": "api-request"}
    response = client.post(path, json=payload, headers=headers)
    assert response.status_code == 202
    job = response.json()
    wrong_page = {**headers, "X-RT-Page-Id": "other-page"}
    assert client.get(path + "/" + job["id"], headers=wrong_page).status_code == 404
    assert client.get(path + "/" + job["id"] + "/artifacts/final", headers=wrong_page).status_code == 404
    for url in (path + "/" + job["id"], path + "/" + job["id"] + "/artifacts/final"):
        assert client.get(url).status_code == 401
    assert client.post(path + "/" + job["id"] + "/retry").status_code == 401
    final_url = path + "/" + job["id"] + "/artifacts/final"
    assert client.get(final_url, headers=headers).status_code == 409
    worker.run_one()
    final = client.get(final_url, headers=headers)
    assert final.status_code == 200 and final.content.startswith(b"final:")
    assert final.headers["cache-control"] == "no-store"
    worker.artifact(job["id"], "final").write_bytes(b"tampered")
    assert client.get(final_url, headers=headers).status_code == 409
    assert "only-this-test-service-token" not in client.get(path + "/" + job["id"], headers=headers).text


@pytest.mark.parametrize("page_header,status", [
    (None, 400), (" acct:x", 400), ("x" * 513, 400), ("acct:x", 404),
], ids=["missing", "padded", "too-long", "mismatched-body-page"])
def test_submit_page_id_header_refusals_enqueue_nothing(tmp_path, monkeypatch, page_header, status):
    worker = service(tmp_path)
    client = client_for(worker, monkeypatch)
    path = "/api/control-plane/v1/post-renders"
    headers = {"Authorization": "Bearer only-this-test-service-token", "Idempotency-Key": "page-header-refusal"}
    if page_header is not None:
        headers["X-RT-Page-Id"] = page_header
    payload = submission().model_dump(by_alias=True)
    response = client.post(path, json=payload, headers=headers)
    assert response.status_code == status
    with sqlite3.connect(tmp_path / "jobs.sqlite") as db:
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
    assert worker.run_one() is False


def source_response(data=b"source", **headers):
    values = {"content-type": "video/mp4", "content-length": str(len(data)), "x-source-sha256": sha256(data)}
    values.update(headers)
    return httpx.Response(200, headers=values, stream=httpx.ByteStream(data))


def test_source_fetch_uses_dedicated_machine_origin_and_preserves_page_media_origin(tmp_path, monkeypatch):
    from routers.control_plane import _source_media_origin

    monkeypatch.setenv("CONTENT_LAB_CONTROL_PLANE_ORIGIN", "https://control.risingtidesviral.com")
    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_SOURCE_ORIGIN", "https://content-buckets.risingtidesviral.com/")
    monkeypatch.setenv("CONTROL_PLANE_SERVICE_ID", "service-id")
    monkeypatch.setenv("CONTROL_PLANE_SERVICE_SECRET", "service-secret")
    seen = []
    request = submission().request
    def handle(incoming):
        seen.append(incoming)
        return source_response()
    settings = jobs.SourceSettings.from_environment()
    target = tmp_path / "source.mp4"
    jobs.fetch_source(request, target, settings, transport=httpx.MockTransport(handle))
    assert target.read_bytes() == b"source"
    assert seen[0].url.host == "content-buckets.risingtidesviral.com"
    assert seen[0].url.path.startswith("/api/control-plane/v1/service/posting/v1/artifacts/")
    assert _source_media_origin() == "https://control.risingtidesviral.com"
    assert seen[0].url.params["slot_payload_sha256"] == request.slot_payload_sha256
    assert seen[0].headers["CF-Access-Client-Id"] == "service-id"
    assert seen[0].headers["CF-Access-Client-Secret"] == "service-secret"
    assert "%3A" in seen[0].url.raw_path.decode()
    assert "service-secret" not in repr(settings)


@pytest.mark.parametrize("missing", ["CONTENT_LAB_POST_RENDER_SOURCE_ORIGIN", "CONTROL_PLANE_SERVICE_ID", "CONTROL_PLANE_SERVICE_SECRET"])
def test_source_settings_require_machine_configuration_without_browser_fallback(monkeypatch, missing):
    monkeypatch.setenv("CONTENT_LAB_CONTROL_PLANE_ORIGIN", "https://control.risingtidesviral.com")
    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_SOURCE_ORIGIN", "https://content-buckets.risingtidesviral.com")
    monkeypatch.setenv("CONTROL_PLANE_SERVICE_ID", "service-id")
    monkeypatch.setenv("CONTROL_PLANE_SERVICE_SECRET", "service-secret")
    monkeypatch.delenv(missing)
    with pytest.raises(jobs.RenderJobError, match="source_service_not_configured"):
        jobs.SourceSettings.from_environment()


@pytest.mark.parametrize("kind", ["redirect", "forbidden", "missing", "digest", "length", "encoding"])
def test_source_fetch_refuses_redirects_revocation_and_mismatched_response(tmp_path, kind):
    seen = []
    def handle(incoming):
        seen.append(incoming)
        if kind == "redirect":
            return httpx.Response(302, headers={"location": "http://127.0.0.1/private"})
        if kind in {"forbidden", "missing"}:
            return httpx.Response(403 if kind == "forbidden" else 404)
        if kind == "digest":
            return source_response(**{"x-source-sha256": "0" * 64})
        if kind == "length":
            return source_response(**{"content-length": "1"})
        return source_response(**{"content-encoding": "gzip"})
    target = tmp_path / "source.mp4"
    with pytest.raises(jobs.RenderJobError):
        jobs.fetch_source(submission().request, target, jobs.SourceSettings("https://control.example", "id", "secret"), transport=httpx.MockTransport(handle))
    assert len(seen) == 1 and not target.exists()


@pytest.mark.parametrize("origin", ["http://localhost", "https://user:secret@example.com", "https://example.com/path", "https://example.com?url=bad"])
def test_source_origin_is_server_owned_https_only(origin):
    with pytest.raises(jobs.RenderJobError):
        jobs.SourceSettings(origin, "id", "secret")


def test_real_durable_job_produces_and_serves_final_artifact(actual_source, tmp_path, monkeypatch):
    source_bytes = actual_source.read_bytes()
    worker = jobs.PostRenderJobs(tmp_path, fetcher=lambda _request, path: path.write_bytes(source_bytes), clock_ms=lambda: NOW)
    client = client_for(worker, monkeypatch)
    headers = {"Authorization": "Bearer only-this-test-service-token", "X-RT-Page-Id": "page-a", "Idempotency-Key": "real-render-request"}
    response = client.post("/api/control-plane/v1/post-renders", json=submission(source=source_bytes).model_dump(by_alias=True), headers=headers)
    assert response.status_code == 202
    assert worker.run_one()
    job = worker.status(response.json()["id"])
    assert job["state"] == "succeeded"
    final = client.get(job["artifacts"]["final"], headers=headers)
    receipt_response = client.get(job["artifacts"]["receipt"], headers=headers)
    receipt = receipt_response.json()
    assert sha256(final.content) == receipt["final_sha256"]
    assert sha256(receipt_response.content) == job["receipt_sha256"]
    assert (receipt["width"], receipt["height"]) == (1080, 1920)


def test_missing_provenance_is_a_durable_local_regeneration_state(tmp_path):
    payload = submission().model_dump(by_alias=True)
    del payload["source_provenance"]
    request = jobs.RenderJobSubmission.model_validate(payload)
    worker = service(tmp_path, fetcher=lambda *_: pytest.fail("must not fetch without provenance"))
    result = worker.enqueue(request, "missing-provenance")
    assert result["state"] == "regeneration_needed"
    assert result["next_action"] == "regenerate_source_with_treatment_provenance"
    assert result["attempts"] == 0
    assert not worker.run_one()
    assert service(tmp_path).status(result["id"])["state"] == "regeneration_needed"
    healthy = worker.enqueue(submission(slot_id="slot:healthy"), "healthy-provenance")
    worker.fetcher = lambda _request, path: path.write_bytes(b"source")
    assert worker.run_one()
    assert worker.status(healthy["id"])["state"] == "succeeded"


def vault_pool_submission(*, page_id, account, slot_id):
    """The Worker pool contract: finished clip, no producer receipt.

    The production render_962f/render_967c/render_1926 payloads are not kept
    in this repository.  This preserves their relevant Worker shape: a
    vault_pool finished clip with null source_provenance and no visual receipt.
    """
    payload = submission(slot_id=slot_id, source=b"vault-pool-finished-clip").model_dump(by_alias=True)
    payload["source_provenance"] = None
    payload["request"]["page_id"] = page_id
    payload["request"]["account"] = account
    payload["request"]["source_visual_treatment_json"] = None
    payload["request"]["source_visual_treatment_sha256"] = None
    slot = json.loads(payload["slot_payload_json"])
    slot.update(page_id=page_id, handle=account)
    payload["slot_payload_json"] = json.dumps(slot, separators=(",", ":"))
    payload["request"]["slot_payload_sha256"] = sha256(payload["slot_payload_json"].encode())
    return jobs.RenderJobSubmission.model_validate(payload)


@pytest.mark.parametrize(("failed_job_id", "page_id", "account"), [
    ("render_962f", "acct:living-our-lives6", "living.our.lives6"),
    ("render_967c", "acct:chemically-lit", "chemically.lit"),
    ("render_1926", "acct:sunsetsoul46", "golden.szn4"),
])
def test_vault_pool_finished_clip_without_receipt_queues_and_renders(tmp_path, failed_job_id, page_id, account):
    rendered = []
    def renderer(source, output, request, **kwargs):
        rendered.append((source.read_bytes(), request.page_id, kwargs))
        fake_render(source, output, request, **kwargs)

    worker = service(tmp_path, renderer=renderer,
                     fetcher=lambda _request, path: path.write_bytes(b"vault-pool-finished-clip"))
    accepted = worker.enqueue(
        vault_pool_submission(page_id=page_id, account=account, slot_id="slot:" + failed_job_id),
        "vault-pool-" + failed_job_id,
    )
    assert accepted["state"] == "queued"
    assert accepted["error_code"] is None
    assert worker.run_one()
    assert worker.status(accepted["id"])["state"] == "succeeded"
    assert rendered == [(b"vault-pool-finished-clip", page_id,
                         {"clock_ms": worker.clock_ms, "allow_pool_supplied_without_provenance": True})]


def _pool_origin(payload):
    sha = payload["request"]["source_sha256"]
    return {"kind": "vault_pool", "source_sha256": sha, "r2_key": f"videos/{sha}.mp4"}


def vault_pool_attested_submission(*, page_id, account, slot_id):
    """The Worker pool contract since 2026-12-03 (F-POOL-ORIGIN-1203): a finished
    clip, no producer receipt, and the Worker's per-asset ``source_origin``."""
    payload = vault_pool_submission(page_id=page_id, account=account, slot_id=slot_id).model_dump(by_alias=True)
    payload["source_origin"] = _pool_origin(payload)
    return jobs.RenderJobSubmission.model_validate(payload)


UNLISTED_POOL_PAGES = ("acct:never-listed-pool-page", "page-a", "acct:chemically-lit2")


@pytest.mark.parametrize("page_id", UNLISTED_POOL_PAGES)
def test_worker_attested_vault_pool_clip_on_an_unlisted_page_queues_and_renders(tmp_path, page_id):
    """Miles 11-29 -> 12-03, Johnny 11-19, Burnt Mill 11-20, BTL 11-24: a page
    that starts taking pool clips must never again wait for a human to add it
    to recipes/pool-supplied-pages.v1.json. The Worker's attestation is enough."""
    assert not is_pool_supplied(page_id)
    rendered = []
    def renderer(source, output, request, **kwargs):
        rendered.append((source.read_bytes(), request, kwargs))
        fake_render(source, output, request, **kwargs)

    worker = service(tmp_path, renderer=renderer,
                     fetcher=lambda _request, path: path.write_bytes(b"vault-pool-finished-clip"))
    accepted = worker.enqueue(
        vault_pool_attested_submission(page_id=page_id, account="pool.account", slot_id="slot:attested-" + page_id),
        "attested-" + sha256(page_id.encode())[:16],
    )
    assert accepted["state"] == "queued"
    assert accepted["error_code"] is None
    assert worker.run_one()
    assert worker.status(accepted["id"])["state"] == "succeeded"
    (source_bytes, request, kwargs), = rendered
    assert source_bytes == b"vault-pool-finished-clip"
    assert kwargs["allow_pool_supplied_without_provenance"] is True
    origin = kwargs["source_origin"]
    assert origin.model_dump() == _pool_origin({"request": {"source_sha256": request.source_sha256}})
    # The real renderer gate re-checks the same authority itself: with the
    # attestation it opens for this unlisted page; without it, it stays shut.
    assert source_visual_matches(request, allow_pool_supplied_without_provenance=True, source_origin=origin)
    assert not source_visual_matches(request, allow_pool_supplied_without_provenance=True)


def test_runner_pool_kwargs_are_accepted_by_both_renderers_and_open_the_timed_gate():
    """The runner dispatches by request schema (render_prepared_post). Both
    renderers must take the exact kwargs it passes for an attested pool clip,
    or a timed (lyric) slot on a pool page fails render_failed for good."""
    import inspect
    from services import post_render_timed as timed
    from tests.test_post_render_timed import request as timed_request

    payload = vault_pool_submission(page_id="acct:never-listed-pool-page", account="pool.account",
                                    slot_id="slot:kwargs").model_dump(by_alias=True)
    origin = jobs.VaultPoolOrigin.model_validate(_pool_origin(payload))
    runner_kwargs = {"clock_ms": lambda: 0, "allow_pool_supplied_without_provenance": True, "source_origin": origin}
    for renderer in (jobs.render_post, timed.render_timed_post):
        inspect.signature(renderer).bind(Path("source.mp4"), Path("out"), None, **runner_kwargs)
    timed_req = timed_request()
    timed_payload = timed_req.model_dump(by_alias=True)
    timed_payload.update(page_id="acct:never-listed-pool-page", source_visual_treatment_json=None,
                         source_visual_treatment_sha256=None)
    timed_req = type(timed_req).model_validate(timed_payload)
    timed_origin = jobs.VaultPoolOrigin(kind="vault_pool", source_sha256=timed_req.source_sha256,
                                        r2_key=f"videos/{timed_req.source_sha256}.mp4")
    assert source_visual_matches(timed_req, allow_pool_supplied_without_provenance=True, source_origin=timed_origin)
    assert not source_visual_matches(timed_req, allow_pool_supplied_without_provenance=True)
    assert not source_visual_matches(timed_req, allow_pool_supplied_without_provenance=True, source_origin=origin)


def test_attested_pool_clip_hashes_the_bytes_it_names(tmp_path):
    """The attestation names a sha; the fetcher still refuses bytes that do not hash to it."""
    worker = service(tmp_path, renderer=lambda *_a, **_k: pytest.fail("must not render unverified bytes"),
                     fetcher=lambda request, path: (_ for _ in ()).throw(jobs.RenderJobError("source_sha256_mismatch")))
    accepted = worker.enqueue(
        vault_pool_attested_submission(page_id="acct:never-listed-pool-page", account="pool.account", slot_id="slot:wrong-bytes"),
        "attested-wrong-bytes")
    assert accepted["state"] == "queued"
    assert worker.run_one()
    status = worker.status(accepted["id"])
    assert status["state"] in {"queued", "failed"}
    assert status["error_code"] == "source_sha256_mismatch"


@pytest.mark.parametrize("change", ["kind", "sha", "r2_key", "with_receipt", "extra_field"])
def test_source_origin_must_bind_to_the_exact_request(change):
    payload = vault_pool_submission(page_id="acct:never-listed-pool-page", account="pool.account",
                                    slot_id="slot:origin-binding").model_dump(by_alias=True)
    payload["source_origin"] = _pool_origin(payload)
    if change == "kind":
        payload["source_origin"]["kind"] = "content_lab"
    elif change == "sha":
        payload["source_origin"]["source_sha256"] = "0" * 64
    elif change == "r2_key":
        payload["source_origin"]["r2_key"] = "videos/" + "0" * 64 + ".mp4"
    elif change == "with_receipt":
        receipted = submission(slot_id="slot:origin-binding").model_dump(by_alias=True)
        payload = {**receipted, "source_origin": _pool_origin(receipted)}
    else:
        payload["source_origin"]["bucket"] = "content"
    with pytest.raises(ValidationError):
        jobs.RenderJobSubmission.model_validate(payload)


def test_submissions_without_source_origin_hash_exactly_as_before_the_field_existed(tmp_path):
    """Adding the optional field must not change any stored request_hash: a key
    replayed across the deploy returns its job instead of idempotency_conflict."""
    before = vault_pool_submission(page_id="acct:chemically-lit", account="chemically.lit", slot_id="slot:hash-stable")
    legacy_payload = before.model_dump(by_alias=True)
    legacy_payload.pop("source_origin")
    assert "source_origin" not in jobs.submission_json(before)
    assert json.loads(jobs.submission_json(before)) == json.loads(json.dumps(legacy_payload))
    worker = service(tmp_path)
    first = worker.enqueue(jobs.RenderJobSubmission.model_validate(legacy_payload), "hash-stable-key")
    replay = worker.enqueue(jobs.RenderJobSubmission.model_validate({**legacy_payload, "source_origin": None}), "hash-stable-key")
    assert replay["id"] == first["id"]
    assert replay["state"] == "queued"


def test_non_pool_or_lookalike_without_provenance_stays_regeneration_needed(tmp_path):
    worker = service(tmp_path, fetcher=lambda *_: pytest.fail("must not fetch without provenance"))
    for page_id in ("page-a", "acct:chemically-lit2"):
        request = vault_pool_submission(page_id=page_id, account="ordinary.account", slot_id="slot:" + page_id)
        accepted = worker.enqueue(request, "ordinary-" + sha256(page_id.encode())[:16])
        assert accepted["state"] == "regeneration_needed"
        assert accepted["error_code"] == "source_treatment_provenance_missing"
    assert not worker.run_one()


def test_pool_page_with_mismatched_provenance_stays_regeneration_needed(tmp_path):
    request = vault_pool_submission(page_id="acct:chemically-lit", account="chemically.lit", slot_id="slot:pool-mismatch")
    payload = request.model_dump(by_alias=True)
    different = json.dumps({"filters": {}, "clipSpeed": 2, "clipCrop": {"zoom": 1, "focusX": 0.5, "focusY": 0.5}}, separators=(",", ":"))
    payload["request"]["source_visual_treatment_json"] = different
    payload["request"]["source_visual_treatment_sha256"] = sha256(different.encode())
    payload["source_provenance"] = {"schema": "posting-source-treatment/v1",
                                     "source_sha256": payload["request"]["source_sha256"],
                                     "source_visual_treatment_sha256": sha256(different.encode()),
                                     "provenance_id": "generation:mismatched-pool-source"}
    worker = service(tmp_path)
    accepted = worker.enqueue(jobs.RenderJobSubmission.model_validate(payload), "pool-mismatched-provenance")
    assert accepted["state"] == "regeneration_needed"
    assert accepted["error_code"] == "source_treatment_mismatch"


def test_explicit_unlock_releases_ownership_despite_inherited_file_description(tmp_path):
    import os
    import signal
    path = tmp_path / "owner.lock"
    lock = jobs._locked(path)
    assert lock is not None
    ready_read, ready_write = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(ready_read)
        os.write(ready_write, b"ready")
        while True:
            signal.pause()
    os.close(ready_write)
    try:
        assert os.read(ready_read, 5) == b"ready"
        with lock:
            assert jobs._locked(path) is None
        replacement = jobs._locked(path)
        assert replacement is not None
        with replacement:
            pass
    finally:
        os.close(ready_read)
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)


def test_new_provenance_unblocks_same_slot_and_old_enqueue_replay_preserves_it(tmp_path):
    original_payload = submission().model_dump(by_alias=True)
    original_payload["source_provenance"] = None
    original_payload["request"]["source_visual_treatment_json"] = None
    original_payload["request"]["source_visual_treatment_sha256"] = None
    original = jobs.RenderJobSubmission.model_validate(original_payload)
    worker = service(tmp_path)
    first = worker.enqueue(original, "original-lost-response")
    assert first["state"] == "regeneration_needed"
    refreshed = worker.provide_provenance(first["id"], submission())
    assert refreshed["id"] == first["id"] and refreshed["state"] == "queued"
    replay = worker.enqueue(original, "original-lost-response")
    assert replay["id"] == first["id"] and replay["state"] == "queued"
    current = jobs.RenderJobSubmission.model_validate_json(worker._row(first["id"])["submission_json"])
    assert current.source_provenance is not None
    with pytest.raises(jobs.RenderJobError):
        worker.enqueue(submission(program_id="playlist:other"), "original-lost-response")
    assert worker.run_one()
    assert worker.status(first["id"])["state"] == "succeeded"
    with pytest.raises(jobs.RenderJobError):
        worker.provide_provenance(first["id"], submission(program_id="playlist:other"))


def _run_succeeded(tmp_path, *, clock=None, idempotency="retire-request"):
    worker = service(tmp_path, clock=clock)
    job = worker.enqueue(submission(), idempotency)
    assert worker.run_one()
    assert worker.status(job["id"])["state"] == "succeeded"
    return worker, job


def test_acknowledge_gates_on_succeeded_and_is_idempotent(tmp_path):
    worker, job = _run_succeeded(tmp_path)
    with pytest.raises(jobs.RenderJobError, match="job_not_found"):
        worker.acknowledge(job["id"] + "-nope")
    # A queued (not-yet-rendered) job cannot be acknowledged.
    queued = worker.enqueue(submission(slot_id="slot:queued-ack"), "queued-ack")
    with pytest.raises(jobs.RenderJobError, match="acknowledge_not_ready"):
        worker.acknowledge(queued["id"])

    first = worker.acknowledge(job["id"])
    assert first["acknowledged_at_ms"] is not None
    replay = worker.acknowledge(job["id"])
    assert replay["acknowledged_at_ms"] == first["acknowledged_at_ms"]


def test_retire_removes_media_but_keeps_hash_and_idempotency_authority(tmp_path):
    worker, job = _run_succeeded(tmp_path, idempotency="retire-tombstone")
    worker.acknowledge(job["id"])
    attempt_dir = worker._output(worker._row(job["id"])).parent.parent
    assert attempt_dir.exists()

    receipt_sha = worker.status(job["id"])["receipt_sha256"]
    worker.retire(job["id"])

    assert not attempt_dir.exists()
    status = worker.status(job["id"])
    assert status["state"] == "succeeded"
    assert status["receipt_sha256"] == receipt_sha
    assert status["retired_at_ms"] is not None
    # The durable tombstone keeps the row and idempotency authoritative.
    replay = service(tmp_path).enqueue(submission(), "retire-tombstone")
    assert replay["id"] == job["id"]
    assert replay["state"] == "succeeded"
    # Artifacts are no longer served once retired.
    with pytest.raises(jobs.RenderJobError, match="artifact_not_ready"):
        worker.artifact(job["id"], "final")


def test_retirement_tombstone_keeps_output_hash_authority(tmp_path):
    worker, job = _run_succeeded(tmp_path, idempotency="retire-output-hashes")
    receipt = json.loads(worker.artifact(job["id"], "receipt").read_text())
    worker.acknowledge(job["id"])

    worker.retire(job["id"])

    status = service(tmp_path).status(job["id"])
    assert status["final_sha256"] == receipt["final_sha256"]
    assert status["qa_frame_sha256"] == receipt["qa_frame_sha256"]
    verified = worker._verify_output(worker._row(job["id"]))
    assert verified["final_sha256"] == receipt["final_sha256"]
    assert verified["qa_frame_sha256"] == receipt["qa_frame_sha256"]


def test_retired_output_hash_authority_refuses_duplicate_output(tmp_path):
    def fixed_output(_source, output, request, *, clock_ms):
        _write_fake_render(output, request, clock_ms=clock_ms, final=b"same final output")

    worker = service(tmp_path, renderer=fixed_output)
    first = worker.enqueue(submission(), "first-output")
    assert worker.run_one()
    first_hash = json.loads(worker.artifact(first["id"], "receipt").read_text())["final_sha256"]
    worker.acknowledge(first["id"])
    worker.retire(first["id"])

    duplicate = worker.enqueue(submission(slot_id="slot:duplicate-output"), "duplicate-output")
    assert worker.run_one()
    duplicate_status = worker.status(duplicate["id"])
    assert duplicate_status["state"] == "failed"
    assert duplicate_status["error_code"] == "duplicate_output"
    assert worker.status(first["id"])["final_sha256"] == first_hash


def test_retirement_does_not_tombstone_failed_deletion(tmp_path, monkeypatch, caplog):
    worker, job = _run_succeeded(tmp_path, idempotency="failed-retirement")
    worker.acknowledge(job["id"])
    attempt_dir = worker._output(worker._row(job["id"])).parent.parent
    monkeypatch.setattr(jobs.shutil, "rmtree", lambda _path, **_kwargs: None)

    with pytest.raises(jobs.RenderJobError, match="retirement_failed"):
        worker.retire(job["id"])

    assert attempt_dir.exists()
    assert worker.status(job["id"])["retired_at_ms"] is None
    assert "post render retirement deletion failed" in caplog.text


def test_retirement_retries_after_partial_deletion_from_durable_authority(tmp_path, monkeypatch):
    worker, job = _run_succeeded(tmp_path, idempotency="partial-retirement")
    worker.acknowledge(job["id"])
    row = worker._row(job["id"])
    attempt_dir = worker._output(row).parent.parent
    receipt = worker._output(row) / "receipt.json"
    real_rmtree = jobs.shutil.rmtree
    calls = []

    def partial_failure(path, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            receipt.unlink()
            if kwargs.get("ignore_errors"):
                return None
            raise OSError("simulated partial directory removal")
        return real_rmtree(path)

    monkeypatch.setattr(jobs.shutil, "rmtree", partial_failure)
    with pytest.raises(jobs.RenderJobError, match="retirement_failed"):
        worker.retire(job["id"])
    assert attempt_dir.exists()
    assert worker.status(job["id"])["retired_at_ms"] is None

    retired = worker.retire(job["id"])

    assert retired["retired_at_ms"] is not None
    assert not attempt_dir.exists()


def test_gc_never_retires_unacknowledged_media_even_after_aging(tmp_path):
    # _gc retires only acknowledged media. Unacknowledged media leaves only
    # through the separate age-out, and only once R2 confirms it
    # (tests/test_post_render_age_out.py).
    now = [NOW]
    worker = service(tmp_path, clock=lambda: now[0])
    job = worker.enqueue(submission(slot_id="slot:no-ack"), "no-ack-request")
    assert worker.run_one()
    with pytest.raises(jobs.RenderJobError, match="retire_not_ready"):
        worker.retire(job["id"])
    # Age far past the safety window; GC must still leave it downloadable.
    now[0] += jobs._retire_after_ms() + 1
    worker._gc()
    assert worker.status(job["id"])["retired_at_ms"] is None
    assert worker.artifact(job["id"], "final").exists()


def test_gc_retires_only_aged_acknowledged_jobs(tmp_path):
    now = [NOW]
    worker = service(tmp_path, clock=lambda: now[0])
    aged = worker.enqueue(submission(slot_id="slot:aged"), "aged-ack")
    fresh = worker.enqueue(submission(slot_id="slot:fresh"), "fresh-ack")
    assert worker.run_one()
    assert worker.run_one()
    worker.acknowledge(aged["id"])
    now[0] += jobs._retire_after_ms() + 1
    worker.acknowledge(fresh["id"])

    worker._gc()

    assert worker.status(aged["id"])["retired_at_ms"] is not None
    assert worker.status(fresh["id"])["retired_at_ms"] is None
    assert worker.artifact(fresh["id"], "final").exists()
    with pytest.raises(jobs.RenderJobError, match="artifact_not_ready"):
        worker.artifact(aged["id"], "final")


def test_gc_bounds_terminal_failed_attempt_media(tmp_path):
    now = [NOW]

    def failed_after_output(source, output, request, **kwargs):
        fake_render(source, output, request, **kwargs)
        raise ValueError("verification failed after output")

    worker = service(tmp_path, renderer=failed_after_output, clock=lambda: now[0])
    job = worker.enqueue(submission(slot_id="slot:failed-media"), "failed-media")
    assert worker.run_one()
    row = worker._row(job["id"])
    attempt_dir = worker._output(row).parent
    assert row["state"] == "failed" and attempt_dir.exists()

    now[0] += 366 * 24 * 60 * 60 * 1000
    worker._gc()

    assert not attempt_dir.exists()
    replay = worker.enqueue(submission(slot_id="slot:failed-media"), "failed-media")
    assert replay["id"] == job["id"]
    assert replay["state"] == "failed"


def test_gc_prunes_only_non_authoritative_sqlite_history(tmp_path, monkeypatch):
    now = [NOW]

    def failed_after_output(source, output, request, **kwargs):
        fake_render(source, output, request, **kwargs)
        raise ValueError("verification failed after output")

    worker = service(tmp_path, renderer=failed_after_output, clock=lambda: now[0])
    checkpoints = []
    monkeypatch.setattr(worker, "_checkpoint_wal", lambda: checkpoints.append(True), raising=False)
    job = worker.enqueue(submission(slot_id="slot:history-retention"), "history-retention")
    assert worker.run_one()
    with worker._db() as db:
        db.execute(
            "INSERT INTO provenance_updates(job_id,old_submission_json,new_request_hash,updated_at_ms) "
            "VALUES(?,?,?,?)",
            (job["id"], "{}", "old-request-hash", NOW),
        )

    now[0] += 366 * 24 * 60 * 60 * 1000
    worker._gc()

    with worker._db() as db:
        assert db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM provenance_updates").fetchone()[0] == 0
        authority = db.execute(
            "SELECT request_hash,submission_json FROM jobs WHERE id=?", (job["id"],)
        ).fetchone()
        idempotency = db.execute(
            "SELECT request_hash FROM idempotency WHERE key='history-retention'"
        ).fetchone()
    assert authority["request_hash"] == idempotency["request_hash"]
    assert jobs.RenderJobSubmission.model_validate_json(authority["submission_json"])
    assert checkpoints == [True]


def test_volume_watermark_defers_new_renders(monkeypatch, tmp_path):
    worker, job = _run_succeeded(tmp_path)
    monkeypatch.setattr(worker, "_free_bytes", lambda: 1)
    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_MIN_FREE_BYTES", "10")
    queued = worker.enqueue(submission(slot_id="slot:deferred"), "deferred-render")
    worker.run_one()  # watermark blocks the claim
    assert worker.status(queued["id"])["state"] == "queued"


def test_watermark_reserves_derived_peak_for_all_workers(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_MIN_FREE_BYTES", "10")
    worker = service(tmp_path)
    queued = worker.enqueue(submission(slot_id="slot:peak-reserve"), "peak-reserve")
    expected_peak = (
        2 * jobs.MAX_SOURCE_BYTES
        + jobs.MAX_OVERLAY_BYTES
        + 4 * ((jobs.MAX_OVERLAY_BYTES + 2) // 3)
        + jobs.MAX_RENDER_METADATA_BYTES
        + 2 * (jobs.MAX_FINAL_BYTES + 1)
        + 2 * (jobs.MAX_QA_BYTES + 1)
        + jobs.MAX_RENDER_METADATA_BYTES
    )
    assert jobs.PEAK_RENDER_WORKSPACE_BYTES == expected_peak
    required = 10 + expected_peak * worker.worker_count
    monkeypatch.setattr(worker, "_free_bytes", lambda: required - 1)

    assert worker.run_one() is False
    assert worker.status(queued["id"])["state"] == "queued"
    assert "post_render_workspace_capacity_insufficient" in caplog.text


def test_disk_usage_failure_defers_post_render_claim(monkeypatch, tmp_path, caplog):
    worker = service(tmp_path)
    queued = worker.enqueue(submission(slot_id="slot:disk-unknown"), "disk-unknown")

    def unavailable(_path):
        raise OSError("disk usage unavailable")

    monkeypatch.setattr(jobs.shutil, "disk_usage", unavailable)

    assert worker.run_one() is False
    assert worker.status(queued["id"])["state"] == "queued"
    assert "post_render_free_space_unavailable" in caplog.text


def test_worker_startup_failure_latches_reason_and_fails_readiness(tmp_path, monkeypatch):
    import app as app_module

    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_ROOT", str(tmp_path / "render"))
    monkeypatch.setattr(routes, "_startup_failure", None, raising=False)
    monkeypatch.setattr(routes, "_started_service", None, raising=False)
    monkeypatch.setattr(app_module, "_APP_API_KEY", None)

    def boom():
        raise OSError("sqlite unwritable")

    monkeypatch.setattr(routes, "service", boom)
    with TestClient(app_module.app) as client:
        response = client.get("/api/ready")
    assert response.status_code == 503
    assert response.json()["post_render"]["state"] == "startup_failed"
    assert "sqlite unwritable" in response.json()["post_render"]["reason"]


def test_readiness_healthy_when_workers_start(tmp_path, monkeypatch):
    import app as app_module

    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_ROOT", str(tmp_path / "render"))
    monkeypatch.setattr(routes, "_service", None)
    monkeypatch.setattr(routes, "_startup_failure", None, raising=False)
    monkeypatch.setattr(routes, "_started_service", None, raising=False)
    monkeypatch.setattr(app_module, "_APP_API_KEY", None)
    with TestClient(app_module.app) as client:
        response = client.get("/api/ready")
    assert response.status_code == 200
    assert response.json()["post_render"]["state"] == "healthy"
    assert response.json()["post_render"]["workers"] >= 1


def test_readiness_disabled_when_lane_unconfigured(monkeypatch):
    import app as app_module

    monkeypatch.delenv("CONTENT_LAB_POST_RENDER_ROOT", raising=False)
    monkeypatch.setattr(routes, "_startup_failure", None, raising=False)
    monkeypatch.setattr(routes, "_started_service", None, raising=False)
    monkeypatch.setattr(app_module, "_APP_API_KEY", None)
    with TestClient(app_module.app) as client:
        response = client.get("/api/ready")
    assert response.status_code == 200
    assert response.json()["post_render"]["state"] == "disabled"


def test_ready_endpoint_503_when_worker_lane_fails_during_lifespan(tmp_path, monkeypatch):
    import app as app_module

    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_ROOT", str(tmp_path / "render"))
    monkeypatch.setattr(routes, "_service", None)
    monkeypatch.setattr(routes, "_startup_failure", None, raising=False)
    monkeypatch.setattr(routes, "_started_service", None, raising=False)
    monkeypatch.setattr(app_module, "_APP_API_KEY", None)

    def boom():
        raise OSError("sqlite unwritable")

    monkeypatch.setattr(routes, "service", boom)
    with TestClient(app_module.app) as client:
        assert client.get("/api/health").status_code == 200
        response = client.get("/api/ready")
        assert response.status_code == 503
        assert response.json()["post_render"]["state"] == "startup_failed"


def test_dead_worker_thread_fails_readiness_with_reason_and_health_is_unchanged(
    tmp_path, monkeypatch,
):
    import app as app_module

    class DiedAfterStart:
        worker_count = 1

        def __init__(self):
            self.thread = None

        def start(self):
            self.thread = threading.Thread(target=lambda: None)
            self.thread.start()
            self.thread.join()

        def stop(self):
            pass

        def workers_alive(self):
            return int(self.thread is not None and self.thread.is_alive())

        def queue_age_ms(self):
            return 123

    dead = DiedAfterStart()
    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_ROOT", str(tmp_path / "render"))
    monkeypatch.setattr(routes, "_startup_failure", None, raising=False)
    monkeypatch.setattr(routes, "_started_service", None, raising=False)
    monkeypatch.setattr(routes, "service", lambda: dead)
    monkeypatch.setattr(app_module, "_APP_API_KEY", None)

    with TestClient(app_module.app) as client:
        health = client.get("/api/health")
        ready = client.get("/api/ready")

    assert health.status_code == 200
    assert "post_render" not in health.json()
    assert ready.status_code == 503
    assert ready.json()["post_render"] == {
        "state": "workers_died",
        "reason": "no_post_render_workers_alive",
        "workers": 0,
        "worker_count": 1,
        "queue_age_ms": 123,
    }


def test_ready_queue_age_query_runs_off_event_loop(monkeypatch, tmp_path):
    import app as app_module

    calls = {}

    class LiveService:
        worker_count = 1

        def start(self):
            pass

        def stop(self):
            pass

        def workers_alive(self):
            calls["readiness_thread"] = threading.get_ident()
            return 1

        def queue_age_ms(self):
            calls["query_thread"] = threading.get_ident()
            return 0

    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_ROOT", str(tmp_path / "render"))
    monkeypatch.setattr(routes, "_startup_failure", None, raising=False)
    monkeypatch.setattr(routes, "_started_service", None, raising=False)
    monkeypatch.setattr(routes, "service", lambda: LiveService())
    monkeypatch.setattr(app_module, "_APP_API_KEY", None)

    with TestClient(app_module.app) as client:
        response = client.get("/api/ready")

    assert response.status_code == 200
    assert calls["query_thread"] != calls["readiness_thread"]


def test_ready_queue_age_query_timeout_fails_closed(monkeypatch, tmp_path):
    import app as app_module

    release = threading.Event()

    class BlockedQueueService:
        worker_count = 1

        def start(self):
            pass

        def stop(self):
            release.set()

        def workers_alive(self):
            return 1

        def queue_age_ms(self):
            assert release.wait(1)
            return 0

    monkeypatch.setenv("CONTENT_LAB_POST_RENDER_ROOT", str(tmp_path / "render"))
    monkeypatch.setattr(routes, "_startup_failure", None, raising=False)
    monkeypatch.setattr(routes, "_started_service", None, raising=False)
    monkeypatch.setattr(routes, "service", lambda: BlockedQueueService())
    monkeypatch.setattr(routes, "_READINESS_QUEUE_TIMEOUT_SECONDS", 0.01, raising=False)
    monkeypatch.setattr(app_module, "_APP_API_KEY", None)

    with TestClient(app_module.app) as client:
        timer = threading.Timer(0.2, release.set)
        timer.start()
        try:
            response = client.get("/api/ready")
        finally:
            release.set()
            timer.cancel()

    assert response.status_code == 503
    assert response.json()["post_render"]["state"] == "queue_check_failed"
    assert response.json()["post_render"]["reason"] == "queue_age_timeout"


def test_ready_requires_api_key_while_health_remains_exempt(monkeypatch):
    import app as app_module

    monkeypatch.delenv("CONTENT_LAB_POST_RENDER_ROOT", raising=False)
    monkeypatch.setattr(app_module, "_APP_API_KEY", "readiness-secret")
    with TestClient(app_module.app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/ready").status_code == 401
        authenticated = client.get(
            "/api/ready",
            headers={"X-API-Key": "readiness-secret"},
        )
    assert authenticated.status_code == 200
    assert authenticated.json()["post_render"]["state"] == "disabled"


def test_page_frame_is_bound_by_the_slot_and_request_hash_but_needs_no_new_source(tmp_path):
    jobs_service = service(tmp_path)
    plain, framed = submission(), submission(frame="16:9")
    assert json.loads(framed.slot_payload_json)["render_treatment"]["frame"] == "16:9"
    assert framed.request.source_visual_treatment_sha256 == plain.request.source_visual_treatment_sha256
    status = jobs_service.enqueue(framed, "framed-slot-key")
    assert status["state"] == "queued"
    # Same slot with a different frame is a different immutable request.
    with pytest.raises(jobs.RenderJobError) as error:
        jobs_service.enqueue(plain, "framed-slot-key")
    assert error.value.code == "idempotency_conflict"
    # The slot payload must carry the same frame the render request carries.
    slot = json.loads(plain.slot_payload_json)
    raw = json.dumps(slot, separators=(",", ":"))
    mismatched = PostRenderRequest.model_validate({**framed.request.model_dump(by_alias=True),
                                                   "slot_payload_sha256": sha256(raw.encode())})
    with pytest.raises(ValidationError, match="slot treatment does not match"):
        jobs.RenderJobSubmission.model_validate({"schema": jobs.JOB_SCHEMA, "request": mismatched,
            "slot_payload_json": raw, "source_provenance": framed.source_provenance.model_dump(by_alias=True)})


def test_frame_fit_is_bound_by_the_slot_and_request_hash_but_needs_no_new_source(tmp_path):
    jobs_service = service(tmp_path)
    fill, fit = submission(frame="16:9", frame_fit="fill"), submission(frame="16:9", frame_fit="fit")
    assert json.loads(fit.slot_payload_json)["render_treatment"]["frameFit"] == "fit"
    assert fit.request.source_visual_treatment_sha256 == fill.request.source_visual_treatment_sha256
    assert jobs_service.enqueue(fit, "fit-slot-key")["state"] == "queued"
    # Same slot with a different fit is a different immutable request.
    with pytest.raises(jobs.RenderJobError) as error:
        jobs_service.enqueue(fill, "fit-slot-key")
    assert error.value.code == "idempotency_conflict"


def fake_dual_render(source, output, request, *, clock_ms):
    _write_fake_render(output, request, clock_ms=clock_ms, final=b"clean")
    _write_fake_render(output / "burned", request, clock_ms=clock_ms, final=b"burned")
    burned = json.loads((output / "burned/receipt.json").read_text())
    receipt = json.loads((output / "receipt.json").read_text())
    receipt["caption_delivery"] = "in_app"
    receipt["burned_fallback"] = {key: burned[key] for key in (
        "final_sha256", "final_byte_length", "final_object_key", "qa_frame_sha256")}
    receipt["burned_fallback"]["final_object_key"] = f"posting/dual-final/{burned['final_sha256']}.mp4"
    (output / "receipt.json").write_text(json.dumps(receipt))
    decode = json.loads((output / "burned/decode.json").read_text())
    decode["final_probe"].update(width=1080, height=1920, video_codec="h264", pixel_format="yuv420p")
    (output / "burned/decode.json").write_text(json.dumps(decode))


def test_in_app_requires_both_assets_and_rechecks_fallback_bytes(tmp_path):
    instance = service(tmp_path, renderer=fake_dual_render)
    queued = instance.enqueue(submission(caption_delivery="in_app"), "dual-render")
    instance.run_one()
    status = instance.status(queued["id"])
    assert status["state"] == "succeeded"
    assert {"burned_final", "burned_qa"} <= status["artifacts"].keys()
    fallback = instance.artifact(queued["id"], "burned_final")
    assert fallback.read_bytes() == b"burned"
    fallback.write_bytes(b"corrupted")
    with pytest.raises(jobs.RenderJobError):
        instance.artifact(queued["id"], "final")


def test_clean_only_in_app_fixture_does_not_succeed(tmp_path):
    instance = service(tmp_path)
    queued = instance.enqueue(submission(caption_delivery="in_app"), "missing-dual")
    instance.run_one()
    assert instance.status(queued["id"])["state"] != "succeeded"


def test_dual_render_syncs_burned_media_and_directory(tmp_path, monkeypatch):
    import os
    synced = set()
    original = jobs.os.fsync
    def fsync(fd):
        synced.add(os.fstat(fd).st_ino)
        original(fd)
    monkeypatch.setattr(jobs.os, "fsync", fsync)
    instance = service(tmp_path, renderer=fake_dual_render)
    queued = instance.enqueue(submission(caption_delivery="in_app"), "dual-fsync")
    assert instance.run_one()
    assert instance.status(queued["id"])["state"] == "succeeded"
    fallback = instance.artifact(queued["id"], "burned_final")
    assert {fallback.stat().st_ino, fallback.parent.stat().st_ino,
            (fallback.parent / "qa.jpg").stat().st_ino} <= synced


# F-LAB-INAPP-CLEAN-ONLY-1115: the job layer accepts an in-app clean final without a pair ONLY when
# the renderer recorded that the burned fallback was refused for one of the caption-content reasons.
def _fake_clean_only_render(code, *, burned_dir=False, marker_text=None):
    def renderer(source, output, request, *, clock_ms):
        _write_fake_render(output, request, clock_ms=clock_ms, final=b"clean")
        receipt = json.loads((output / "receipt.json").read_text())
        receipt["caption_delivery"] = "in_app"
        (output / "receipt.json").write_text(json.dumps(receipt))
        if burned_dir:
            (output / "burned").mkdir()
        (output / "burned-refused.json").write_text(
            marker_text if marker_text is not None
            else json.dumps({"schema": "post-render.burned-refused.v1", "code": code}))
    return renderer


@pytest.mark.parametrize("code", ["CAPTION_GLYPH_MISSING", "CAPTION_OUT_OF_FRAME", "CAPTION_LOW_CONTRAST", "CAPTION_NO_TEXT"])
def test_in_app_clean_only_with_a_caption_refusal_marker_succeeds(tmp_path, code):
    instance = service(tmp_path, renderer=_fake_clean_only_render(code))
    queued = instance.enqueue(submission(caption_delivery="in_app"), f"clean-only-{code}")
    instance.run_one()
    status = instance.status(queued["id"])
    assert status["state"] == "succeeded", status
    assert set(status["artifacts"]) == {"final", "qa", "receipt"}
    receipt = json.loads(instance.artifact(queued["id"], "receipt").read_bytes())
    assert receipt["caption_delivery"] == "in_app" and "burned_fallback" not in receipt
    assert instance.artifact(queued["id"], "final").read_bytes() == b"clean"


@pytest.mark.parametrize("variant", [
    {"code": "process_timeout"},
    {"code": "CAPTION_NOT_DRAWN"},
    {"code": "CAPTION_GLYPH_MISSING", "burned_dir": True},
    {"code": "CAPTION_GLYPH_MISSING", "marker_text": "{not json"},
    {"code": "CAPTION_GLYPH_MISSING", "marker_text": json.dumps({"schema": "other", "code": "CAPTION_GLYPH_MISSING"})},
    {"code": "CAPTION_GLYPH_MISSING", "marker_text": json.dumps({"schema": "post-render.burned-refused.v1",
                                                                 "code": "CAPTION_GLYPH_MISSING", "extra": 1})},
])
def test_in_app_clean_only_without_a_valid_caption_refusal_marker_does_not_succeed(tmp_path, variant):
    code = variant.pop("code")
    instance = service(tmp_path, renderer=_fake_clean_only_render(code, **variant))
    queued = instance.enqueue(submission(caption_delivery="in_app"), "clean-only-bad")
    instance.run_one()
    assert instance.status(queued["id"])["state"] != "succeeded"


def test_burned_slot_with_a_refusal_marker_is_refused(tmp_path):
    # Codex de051102 (3): a refusal marker only ever belongs to an in-app clean-only output;
    # on a burned slot it is refused, never ignored.
    def renderer(source, output, request, *, clock_ms):
        fake_render(source, output, request, clock_ms=clock_ms)
        (output / "burned-refused.json").write_text(json.dumps(
            {"schema": "post-render.burned-refused.v1", "code": "CAPTION_GLYPH_MISSING"}))
    instance = service(tmp_path, renderer=renderer)
    queued = instance.enqueue(submission(), "burned-with-marker")
    instance.run_one()
    assert instance.status(queued["id"])["state"] != "succeeded"


def test_burned_slot_without_a_marker_is_unchanged(tmp_path):
    instance = service(tmp_path)
    queued = instance.enqueue(submission(), "burned-plain")
    instance.run_one()
    status = instance.status(queued["id"])
    assert status["state"] == "succeeded"
    assert set(status["artifacts"]) == {"final", "qa", "receipt"}


def test_refusal_marker_with_duplicate_keys_is_refused(tmp_path):
    # Codex de051102 (1): json.loads keeps the LAST duplicate, so a hidden first value must not pass.
    dup = '{"schema":"post-render.burned-refused.v1","code":"process_timeout","code":"CAPTION_GLYPH_MISSING"}'
    instance = service(tmp_path, renderer=_fake_clean_only_render("CAPTION_GLYPH_MISSING", marker_text=dup))
    queued = instance.enqueue(submission(caption_delivery="in_app"), "clean-only-dup")
    instance.run_one()
    assert instance.status(queued["id"])["state"] != "succeeded"


@pytest.mark.parametrize("size,ok", [(1023, True), (1024, False)])
def test_refusal_marker_size_boundary_is_under_one_kib(tmp_path, size, ok):
    # Codex de051102 (2): the contract is < 1 KiB: 1023 bytes accepted, 1024 refused.
    body = json.dumps({"schema": "post-render.burned-refused.v1", "code": "CAPTION_GLYPH_MISSING"})
    text = body + " " * (size - len(body))
    assert len(text.encode()) == size
    instance = service(tmp_path, renderer=_fake_clean_only_render("CAPTION_GLYPH_MISSING", marker_text=text))
    queued = instance.enqueue(submission(caption_delivery="in_app"), f"clean-only-size-{size}")
    instance.run_one()
    assert (instance.status(queued["id"])["state"] == "succeeded") is ok


@pytest.mark.parametrize("tamper", [
    lambda a: a.update(burned_fallback_refused={"code": "process_timeout"}),
    lambda a: a.update(burned_fallback_refused={"code": "CAPTION_GLYPH_MISSING", "extra": 1}),
    lambda a: a.update(burned_fallback_refused="CAPTION_GLYPH_MISSING"),
    lambda a: a["receipt"].update(burned_fallback={"final_sha256": "0" * 64}),
])
def test_validator_rechecks_the_clean_only_authority_itself(tmp_path, monkeypatch, tamper):
    # Defence in depth: even if the collector were bypassed, the authority validator refuses any
    # clean-only authority that is not exactly {code in the four caption-content refusals}.
    original = jobs.PostRenderJobs._validate_output_authority
    def tampered(self, row, authority):
        if isinstance(authority, dict) and "burned_fallback_refused" in authority and row["state"] != "succeeded":
            authority = json.loads(json.dumps(authority))
            tamper(authority)
        return original(self, row, authority)
    monkeypatch.setattr(jobs.PostRenderJobs, "_validate_output_authority", tampered)
    instance = service(tmp_path, renderer=_fake_clean_only_render("CAPTION_GLYPH_MISSING"))
    queued = instance.enqueue(submission(caption_delivery="in_app"), "clean-only-tampered")
    instance.run_one()
    assert instance.status(queued["id"])["state"] != "succeeded"


def test_job_parked_before_its_page_was_listed_is_readmitted_and_renders(tmp_path, monkeypatch):
    """Miles 11-27 -> 12-03: adding a page to the list (or the Worker starting to
    attest) must also free the jobs that were parked BEFORE it, not only new keys.
    enqueue() returns the stored row for a repeated key, so the runner re-decides
    parked provenance-missing jobs under the pool authority as it is now."""
    page_id = "acct:never-listed-pool-page"
    assert not is_pool_supplied(page_id)
    rendered = []
    def renderer(source, output, request, **kwargs):
        rendered.append((request.page_id, kwargs.get("allow_pool_supplied_without_provenance")))
        fake_render(source, output, request, **kwargs)
    worker = service(tmp_path, renderer=renderer,
                     fetcher=lambda _request, path: path.write_bytes(b"vault-pool-finished-clip"))
    parked = worker.enqueue(
        vault_pool_submission(page_id=page_id, account="pool.account", slot_id="slot:parked-before-listing"),
        "parked-before-listing-0001")
    assert (parked["state"], parked["error_code"]) == ("regeneration_needed", "source_treatment_provenance_missing")
    # Still unlisted: a sweep changes nothing and the runner has nothing to do.
    assert worker.readmit_pool_jobs() == 0
    assert not worker.run_one()
    assert worker.status(parked["id"])["state"] == "regeneration_needed"
    # The page is listed now (the same change #533 made for Miles).
    monkeypatch.setattr(jobs, "is_pool_supplied", lambda candidate: candidate == page_id)
    assert worker.run_one()
    assert worker.status(parked["id"])["state"] == "succeeded"
    assert rendered == [(page_id, True)]
    # A repeat sweep is idempotent and a job owned by a source repair is left alone.
    assert worker.readmit_pool_jobs() == 0
    other = worker.enqueue(
        vault_pool_submission(page_id="page-a", account="pool.account", slot_id="slot:owned-by-source-repair"),
        "owned-by-source-repair-0001")
    assert other["state"] == "regeneration_needed"
    with worker._db() as db:
        db.execute("UPDATE jobs SET output_authority_json=? WHERE id=?",
                   (json.dumps({"schema": slot_source.COMMAND_SCHEMA, "command": "regenerate"}), other["id"]))
    # A parked job whose planned posting time has passed is left parked too: its
    # slot was re-planned and nobody would collect the render.
    passed = worker.enqueue(
        vault_pool_submission(page_id="acct:chemically-lit2", account="pool.account", slot_id="slot:already-passed"),
        "already-passed-0001")
    assert passed["state"] == "regeneration_needed"
    with worker._db() as db:
        db.execute("UPDATE jobs SET planned_at_ms=? WHERE id=?", (NOW - 1, passed["id"]))
    monkeypatch.setattr(jobs, "is_pool_supplied", lambda candidate: True)
    assert worker.readmit_pool_jobs() == 0
    assert worker.status(other["id"])["state"] == "regeneration_needed"
    assert worker.status(passed["id"])["state"] == "regeneration_needed"
    # The same job with its posting time still ahead is readmitted on the next tick.
    with worker._db() as db:
        db.execute("UPDATE jobs SET planned_at_ms=? WHERE id=?", (NOW + 1, passed["id"]))
    assert worker.readmit_pool_jobs() == 1
    assert worker.status(passed["id"])["state"] == "queued"
