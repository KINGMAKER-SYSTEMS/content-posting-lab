"""Control Plane artifact delivery and visual-admission routes."""

from __future__ import annotations

import logging
import math
import os
import re
import secrets as _secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import FileResponse

from project_manager import PROJECTS_DIR
from routers.control_plane_recipes import load_registered_recipe, require_control_plane_bearer
from services.control_plane_generation import CROP_MODE_CLIPS, typed_recipe_spec
from services.control_plane_image_video import image_video_source_for_wire
from services.control_plane_inventory import TRUCK_CROP_COUNT, TRUCK_RECIPE_ID
from services.control_plane_job_media import _source_artifact_origin, advertise_origin
from services.control_plane_job_store import (
    _get_job_or_404,
    _get_job_snapshot_or_404,
    _jobs_path,
    _load_jobs,
    _save_jobs,
    PAGE_ID_RE,
    RESPONSE_SCHEMA,
)
from services.generation_recovery import store_lock as lock_for
from services.source_treatment import source_treatment_receipt


router = APIRouter()


log = logging.getLogger("control_plane")


def _artifact_source_for_wire(source: Any) -> Any:
    """Serialize a stored artifact source for the Worker's artifacts read.

    The recipe/origin legs are written into the stored manifest at render
    time. A job rendered while CONTENT_LAB_ADVERTISE_ORIGIN was on keeps them
    after the flag is turned off, and a Worker without those keys in its exact
    allow-list refuses the whole response (CONTENT_LAB_SCHEMA_MISMATCH), so
    the job is polled until its deadline and never delivers (11-23 04:44Z).
    With the flag off, serve only the base keys; the stored job is unchanged.
    """
    wire = image_video_source_for_wire(source)
    if advertise_origin() or not isinstance(wire, dict):
        return wire
    master = wire.get("master")
    has_origin = isinstance(master, dict) and "origin" in master
    if "recipe" not in wire and not has_origin:
        return wire
    wire = dict(wire)
    wire.pop("recipe", None)
    if has_origin:
        wire["master"] = {key: value for key, value in master.items() if key != "origin"}
    return wire


def _artifact_source_treatment(job: dict[str, Any], clip: dict[str, Any]) -> dict[str, Any] | None:
    """Return producer evidence, including for completed jobs written before it was serialized.

    The legacy recovery is deliberately narrow: the persisted clip must carry
    the exact applied speed and crop, and the exact registered publication must
    still resolve to the recipe hash bound into the job. This re-exposes facts
    already persisted by the executor; it never fills treatment from a caller.
    """
    stored = clip.get("sourceTreatment")
    if isinstance(stored, dict):
        return stored
    if (
        job.get("status") != "completed"
        or job.get("sourceKind") not in {"generated", "dossier_source_dna", "syzygy_slideshow"}
        or "clipSpeed" not in clip
        or "clipCrop" not in clip
    ):
        return None
    publication = load_registered_recipe(
        job.get("recipePublicationPageId") or job["pageId"],
        job["recipeId"], job["engine"], job["recipeVersion"],
    )
    recipe_spec = typed_recipe_spec(publication) if publication else None
    if (
        recipe_spec is None
        or publication.get("recipeSpecHash") != job.get("recipeSpecHash")
    ):
        return None
    try:
        return source_treatment_receipt(
            job,
            recipe_spec["renderTreatment"],
            clip["sha256"],
            clip_speed=clip["clipSpeed"],
            clip_crop=clip["clipCrop"],
        )
    except (KeyError, TypeError, ValueError):
        return None


def _artifact_lyric_timing(job: dict[str, Any], clip: dict[str, Any]) -> dict[str, Any] | None:
    if job.get("recipeId") != "lyric-video:master":
        return None
    from services.control_plane_lyric_video import managed_lyric_binding
    publication = load_registered_recipe(job.get("recipePublicationPageId") or job["pageId"],
                                        job["recipeId"], job["engine"], job["recipeVersion"])
    recipe_spec = typed_recipe_spec(publication) if isinstance(publication, dict) else None
    try:
        if job.get("status") != "completed" or recipe_spec is None:
            raise ValueError("lyric managed artifact is not complete")
        expected = managed_lyric_binding(job, publication, recipe_spec, clip["sha256"])
        if clip.get("lyricTiming") != expected:
            raise ValueError("lyric timing producer evidence is missing or changed")
        return expected
    except (KeyError, TypeError, ValueError) as error:
        raise HTTPException(409, "lyric_timing_binding_invalid") from error


