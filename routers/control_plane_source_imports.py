"""Control Plane source intake and recording of externally cut windows."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets as _secrets
import shutil
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import anyio
from fastapi import APIRouter, Body, Header, HTTPException

from routers.control_plane_recipes import (
    LANE as CONTROL_PLANE_LANE,
    require_control_plane_bearer,
)
from routers.control_plane_roster import _current_master_pages_intent
from services import (
    job_store_compaction as compaction,
    page_source_library,
    source_import_layout,
)
from services.content_engine_registry import engine_family, load_engine_registry
from services.content_format_contracts import load_format_contracts
from services.control_plane_job_media import (
    _generated_manifest,
    _generation_root,
    _job_matches_current_master_pages,
    _source_artifact_origin,
    _source_provenance,
    _thumbnail_manifest,
)
from services.control_plane_job_store import (
    _exception_failure_reason,
    _GENERATION_RUNTIME_ID,
    _get_job_or_404,
    _get_job_or_404_async,
    _has_source_import_claim,
    _idempotency_job_id,
    _jobs_path,
    _load_jobs,
    _reject_prompt_fields,
    _save_jobs,
    _settle_source_import_update,
    GENERATION_ACTIVE_STATUSES,
    IDEMPOTENCY_KEY_RE,
    JOB_ID_PREFIX,
    JOB_TOKEN_BYTES,
    MAX_JOB_BODY_BYTES,
    PAGE_ID_RE,
    RESPONSE_SCHEMA,
)
from services.control_plane_source_imports import (
    download_source_video,
    MAX_CONCURRENT_SOURCE_IMPORTS,
    SOURCE_IMPORT_SCHEMA,
    source_import_slot,
    SOURCE_PROVENANCE_SCHEMA,
    SourceImportError,
    SourceImportUnavailable,
    validate_source_url,
)
from services.generation_recovery import runner_lock, store_lock as lock_for
from services.master_pages_contract import exact_intent


router = APIRouter()


log = logging.getLogger("control_plane")


SOURCE_URL_RESOLVE_SECONDS = 10


# Long creator masters are deliberately retained for recurring replenishment.
# Their bounded download plus normalization can legitimately outlast the old
# twenty-minute one-clip deadline, so do not recycle a healthy import midway.
SOURCE_IMPORT_ACTIVE_DEADLINE_SECONDS = 6 * 60 * 60


SOURCE_IMPORT_FIELDS = {
    "schema", "pageId", "format", "sourceUrl", "masterPages",
    "masterPagesHash",
}


SOURCE_CUT_RECORDS_SCHEMA = "content-lab.source-cut-records.v1"
SOURCE_CUT_RECORDS_MAX = 50


def _source_cut_records_request(body: Any) -> dict[str, Any]:
    """Validate a source-cut-records body; 400 on anything unexpected."""
    fields = {"schema", "pageId", "sourceLibraryId", "masterSha256", "masterDurationMs", "usedAt", "note",
              "cuts", "apply"}
    if not isinstance(body, dict) or set(body) - fields or body.get("schema") != SOURCE_CUT_RECORDS_SCHEMA:
        raise HTTPException(status_code=400, detail=f"body must be a {SOURCE_CUT_RECORDS_SCHEMA} object")
    for name in ("pageId", "sourceLibraryId", "note"):
        value = body.get(name)
        if not isinstance(value, str) or not 0 < len(value) <= 200:
            raise HTTPException(status_code=400, detail=f"{name} must be a non-empty string")
    master_sha = body.get("masterSha256")
    if not isinstance(master_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", master_sha):
        raise HTTPException(status_code=400, detail="masterSha256 must be 64 lowercase hex characters")
    used_at = body.get("usedAt")
    try:
        parsed = datetime.fromisoformat(used_at.replace("Z", "+00:00")) if isinstance(used_at, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None:
        raise HTTPException(status_code=400, detail="usedAt must be an ISO time with a zone")
    master_ms = body.get("masterDurationMs")
    if type(master_ms) is not int or master_ms <= 0:
        raise HTTPException(status_code=400, detail="masterDurationMs must be a positive integer")
    apply = body.get("apply", False)
    if type(apply) is not bool:
        raise HTTPException(status_code=400, detail="apply must be true or false")
    cuts = body.get("cuts")
    if not isinstance(cuts, list) or not 0 < len(cuts) <= SOURCE_CUT_RECORDS_MAX:
        raise HTTPException(status_code=400, detail=f"cuts must list 1..{SOURCE_CUT_RECORDS_MAX} windows")
    windows: list[tuple[int, int]] = []
    for cut in cuts:
        if (
            not isinstance(cut, dict) or set(cut) != {"startMs", "durationMs"}
            or type(cut["startMs"]) is not int or type(cut["durationMs"]) is not int
            or cut["startMs"] < 0 or not 0 < cut["durationMs"] <= 60_000
        ):
            raise HTTPException(status_code=400, detail="each cut must be {startMs >= 0, durationMs > 0} integers")
        if cut["startMs"] + cut["durationMs"] > master_ms:
            # Past the master's end, every planner would count the whole master as used.
            raise HTTPException(status_code=400, detail="a cut runs past masterDurationMs")
        windows.append((cut["startMs"], cut["durationMs"]))
    if len(set(windows)) != len(windows):
        raise HTTPException(status_code=400, detail="cuts repeat a window")
    return {**body, "apply": apply, "windows": windows}


@router.post("/v1/source-cut-records")
async def record_source_cuts(
    body: Any = Body(default=None),
    x_rt_lane: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Record master windows cut OUTSIDE a Lab job as used, forever.

    Every planner already refuses any cut that overlaps a window in the
    archive index's ``sourceDnaCuts`` (_source_dna_cut_ledger, the freshness
    check, page_source_library.prior_cut_rows). A clip cut by an operator
    tool never became a Lab job, so its window was free to be cut again.
    This route appends one such row per window, in the same shape compaction
    writes, under the jobs lock inside the Lab process. It never removes or
    edits a row. ``apply`` false (the default) is a dry run that writes
    nothing; a repeat call skips windows already recorded for that master,
    so the dry run after a write is the read-back. Rows outside the master's
    length make the planners treat the whole master as used (fail closed).
    Fail closed behind the machine bearer.
    """
    require_control_plane_bearer(authorization)
    if x_rt_lane != CONTROL_PLANE_LANE:
        raise HTTPException(status_code=400, detail="X-RT-Lane must be content-bucket-control-plane")
    request = _source_cut_records_request(body)
    master_sha = request["masterSha256"]

    def run() -> dict[str, Any]:
        with lock_for(_jobs_path()):
            store = _load_jobs()
            try:
                index = compaction.read_archive_index(store)
            except compaction.ArchiveIndexUnreadable as error:
                raise HTTPException(status_code=409, detail=f"archive index unreadable: {error}") from error
            if compaction.ARCHIVE_INDEX_KEY not in store:
                if compaction._archive_files(_jobs_path()):
                    # Same refusal as compaction: lost history is never "nothing used".
                    raise HTTPException(status_code=409, detail="archive index missing while archives exist")
                index = compaction.empty_index()
            elif index.get("version") != compaction.ARCHIVE_INDEX_VERSION or not isinstance(
                index.get("sourceDnaCuts", []), list,
            ):
                raise HTTPException(status_code=409, detail="archive index version or cut list is not readable")
            known_ms = {
                row.get("durationMs")
                for job in store.get("jobs", {}).values() if isinstance(job, dict)
                for row in job.get(page_source_library.JOB_LIBRARY_MASTERS_KEY) or []
                if isinstance(row, dict) and row.get("sha256") == master_sha
            }
            if known_ms and known_ms != {request["masterDurationMs"]}:
                raise HTTPException(status_code=409, detail=f"the Lab records this master as {sorted(map(str, known_ms))} ms")
            recorded = {
                (row.get("startMs"), row.get("durationMs"))
                for row in index.get("sourceDnaCuts", [])
                if isinstance(row, dict) and row.get("masterSha256") == master_sha
            }
            new_rows = [
                {
                    "pageId": request["pageId"],
                    "jobId": f"external:{request['note']}",
                    "sourceLibraryId": request["sourceLibraryId"],
                    "sourceLibraryHash": None,
                    "recipeVersion": None,
                    "slotId": None,
                    "masterSha256": master_sha,
                    "startMs": start_ms,
                    "durationMs": duration_ms,
                    "usedAt": request["usedAt"],
                    "cutIndex": order,
                }
                for order, (start_ms, duration_ms) in enumerate(request["windows"])
                if (start_ms, duration_ms) not in recorded
            ]
            if request["apply"] and new_rows:
                index = json.loads(json.dumps(index))
                index.setdefault("sourceDnaCuts", []).extend(new_rows)
                store[compaction.ARCHIVE_INDEX_KEY] = index
                _save_jobs(store)
            return {
                "schema": SOURCE_CUT_RECORDS_SCHEMA,
                "applied": request["apply"],
                "masterSha256": master_sha,
                "masterKnownToLab": bool(known_ms),
                "alreadyRecorded": sorted(
                    [start_ms, duration_ms] for start_ms, duration_ms in request["windows"]
                    if (start_ms, duration_ms) in recorded
                ),
                "written" if request["apply"] else "wouldWrite": [
                    [row["startMs"], row["durationMs"]] for row in new_rows
                ],
            }

    return await anyio.to_thread.run_sync(run)