def _source_byte_facts_for_artifacts(job_id: str, job: dict[str, Any], limit: int) -> dict[int, dict]:
    # Keep legacy/default-OFF artifacts byte-for-byte unchanged and do not import
    # a detector or touch the job store unless a server-owned exact cohort opts in.
    if os.environ.get("CONTENT_LAB_SOURCE_BYTE_FACTS") != "on":
        return {}
    from copy import deepcopy
    from services import source_byte_facts as facts
    if not facts.enabled_for(job):
        return {}
    snapshot = deepcopy(job)
    clips = snapshot.get("clips")
    if not isinstance(clips, list):
        return {}
    count = min(100, max(0, limit), len(clips))
    if count == 0:
        return {}
    producer = facts.producer_identity()
    old = snapshot.get("sourceByteFacts")
    old = old if isinstance(old, dict) else {}
    old_evidence = snapshot.get("sourceByteFactsEvidence")
    old_evidence = old_evidence if isinstance(old_evidence, dict) else {}
    cursor = snapshot.get("sourceByteFactsCursor", 0)
    cursor = cursor % count if type(cursor) is int and cursor >= 0 else 0
    selected = next((i for i in [(cursor + n) % count for n in range(count)]
                     if isinstance(clips[i], dict) and not facts.reusable_audio(
                         old.get(str(i)), facts.binding(snapshot, job_id, i, clips[i]), producer, old_evidence.get(str(i)))), None)
    artifact_root = snapshot.get("artifactRoot")
    if not isinstance(artifact_root, str) or not artifact_root.strip():
        return {}
    root = Path(artifact_root).resolve()
    results, private = {}, {}
    for index, clip in enumerate(clips[:count]):
        if not isinstance(clip, dict):
            continue
        path = (root / str(clip.get("path") or "")).resolve()
        value, evidence = facts.build(snapshot, job_id, index, clip, path,
                                      allow_probe=(index == selected and root in path.parents), _producer=producer)
        results[index] = value
        if evidence is not None:
            private[index] = evidence
    if any(value.get("reason") == "audio_probe_busy" for value in results.values()):
        return results  # An active owned probe must not be overwritten by a busy observer.
    # Never hold the global writer lock across a child process or a byte read.
    # Commit only if the exact job/clip context used above is still current.
    with lock_for(_jobs_path()):
        store = _load_jobs()
        current = store.get("jobs", {}).get(job_id)
        if not isinstance(current, dict) or not facts.enabled_for(current):
            return {}
        if any(current.get(k) != snapshot.get(k) for k in
               ("pageId", "jobId", "recipeSpecHash", "policyHash", "artifactRoot", "sourceKind", "recipeId",
                "sourceByteFacts", "sourceByteFactsEvidence", "sourceByteFactsCursor")):
            return {}
        current_clips = current.get("clips")
        if not isinstance(current_clips, list) or len(current_clips) < count:
            return {}
        for index in results:
            if (not isinstance(current_clips[index], dict)
                    or any(current_clips[index].get(k) != clips[index].get(k)
                           for k in ("path", "sha256", "bytes", "sourceTreatment", "lyricTiming"))):
                return {}
        current_visual = current.get("visualAdmission")
        current_visual = current_visual if isinstance(current_visual, dict) else {}
        snapshot_visual = snapshot.get("visualAdmission")
        snapshot_visual = snapshot_visual if isinstance(snapshot_visual, dict) else {}
        if any(current_visual.get(str(i)) != snapshot_visual.get(str(i)) for i in results):
            return {}
        records = current.get("sourceByteFacts")
        records = dict(records) if isinstance(records, dict) else {}
        evidence_records = current.get("sourceByteFactsEvidence")
        evidence_records = dict(evidence_records) if isinstance(evidence_records, dict) else {}
        for index, value in results.items():
            records[str(index)] = deepcopy(value)
        for index, evidence in private.items():
            evidence_records[str(index)] = deepcopy(evidence)
        current["sourceByteFacts"] = records
        current["sourceByteFactsEvidence"] = evidence_records
        if selected is not None:
            current["sourceByteFactsCursor"] = (selected + 1) % count
        _save_jobs(store)
    return results