async def _validated_source_url(value: Any) -> str:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(validate_source_url, value),
            timeout=SOURCE_URL_RESOLVE_SECONDS,
        )
    except TimeoutError as error:
        raise SourceImportUnavailable("source import host resolution timed out") from error


_IMPORT_ATTEMPT_UNSET = object()


async def _run_page_source_import(job_id: str, expected_attempt: Any = _IMPORT_ATTEMPT_UNSET) -> None:
    job = await _get_job_or_404_async(job_id)
    attempt_id = job.get("sourceImportAttemptId") if expected_attempt is _IMPORT_ATTEMPT_UNSET else expected_attempt
    with runner_lock(_jobs_path(), job_id) as acquired:
        if not acquired:
            return
        job = await _get_job_or_404_async(job_id)
        if (job.get("status") not in GENERATION_ACTIVE_STATUSES
                or job.get("sourceImportAttemptId") != attempt_id
                or job.get("runtimeId") != _GENERATION_RUNTIME_ID):
            return
        await _run_owned_page_source_import(job_id, attempt_id)


async def _run_owned_page_source_import(job_id: str, attempt_id: str | None) -> None:
    job = await _get_job_or_404_async(job_id)
    if not _job_matches_current_master_pages(job):
        await _settle_source_import_update(
            job_id, attempt_id,
            status="failed",
            error="master_pages_strategy_changed",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    job_root = Path(job["artifactRoot"]).resolve()
    source_root = job_root / "source"
    destination = source_root / "source.mp4"
    if await _settle_source_import_update(job_id, attempt_id, status="running", progress=5) is None:
        return
    try:
        async with source_import_slot():
            if not _job_matches_current_master_pages(job):
                raise RuntimeError("master_pages_strategy_changed")
            # Resolve the host again immediately before the network boundary so
            # a queued job cannot rely only on the address observed at admission.
            source_url = await _validated_source_url(job["sourceUrl"])
            imported = await download_source_video(source_url, destination)
            manifest = _generated_manifest(job_root, imported.path)
            if manifest["sha256"] != imported.sha256 or manifest["bytes"] != imported.bytes:
                raise RuntimeError("source_import_artifact_identity_mismatch")
            manifest["source"] = _source_provenance(job, {
                "schema": SOURCE_PROVENANCE_SCHEMA,
                "kind": "page_source_import",
                "format": job["format"],
                "sourceUrl": source_url,
                "sha256": imported.sha256,
                "bytes": imported.bytes,
                "mimeType": "video/mp4",
                "media": imported.media.wire(),
                "original": {
                    "sha256": imported.original_sha256,
                    "bytes": imported.original_bytes,
                    "mimeType": "video/mp4",
                    "media": imported.original_media.wire(),
                },
            })
            manifest["thumbnail"] = await _thumbnail_manifest(
                job_root, imported.path, 0,
            )
            if not _job_matches_current_master_pages(job):
                raise RuntimeError("master_pages_strategy_changed")
    except asyncio.CancelledError as error:
        shutil.rmtree(job_root, ignore_errors=True)
        reason = "source_import_runtime_restarted" if error.args == ("source_import_runtime_restarted",) else "source_import_cancelled"
        await _settle_source_import_update(
            job_id, attempt_id,
            status="failed",
            error=reason,
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        raise
    except Exception as error:
        shutil.rmtree(job_root, ignore_errors=True)
        await _settle_source_import_update(
            job_id, attempt_id,
            status="failed",
            error=_exception_failure_reason(error),
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    if not _job_matches_current_master_pages(job):
        shutil.rmtree(job_root, ignore_errors=True)
        await _settle_source_import_update(
            job_id, attempt_id,
            status="failed",
            error="master_pages_strategy_changed",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    await _settle_source_import_update(
        job_id, attempt_id,
        status="completed",
        progress=100,
        clips=[manifest],
        completedAt=datetime.now(timezone.utc).isoformat(),
    )


_source_import_tasks: dict[str, asyncio.Task] = {}


async def _guarded_page_source_import(job_id: str, attempt_id: str | None) -> None:
    try:
        await _run_page_source_import(job_id, attempt_id)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        log.exception("source import runner failed outside its guarded body")
        with runner_lock(_jobs_path(), job_id) as acquired:
            if acquired:
                await _settle_source_import_update(
                    job_id, attempt_id, status="failed",
                    error=f"source_import_setup_failed:{str(error)[:300]}",
                    completedAt=datetime.now(timezone.utc).isoformat(),
                )


def _start_page_source_import(job_id: str) -> None:
    attempt_id = _get_job_or_404(job_id).get("sourceImportAttemptId")
    task = asyncio.create_task(_guarded_page_source_import(job_id, attempt_id))
    task._source_import_attempt_id = attempt_id
    _source_import_tasks[job_id] = task
    task.add_done_callback(
        lambda completed: (
            _source_import_tasks.pop(job_id, None)
            if _source_import_tasks.get(job_id) is completed
            else None
        ),
    )


async def _cancel_page_source_import(job_id: str, expected_attempt: str | None = None) -> bool:
    """Cancel and join the owned runner before its artifact root can be reused."""
    task = _source_import_tasks.get(job_id)
    if task is None:
        return False
    if ((await _get_job_or_404_async(job_id)).get("sourceImportAttemptId") != expected_attempt
            or getattr(task, "_source_import_attempt_id", expected_attempt) != expected_attempt):
        return False
    cancel_requested = task.cancel("source_import_runtime_restarted") if not task.done() else False
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        if _source_import_tasks.get(job_id) is task:
            _source_import_tasks.pop(job_id, None)
    return cancel_requested


@router.post("/v1/source-imports")
async def create_source_import(
    x_rt_page_id: str | None = Header(default=None),
    x_rt_lane: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    body: dict[str, Any] = Body(default=None),
) -> dict[str, Any]:
    """Import one exact URL as a page-bound source artifact.

    This does not admit bytes to ShipStream or alter a source manifest. It
    produces the same durable job/status/artifact envelope replenishment
    already consumes, leaving the authoritative vault mutation downstream.
    """
    require_control_plane_bearer(authorization)
    if not x_rt_page_id or not PAGE_ID_RE.match(x_rt_page_id):
        raise HTTPException(status_code=400, detail="X-RT-Page-Id header is required")
    if x_rt_lane != CONTROL_PLANE_LANE:
        raise HTTPException(status_code=400, detail="X-RT-Lane must be content-bucket-control-plane")
    if not idempotency_key or not IDEMPOTENCY_KEY_RE.match(idempotency_key):
        raise HTTPException(status_code=400, detail="Idempotency-Key header is required (8-200 token chars)")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="source import body must be a JSON object")
    unknown = sorted(set(body) - SOURCE_IMPORT_FIELDS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown source import fields: {', '.join(unknown)}")
    if set(body) != SOURCE_IMPORT_FIELDS or body.get("schema") != SOURCE_IMPORT_SCHEMA:
        raise HTTPException(status_code=400, detail="source import fields or schema are invalid")
    if len(json.dumps(body, ensure_ascii=False)) > MAX_JOB_BODY_BYTES:
        raise HTTPException(status_code=400, detail="source import body too large")
    _reject_prompt_fields(body)

    page_id = body.get("pageId")
    if page_id != x_rt_page_id:
        raise HTTPException(status_code=400, detail="body pageId must match X-RT-Page-Id")
    format_slug = body.get("format")
    if not isinstance(format_slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,99}", format_slug):
        raise HTTPException(status_code=400, detail="format must be an exact bounded slug")
    try:
        source_url = await _validated_source_url(body.get("sourceUrl"))
    except SourceImportError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except SourceImportUnavailable as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    try:
        _source_artifact_origin()
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error

    master_pages = exact_intent(
        body.get("masterPages"), body.get("masterPagesHash"),
        expected_page_id=page_id,
    )
    # Any engine in the source family (a source_dna_recut executor reading
    # source_library material) takes source links, not only sourced_video.
    if master_pages is None or engine_family(master_pages.get("contentEngine")) != "sourced":
        raise HTTPException(status_code=409, detail="source import Master Pages intent is missing, stale, or not a sourced engine")
    content_engine = master_pages["contentEngine"]
    current_master_pages = _current_master_pages_intent(page_id, master_pages)
    if current_master_pages is None or current_master_pages != (
        master_pages, body["masterPagesHash"],
    ):
        raise HTTPException(status_code=409, detail="source import Master Pages intent does not match the current roster")
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    contract = contracts.get(format_slug)
    profile = profiles.get(format_slug)
    if (
        contract is None
        or contract.definition_status != "complete"
        or contract.content_niche != master_pages.get("contentNiche")
        or contract.content_engine != content_engine
        or contract.material_source != "source_library"
        or contract.asset_type != "video/mp4"
        or profile is None
        or profile.execution_status != "commissioned"
        or profile.content_niche != contract.content_niche
        or profile.content_engine != contract.content_engine
        or profile.material_source != contract.material_source
        or profile.asset_type != contract.asset_type
        or profile.format_contract_version != f"sha256:{contract.contract_hash}"
    ):
        raise HTTPException(status_code=409, detail="source import format is not complete and commissioned for Master Pages")

    canonical_body = {**body, "sourceUrl": source_url}
    fingerprint = "sha256:" + hashlib.sha256(json.dumps(
        canonical_body, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()

    # The locked store transaction (decode, fsync, claim) runs in a worker
    # thread; only the runner launch happens back on the event loop.
    def _create_locked():
        restart_existing = False
        # Hold any acquired import claim through the retry transaction and root
        # replacement. A queued old runner then sees the new attempt after locking.
        with lock_for(_jobs_path()), ExitStack() as claim_stack:
            store = _load_jobs()
            existing_id = _idempotency_job_id(store, idempotency_key)
            if existing_id and existing_id in store["jobs"]:
                existing = store["jobs"][existing_id]
                import_claimed = False
                if (
                    existing.get("sourceKind") != "page_source_import"
                    or existing.get("sourceImportRequestHash") != fingerprint
                ):
                    raise HTTPException(status_code=409, detail="idempotency key belongs to a different request")
                if (
                    existing.get("status") in GENERATION_ACTIVE_STATUSES
                    and existing.get("runtimeId") != _GENERATION_RUNTIME_ID
                ):
                    if not _has_source_import_claim(existing):
                        return {"schema": RESPONSE_SCHEMA, "jobId": existing["jobId"], "status": existing["status"]}, None
                    import_claimed = claim_stack.enter_context(runner_lock(_jobs_path(), existing_id))
                    if not import_claimed:
                        return {"schema": RESPONSE_SCHEMA, "jobId": existing["jobId"], "status": existing["status"]}, None
                    existing.update({
                        "status": "failed",
                        "error": "source_import_runtime_restarted",
                        "completedAt": datetime.now(timezone.utc).isoformat(),
                    })
                if (
                    existing.get("status") == "failed"
                    and existing.get("error") == "source_import_runtime_restarted"
                    and _has_source_import_claim(existing)
                ):
                    if not import_claimed:
                        import_claimed = claim_stack.enter_context(runner_lock(_jobs_path(), existing_id))
                        if not import_claimed:
                            raise HTTPException(status_code=409, detail="source import recovery is still finishing")
                    active_others = [
                        row for row_id, row in store["jobs"].items()
                        if row_id != existing_id
                        and isinstance(row, dict)
                        and row.get("sourceKind") == "page_source_import"
                        and row.get("status") in GENERATION_ACTIVE_STATUSES
                    ]
                    if any(row.get("pageId") == page_id for row in active_others):
                        raise HTTPException(status_code=409, detail="source import is already active for this page")
                    if len(active_others) >= MAX_CONCURRENT_SOURCE_IMPORTS:
                        raise HTTPException(status_code=409, detail="source import capacity is currently full")
                    job_id = existing["jobId"]
                    parent = (_generation_root() / page_id / "source-imports" / job_id).resolve()
                    previous_root = Path(existing.get("artifactRoot", "")).resolve()
                    if previous_root not in (parent, parent / existing["sourceImportAttemptId"]):
                        raise HTTPException(status_code=409, detail="source import artifact root is invalid")
                    attempt_id = _secrets.token_hex(16)
                    job_root = source_import_layout.attempt_root(parent, attempt_id, previous_root=previous_root)
                    # Never clear a parent containing private historical attempts.
                    # Flat phase-A jobs retain their old layout after the old owned
                    # runner has drained; B jobs always retain private isolation.
                    job_root.mkdir(parents=True, exist_ok=(job_root == parent), mode=0o700)
                    existing.update({
                        "status": "queued",
                        "progress": 0,
                        "clips": [],
                        "artifactRoot": str(job_root),
                        "runtimeId": _GENERATION_RUNTIME_ID,
                        "sourceImportClaimVersion": 1,
                        "sourceImportAttemptId": attempt_id,
                        "token": _secrets.token_urlsafe(JOB_TOKEN_BYTES),
                        "restartedAt": datetime.now(timezone.utc).isoformat(),
                    })
                    existing.pop("error", None)
                    existing.pop("completedAt", None)
                    _save_jobs(store)
                    restart_existing = True
                else:
                    return {
                        "schema": RESPONSE_SCHEMA,
                        "jobId": existing["jobId"],
                        "status": existing["status"],
                    }, None

            if not restart_existing:
                active_imports = [
                    row for row in store["jobs"].values()
                    if isinstance(row, dict)
                    and row.get("sourceKind") == "page_source_import"
                    and row.get("status") in GENERATION_ACTIVE_STATUSES
                ]
                if any(row.get("pageId") == page_id for row in active_imports):
                    raise HTTPException(status_code=409, detail="source import is already active for this page")
                if len(active_imports) >= MAX_CONCURRENT_SOURCE_IMPORTS:
                    raise HTTPException(status_code=409, detail="source import capacity is currently full")

                job_id = JOB_ID_PREFIX + _secrets.token_hex(8)
                attempt_id = _secrets.token_hex(16)
                parent = (_generation_root() / page_id / "source-imports" / job_id).resolve()
                job_root = source_import_layout.attempt_root(parent, attempt_id)
                job_root.mkdir(parents=True, exist_ok=False, mode=0o700)
                now = datetime.now(timezone.utc).isoformat()
                job = {
                    "jobId": job_id,
                    "idempotencyKey": idempotency_key,
                    "sourceImportRequestHash": fingerprint,
                    "pageId": page_id,
                    "lane": x_rt_lane,
                    "engine": content_engine,
                    "format": format_slug,
                    "sourceUrl": source_url,
                    "sourceKind": "page_source_import",
                    "sourceImportClaimVersion": 1,
                    "sourceImportAttemptId": attempt_id,
                    "status": "queued",
                    "progress": 0,
                    "clips": [],
                    "artifactRoot": str(job_root),
                    "quantityRequested": 1,
                    "token": _secrets.token_urlsafe(JOB_TOKEN_BYTES),
                    "masterPages": master_pages,
                    "masterPagesHash": body["masterPagesHash"],
                    "runtimeId": _GENERATION_RUNTIME_ID,
                    "createdAt": now,
                }
                job[compaction.INSERT_SEQ_KEY] = compaction.allocate_insert_seq(store)
                store["jobs"][job_id] = job
                store["byIdempotency"][idempotency_key] = job_id
                _save_jobs(store)

        return None, job_id

    def _launch(result):
        replay, created = result
        if replay is not None:
            return
        _start_page_source_import(created)

    # Imported here: routers.control_plane_jobs imports this module.
    from routers.control_plane_jobs import _settle_transaction_then_launch

    replay, job_id = await _settle_transaction_then_launch(_create_locked, _launch)
    if replay is not None:
        return replay
    return {"schema": RESPONSE_SCHEMA, "jobId": job_id, "status": "queued"}


def _source_import_active_deadline_expired(job: dict[str, Any]) -> bool:
    if (
        job.get("sourceKind") != "page_source_import"
        or job.get("status") not in GENERATION_ACTIVE_STATUSES
    ):
        return False
    try:
        active_since = datetime.fromisoformat(
            job.get("restartedAt") or job["createdAt"],
        )
        if active_since.tzinfo is None:
            active_since = active_since.replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError):
        return True
    return (
        datetime.now(timezone.utc) - active_since
    ).total_seconds() >= SOURCE_IMPORT_ACTIVE_DEADLINE_SECONDS