@router.get("/v1/jobs/{job_id}/artifacts")
def job_artifacts(
    job_id: str,
    request: Request,
    x_rt_page_id: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    require_control_plane_bearer(authorization)
    if not x_rt_page_id or not PAGE_ID_RE.match(x_rt_page_id):
        raise HTTPException(status_code=400, detail="X-RT-Page-Id header is required")
    job = _get_job_or_404(job_id)
    if job["pageId"] != x_rt_page_id:
        raise HTTPException(status_code=404, detail="job not found")
    if job.get("sourceKind") == "page_source_import":
        # The URL carries the per-job download credential. Never derive its
        # origin from caller-controlled forwarded headers or from the separate
        # Control Plane origin used to retrieve page-vault source masters.
        base = _source_artifact_origin()
    else:
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        host = request.headers.get("x-forwarded-host", request.url.netloc)
        base = f"{proto}://{host}"
    # Old queued jobs may have persisted a provider-call count from the former
    # keeper-yield planner. Never let that historical over-generation flood a
    # page vault: transport at most the number of complete five-crop groups
    # needed for the requested truck delivery count. Any commissioned crop
    # group crossing the quantity boundary is transported complete.
    requested = int(job.get("quantityRequested") or len(job["clips"]))
    artifact_limit = requested
    if (
        job.get("recipeId") == TRUCK_RECIPE_ID
        and job.get("sourceKind") in {"generated", "truck_master_recovery"}
    ):
        artifact_limit = math.ceil(requested / TRUCK_CROP_COUNT) * TRUCK_CROP_COUNT
    if 0 < artifact_limit < len(job["clips"]):
        boundary = job["clips"][artifact_limit - 1].get("delivery", {}).get("crop", {})
        count = CROP_MODE_CLIPS.get(boundary.get("mode"))
        index = boundary.get("index")
        if count is not None and type(index) is int and 0 <= index < count:
            artifact_limit += count - index - 1
    try:
        source_byte_facts = _source_byte_facts_for_artifacts(job_id, job, artifact_limit)
    except Exception:
        # Inventory is an optional qualification envelope. A missing envelope
        # remains pending at the scoped consumer; never turn an inventory or
        # persistence failure into a delivery failure or a fabricated success.
        log.warning("source_byte_facts_unavailable")
        source_byte_facts = {}
    artifacts = []
    for index, clip in enumerate(job["clips"][:artifact_limit]):
        artifact = {
            "url": f"{base}/api/control-plane/v1/jobs/{job_id}/download/{index}?token={job['token']}",
            "type": "video",
            # These are claims about the exact bytes behind the signed URL.
            # ShipStream re-hashes the download before admission, so a stale
            # or substituted response fails closed instead of becoming D1/R2
            # supply under provenance that no longer matches its bytes.
            "sha256": clip["sha256"],
            "bytes": clip["bytes"],
            "source": _artifact_source_for_wire(clip["source"]),
            "thumbnail": {
                "url": f"{base}/api/control-plane/v1/jobs/{job_id}/thumbnail/{index}?token={job['token']}",
                "type": "image/jpeg",
                "sha256": clip["thumbnail"]["sha256"],
                "bytes": clip["thumbnail"]["bytes"],
            },
        }
        if isinstance(clip.get("delivery"), dict):
            artifact["delivery"] = clip["delivery"]
        source_treatment = _artifact_source_treatment(job, clip)
        if source_treatment is not None:
            artifact["sourceTreatment"] = source_treatment
        lyric_timing = _artifact_lyric_timing(job, clip)
        if lyric_timing is not None:
            artifact["lyricTiming"] = lyric_timing
        if index in source_byte_facts:
            artifact["sourceByteFacts"] = source_byte_facts[index]
        artifacts.append(artifact)
    return {"schema": RESPONSE_SCHEMA, "jobId": job_id, "artifacts": artifacts}


def _signed_artifact_job(job_id: str) -> dict[str, Any]:
    """Read only. A missing job still gets the writer-locked recheck."""
    try:
        return _get_job_snapshot_or_404(job_id)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        return _get_job_or_404(job_id)


@router.get("/v1/jobs/{job_id}/download/{index}")
def job_download(job_id: str, index: int, token: str = "") -> FileResponse:
    job = _signed_artifact_job(job_id)
    # The token is the download credential: unguessable, per-job, and the
    # only thing standing between a clip URL and the open internet.
    if not token or not _secrets.compare_digest(token.encode("utf-8"), job["token"].encode("utf-8")):
        raise HTTPException(status_code=403, detail="invalid download token")
    if index < 0 or index >= len(job["clips"]):
        raise HTTPException(status_code=404, detail="artifact not found")
    rel_path = job["clips"][index]["path"]
    if job.get("artifactRoot"):
        video_root = Path(job["artifactRoot"]).resolve()
        full = (video_root / rel_path).resolve()
    else:
        video_root = (PROJECTS_DIR / job["recipeId"] / "videos").resolve()
        full = (video_root / rel_path).resolve()
    if video_root not in full.parents or not full.is_file():
        raise HTTPException(status_code=404, detail="artifact not found")
    return FileResponse(full, media_type="video/mp4", filename=job["clips"][index]["name"])


@router.get("/v1/jobs/{job_id}/thumbnail/{index}")
def job_thumbnail(job_id: str, index: int, token: str = "") -> FileResponse:
    job = _signed_artifact_job(job_id)
    if not token or not _secrets.compare_digest(token.encode("utf-8"), job["token"].encode("utf-8")):
        raise HTTPException(status_code=403, detail="invalid download token")
    if index < 0 or index >= len(job["clips"]):
        raise HTTPException(status_code=404, detail="thumbnail not found")
    thumbnail = job["clips"][index].get("thumbnail")
    if not isinstance(thumbnail, dict) or not job.get("artifactRoot"):
        raise HTTPException(status_code=404, detail="thumbnail not found")
    root = Path(job["artifactRoot"]).resolve()
    full = (root / str(thumbnail.get("path") or "")).resolve()
    if root not in full.parents or not full.is_file():
        raise HTTPException(status_code=404, detail="thumbnail not found")
    return FileResponse(full, media_type="image/jpeg", filename=thumbnail["name"])


_VISUAL_RUNTIME = _secrets.token_hex(16)
_VISUAL_SWEEP_EXECUTOR = ThreadPoolExecutor(
    max_workers=1,
    thread_name_prefix="content-lab-visual-admission",
)
_VISUAL_SWEEP_BACKOFF_SECONDS = 30.0
_VISUAL_SWEEP_MAX_BACKOFF_SECONDS = 30.0 * 60
# The first failed scan may be followed by this many fresh sweep attempts for
# the same exact output. Only closed, deterministic failures tied to those
# exact bytes consume this terminal budget. Provider and unknown exceptions
# remain retryable because terminalizing paid supply during an outage is worse
# than retaining it behind bounded backoff.
_VISUAL_SWEEP_MAX_RETRIES = 5
_VISUAL_SWEEP_PERSISTENT_ALERT = "visual_admission_persistent_failure"
_VISUAL_OUTPUT_FAILURE_REASONS = frozenset({
    "artifact_identity_mismatch",
    "artifact_schema_invalid",
    "frame_budget_exceeded",
    "frame_count_mismatch",
    "incomplete_decode",
    "incomplete_or_changed_artifact",
    "ocr_response_invalid",
    "vision_input_budget_exceeded",
})


def _visual_sweep_item_key(index: int, clip: dict[str, Any]) -> str:
    return f"{index}:{clip.get('sha256')}:{clip.get('bytes')}"


def _visual_sweep_failure_is_output_specific(error: Exception) -> bool:
    """Return true only for a closed set of deterministic byte-bound faults.

    Provider, transport, timeout, rate-limit, HTTP 5xx and unknown exceptions
    deliberately default to transient. New exception shapes cannot silently
    acquire authority to discard paid output.
    """
    return str(error) in _VISUAL_OUTPUT_FAILURE_REASONS


def _visual_sweep_backoff_seconds(failure_count: int) -> float:
    exponent = min(max(failure_count - 1, 0), 6)
    return min(
        _VISUAL_SWEEP_MAX_BACKOFF_SECONDS,
        _VISUAL_SWEEP_BACKOFF_SECONDS * (2 ** exponent),
    )


def _observe_visual_sweep_failure(completed, job_id: str, sweep_id: str) -> None:
    """Consume a finished sweep's result so no exception sits unobserved."""
    try:
        completed.result()
    except Exception as error:
        log.exception("visual admission sweep failed job=%s sweep=%s", job_id, sweep_id)
        _record_visual_sweep_failure(job_id, sweep_id, error)


def _record_visual_sweep_failure(job_id: str, sweep_id: str, error: Exception) -> None:
    """Durably mark a failed sweep so the next poll backs off instead of
    immediately and silently resubmitting the same failing operation."""
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store["jobs"].get(job_id)
        if job is None or job.get("visualAdmissionSweep", {}).get("id") != sweep_id:
            return
        sweep = dict(job.get("visualAdmissionSweep") or {})
        item_key = sweep.get("itemKey")
        index = sweep.get("outputIndex")
        if not isinstance(item_key, str) or not isinstance(index, int):
            return
        clips = job.get("clips", [])
        if not 0 <= index < min(100, len(clips)):
            return
        clip = clips[index]
        if item_key != _visual_sweep_item_key(index, clip):
            return
        prior_decision = job.get("visualAdmission", {}).get(str(index), {})
        if (
            prior_decision.get("reason") == "scan_failure_retry_exhausted"
            and prior_decision.get("sha256") == clip.get("sha256")
            and prior_decision.get("bytes") == clip.get("bytes")
        ):
            return
        failures = dict(job.get("visualAdmissionFailures") or {})
        previous = failures.get(item_key)
        count = int(previous.get("count") or 0) + 1 if isinstance(previous, dict) else 1
        output_specific = _visual_sweep_failure_is_output_specific(error)
        terminal_count = (
            int(previous.get("terminalFailureCount") or 0)
            if isinstance(previous, dict)
            else 0
        ) + int(output_specific)
        failed_at = datetime.now(timezone.utc).isoformat()
        failures[item_key] = {
            "count": count,
            "terminalFailureCount": terminal_count,
            "failureClass": "output_specific" if output_specific else "transient",
            "firstFailedAt": (
                previous.get("firstFailedAt")
                if isinstance(previous, dict) and previous.get("firstFailedAt")
                else failed_at
            ),
            "lastFailedAt": failed_at,
            "lastError": str(error)[:300],
        }
        job["visualAdmissionFailures"] = failures
        sweep.update({
            "id": sweep_id,
            "runtime": _VISUAL_RUNTIME,
            "running": False,
            "scanFailures": count,
            "terminalScanFailures": terminal_count,
            "scanError": str(error)[:300],
            "scanFailureClass": "output_specific" if output_specific else "transient",
            "scanFailedAt": failed_at,
            "scanBackoffSeconds": _visual_sweep_backoff_seconds(count),
        })
        if count > _VISUAL_SWEEP_MAX_RETRIES:
            log.error(
                "%s job=%s output=%s failures=%s class=%s",
                _VISUAL_SWEEP_PERSISTENT_ALERT,
                job_id,
                index,
                count,
                sweep["scanFailureClass"],
            )
        if terminal_count > _VISUAL_SWEEP_MAX_RETRIES:
            from services.visual_admission import pending_decision

            decision = pending_decision(
                page_id=job["pageId"],
                job_id=job_id,
                index=index,
                sha256=clip["sha256"],
                byte_count=clip["bytes"],
            )
            decision["reason"] = "scan_failure_retry_exhausted"
            decision["model"]["reason"] = "scanner_exception_retry_exhausted"
            job.setdefault("visualAdmission", {})[str(index)] = decision
            sweep["terminalReason"] = "scan_failure_retry_exhausted"
            log.error(
                "visual admission scan terminal job=%s output=%s failures=%s total_failures=%s",
                job_id,
                index,
                terminal_count,
                count,
            )
        job["visualAdmissionSweep"] = sweep
        _save_jobs(store)


def _visual_sweep_backed_off(sweep: dict, now: datetime) -> bool:
    try:
        failed_at = datetime.fromisoformat(sweep["scanFailedAt"])
    except (KeyError, TypeError, ValueError):
        return False
    failure_count = sweep.get("scanFailures")
    backoff = sweep.get("scanBackoffSeconds")
    if not isinstance(backoff, (int, float)) or backoff < 0:
        backoff = _visual_sweep_backoff_seconds(
            failure_count if isinstance(failure_count, int) else 1,
        )
    return (now - failed_at).total_seconds() < backoff


def _submit_visual_sweep(job_id: str, sweep_id: str):
    """Queue sweeps behind the one process-wide scanner instead of racing it.

    The returned Future is observed by a done-callback that consumes its
    result, so a parser/manifest/storage exception can never disappear into an
    unobserved Future and silently resubmit the same failing operation forever.
    """
    future = _VISUAL_SWEEP_EXECUTOR.submit(_finish_visual_sweep, job_id, sweep_id)
    future.add_done_callback(
        lambda completed: _observe_visual_sweep_failure(completed, job_id, sweep_id),
    )
    return future


def _mark_visual_sweep(
    job_id: str,
    sweep_id: str,
    running: bool,
    *,
    item_key: str | None = None,
    output_index: int | None = None,
) -> bool:
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store["jobs"].get(job_id)
        if job is None or job.get("visualAdmissionSweep", {}).get("id") != sweep_id:
            return False
        sweep = dict(job.get("visualAdmissionSweep") or {})
        sweep.update({
            "id": sweep_id,
            "runtime": _VISUAL_RUNTIME,
            "running": running,
            "updatedAt": datetime.now(timezone.utc).isoformat(),
        })
        if item_key is not None:
            sweep["itemKey"] = item_key
        if output_index is not None:
            sweep["outputIndex"] = output_index
        job["visualAdmissionSweep"] = sweep
        _save_jobs(store)
        return True


def _finish_visual_sweep(job_id: str, sweep_id: str) -> None:
    """Scan one paid output, then requeue at the tail for fleet fairness."""
    from services.visual_admission import ALGORITHM, SCHEMA, is_final_decision, pending_decision, scan_artifact
    requeued = False

    def final_for(job, index, clip):
        previous = job.get("visualAdmission", {}).get(str(index), {})
        return (
            previous.get("schema") == SCHEMA
            and all(previous.get(key) == value for key, value in {
                "pageId": job["pageId"], "jobId": job_id,
                "outputIndex": index, "sha256": clip.get("sha256"),
                "bytes": clip.get("bytes"),
            }.items())
            and previous.get("sampling", {}).get("algorithm") == ALGORITHM
            and is_final_decision(previous)
        )

    try:
        job = _get_job_or_404(job_id)
        root = Path(job["artifactRoot"]).resolve()
        selected = None
        for index, clip in enumerate(job.get("clips", [])[:100]):
            if final_for(job, index, clip):
                continue
            selected = (index, clip)
            break
        if selected is None:
            return
        index, clip = selected
        item_key = _visual_sweep_item_key(index, clip)
        path = (root / clip["path"]).resolve()
        if not _mark_visual_sweep(
            job_id,
            sweep_id,
            True,
            item_key=item_key,
            output_index=index,
        ):
            return
        if root not in path.parents or not path.is_file():
            decision = pending_decision(page_id=job["pageId"], job_id=job_id, index=index,
                                        sha256=clip["sha256"], byte_count=clip["bytes"])
            decision["reason"] = "artifact_missing"
        else:
            decision = scan_artifact(path, page_id=job["pageId"], job_id=job_id, index=index,
                                     sha256=clip["sha256"], byte_count=clip["bytes"])
        with lock_for(_jobs_path()):
            store = _load_jobs()
            current = store["jobs"].get(job_id)
            if current is None:
                return
            current.setdefault("visualAdmission", {})[str(index)] = decision
            failures = current.get("visualAdmissionFailures")
            if isinstance(failures, dict) and item_key in failures:
                failures = dict(failures)
                failures.pop(item_key, None)
                if failures:
                    current["visualAdmissionFailures"] = failures
                else:
                    current.pop("visualAdmissionFailures", None)
            _save_jobs(store)
        if decision["reason"] != "scan_pending" and any(
            not final_for(current, candidate_index, candidate)
            for candidate_index, candidate in enumerate(current.get("clips", [])[:100])
        ):
            requeued = True
            try:
                _submit_visual_sweep(job_id, sweep_id)
            except Exception:
                requeued = False
                raise
    finally:
        if not requeued:
            _mark_visual_sweep(job_id, sweep_id, False)


@router.post("/v1/jobs/{job_id}/visual-admission/{index}")
def job_visual_admission(
    job_id: str, index: int, body: dict[str, Any],
    x_rt_page_id: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Enqueue once, then serve only byte-verified server-owned visual decisions."""
    require_control_plane_bearer(authorization)
    if not x_rt_page_id or not PAGE_ID_RE.fullmatch(x_rt_page_id):
        raise HTTPException(status_code=400, detail="X-RT-Page-Id header is required")
    job = _get_job_or_404(job_id)
    if job["pageId"] != x_rt_page_id:
        raise HTTPException(status_code=404, detail="job not found")
    if set(body) != {"sha256", "bytes"} or not isinstance(body.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", body["sha256"]) or type(body.get("bytes")) is not int:
        raise HTTPException(status_code=400, detail="exact artifact SHA and bytes required")
    if index < 0 or index >= min(100, len(job.get("clips", []))) or not job.get("artifactRoot"):
        raise HTTPException(status_code=404, detail="artifact not found")
    clip = job["clips"][index]
    if body["sha256"] != clip.get("sha256") or body["bytes"] != clip.get("bytes"):
        raise HTTPException(status_code=409, detail="artifact identity mismatch")
    root = Path(job["artifactRoot"]).resolve()
    path = (root / clip["path"]).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="artifact not found")
    from services.visual_admission import ALGORITHM, MAX_BYTES, SCHEMA, _hash, is_final_decision, pending_decision
    decision = pending_decision(page_id=x_rt_page_id, job_id=job_id, index=index,
                                sha256=body["sha256"], byte_count=body["bytes"])
    if not 1 <= body["bytes"] <= MAX_BYTES or path.stat().st_size != body["bytes"] or _hash(path) != body["sha256"]:
        decision["reason"] = "artifact_identity_mismatch"
        return decision
    queued_sweep = None
    with lock_for(_jobs_path()):
        store = _load_jobs()
        current = store["jobs"].get(job_id)
        if current is None:
            raise HTTPException(status_code=409, detail="job disappeared during scan")
        prior = current.get("visualAdmission", {}).get(str(index), {})
        same = prior.get("schema") == SCHEMA and all(prior.get(k) == decision[k] for k in ("pageId", "jobId", "outputIndex", "sha256", "bytes")) and prior.get("sampling", {}).get("algorithm") == ALGORITHM
        if same and is_final_decision(prior):
            return prior
        now = datetime.now(timezone.utc)
        if same:
            try:
                if (now - datetime.fromisoformat(prior["scannedAt"])).total_seconds() < 30:
                    return prior
            except (ValueError, KeyError, TypeError):
                pass
        sweep = current.get("visualAdmissionSweep", {})
        active = sweep.get("runtime") == _VISUAL_RUNTIME and sweep.get("running") is True
        if not active:
            if _visual_sweep_backed_off(sweep, now):
                return decision
            sweep_id = _secrets.token_hex(16)
            current["visualAdmissionSweep"] = {"id": sweep_id, "runtime": _VISUAL_RUNTIME, "running": True, "updatedAt": now.isoformat()}
            _save_jobs(store)
            queued_sweep = (job_id, sweep_id)
    if queued_sweep is not None:
        _submit_visual_sweep(*queued_sweep)
    return decision
