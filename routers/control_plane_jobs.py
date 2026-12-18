"""Control Plane job submission, reservations, receipts and status."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import hashlib
import json
import logging
import re
import secrets as _secrets
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Body, Header, HTTPException, Request, Response

from providers import PROVIDERS
from routers.control_plane import (
    _admit_paid_generation,
    _plan_dossier_source_job,
    _start_dossier_source,
)
from routers.control_plane_recipes import (
    LANE as CONTROL_PLANE_LANE,
    load_registered_recipe_binding,
    publication_matches_master_pages,
    require_control_plane_bearer,
)
from routers.control_plane_roster import _current_master_pages_intent
from routers.control_plane_source_imports import (
    _cancel_page_source_import,
    _source_import_active_deadline_expired,
)
from services import job_store_compaction as compaction
from services.control_plane_generation import (
    MAX_CAPABILITY_QUANTITY,
    new_generation_options,
    plan_prompt_combinations,
    resolve_generation_recipe,
)
from services.control_plane_image_video import IMAGE_VIDEO_FORMATS
from services.control_plane_inventory import (
    _curated_used_windows,
    _dossier_source_recipe,
    _dossier_source_refusal_reasons,
    _GENERATED_ENGINES,
    _generated_unavailable_prompts,
    _generic_clean_video_reserved_media,
    _photo_jobs_paused,
    _photo_reservation_receipt,
    _PHOTO_RESERVATION_SCHEMA,
    _photo_reservations,
    _PHOTO_RESERVATIONS_KEY,
    _slideshow_unavailable_signatures,
    _SLIDESHOW_ENGINES,
    _SOURCED_ENGINES,
    _truck_master_candidates,
    TRUCK_RECIPE_ID,
)
from services.control_plane_job_media import _generation_root
from services.control_plane_job_runners import (
    _start_dossier_generation,
    _start_syzygy_slideshow,
    _start_truck_master_recovery,
)
from services.control_plane_job_store import (
    _checkpointed_generation,
    _decode_jobs_snapshot,
    _FAILURE_TERMINAL_STATUSES,
    _GENERATION_RUNTIME_ID,
    _get_job_or_404,
    _get_job_snapshot_or_404,
    _has_slideshow_runner_claim,
    _has_source_import_claim,
    _has_source_runner_claim,
    _has_truck_recovery_claim,
    _idempotency_job_id,
    _jobs_path,
    _JobsDecodeFailed,
    _load_jobs,
    _needs_generation_resume,
    _read_jobs_snapshot,
    _reject_prompt_fields,
    _save_jobs,
    _terminal_failure_reason,
    _UNRECORDED_FAILURE_REASON,
    _update_job,
    _update_slideshow_job,
    _update_source_import_attempt,
    _update_source_job,
    _update_truck_recovery_job,
    ASYNC_SOURCE_KINDS,
    GENERATION_ACTIVE_STATUSES,
    IDEMPOTENCY_KEY_RE,
    JOB_ID_PREFIX,
    JOB_TOKEN_BYTES,
    LANE_RE,
    PAGE_ID_RE,
    RESPONSE_SCHEMA,
)
from services.control_plane_plan_reasons import (
    explain_empty_slideshow_plan,
    INSUFFICIENT_INVENTORY,
    PHOTO_JOBS_COOLDOWN,
    PROMPT_INVENTORY_EXHAUSTED,
)
from services.control_plane_slideshows import (
    load_recipe_library,
    plan_slideshows,
    requires_curated_video_plan,
    resolve_slideshow_recipe,
    SyzygyError,
)
from services.control_plane_sources import source_window_exclusions
from services.generation_recovery import runner_lock, store_lock as lock_for
from services.master_pages_contract import exact_intent
from services.scrambler import release_job_reservations, scrambler_gate
from services.scrambler_originality import (
    load_originality_index_cached,
    ScramblerOriginalityUnavailable,
)


router = APIRouter()


log = logging.getLogger("control_plane")


MAX_JOB_QUANTITY = 100


MAX_GENERATION_JOB_BODY_BYTES = 512_000


GENERATION_RECEIPT_STATUSES = GENERATION_ACTIVE_STATUSES | {"completed", "failed"}


JOB_FIELDS = {
    "pageId", "lane", "engine", "lockedRecipeId", "recipeVersion",
    "quantity", "constraints", "sourceIsolation", "policyHash",
    "masterPages", "masterPagesHash",
}


def _replay_existing_job(
    store: dict[str, Any], idempotency_key: str, job_request_hash: str,
    resume_generation: list[str],
) -> dict[str, Any] | None:
    """Replay a validated job while the durable jobs-store lock is held.

    Runs in a worker thread, so it never launches tasks itself: a checkpointed
    generation that needs resuming is appended to ``resume_generation`` for
    the caller to start back on the event loop."""
    existing_id = _idempotency_job_id(store, idempotency_key)
    if not existing_id or existing_id not in store["jobs"]:
        return None
    existing = store["jobs"][existing_id]
    # Legacy rows predate request fingerprints; preserve their replay
    # behavior, but never let a hashed row be reused for new bytes.
    if existing.get("jobRequestHash") not in (None, job_request_hash):
        raise HTTPException(status_code=409, detail="idempotency_key_reused_with_different_request")
    if (_checkpointed_generation(existing)
            and existing.get("status") in GENERATION_ACTIVE_STATUSES):
        if _needs_generation_resume(existing):
            resume_generation.append(existing["jobId"])
        return {"schema": RESPONSE_SCHEMA, "jobId": existing["jobId"], "status": existing["status"]}
    if (
        existing.get("sourceKind") in ASYNC_SOURCE_KINDS
        and existing.get("status") in GENERATION_ACTIVE_STATUSES
        and existing.get("runtimeId") != _GENERATION_RUNTIME_ID
    ):
        if existing.get("sourceKind") == "truck_master_recovery":
            if _has_truck_recovery_claim(existing):
                with runner_lock(_jobs_path(), existing["jobId"]) as acquired:
                    if acquired:
                        existing.update({"status": "failed", "error": "generation_runtime_restarted",
                                         "completedAt": datetime.now(timezone.utc).isoformat()})
                        _save_jobs(store)
            else:
                existing.update({"status": "failed", "error": "generation_runtime_restarted",
                                 "completedAt": datetime.now(timezone.utc).isoformat()})
                _save_jobs(store)
        elif existing.get("sourceKind") == "syzygy_slideshow":
            if _has_slideshow_runner_claim(existing):
                with runner_lock(_jobs_path(), existing["jobId"]) as acquired:
                    if acquired:
                        existing.update({"status": "failed", "error": "generation_runtime_restarted",
                                         "completedAt": datetime.now(timezone.utc).isoformat()})
                        _save_jobs(store)
            else:
                existing.update({"status": "failed", "error": "generation_runtime_restarted",
                                 "completedAt": datetime.now(timezone.utc).isoformat()})
                _save_jobs(store)
        elif existing.get("sourceKind") == "dossier_source_dna" and not _has_source_runner_claim(existing):
            # A legacy runner never took the claim; its liveness is
            # unknown, so its windows must remain reserved.
            pass
        elif existing.get("sourceKind") == "dossier_source_dna":
            # A different runtime may still be cutting these windows.
            # A claim acquired first also fences a queued runner, which
            # rechecks the terminal state after it acquires the claim.
            with runner_lock(_jobs_path(), existing["jobId"]) as acquired:
                if acquired:
                    existing.update({
                        "status": "failed", "error": "generation_runtime_restarted",
                        "completedAt": datetime.now(timezone.utc).isoformat(),
                    })
                    _save_jobs(store)
                    if any(isinstance(cut, dict) and "scrambler" in cut
                           for cut in existing.get("sourceCuts", ())):
                        release_job_reservations(existing["pageId"], existing["jobId"],
                                                 reason="generation_runtime_restarted")
        else:
            existing.update({
                "status": "failed",
                "error": "generation_runtime_restarted",
                "completedAt": datetime.now(timezone.utc).isoformat(),
            })
            _save_jobs(store)
    return {"schema": RESPONSE_SCHEMA, "jobId": existing["jobId"], "status": existing["status"]}


async def _settle_transaction_then_launch(transaction, launch):
    """Run a locked store transaction in a worker thread, then launch.

    A cancelled caller cannot abandon the thread: it may still persist a queued
    job, and that job must get its runner (creation-time execution). So the
    thread is always settled and ``launch`` always runs on its result before
    the cancellation is re-raised. A failed transaction launches nothing.
    """
    context = contextvars.copy_context()
    worker = asyncio.get_running_loop().run_in_executor(
        None, functools.partial(context.run, transaction),
    )
    cancellation: BaseException | None = None
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError as error:
            cancellation = cancellation or error
        except BaseException:
            break  # retrieved below
    try:
        result = worker.result()
    except BaseException:
        if cancellation is not None:
            raise cancellation
        raise
    try:
        launch(result)
    finally:
        if cancellation is not None:
            raise cancellation
    return result


async def _create_job_impl(
    request: Request,
    x_rt_page_id: str | None = Header(default=None),
    x_rt_lane: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    body: dict[str, Any] = Body(default=None),
) -> dict[str, Any]:
    """Execute an exact recipe version under one durable idempotency key.

    Legacy `content_lab` project recipes continue to select approved library
    bytes directly. A page-scoped dossier version uses only an explicitly
    registered generated or version-bound sourced executor.
    """
    require_control_plane_bearer(authorization)
    if not x_rt_page_id or not PAGE_ID_RE.match(x_rt_page_id):
        raise HTTPException(status_code=400, detail="X-RT-Page-Id header is required")
    if not x_rt_lane or not LANE_RE.match(x_rt_lane):
        raise HTTPException(status_code=400, detail="X-RT-Lane header is required")
    if not idempotency_key or not IDEMPOTENCY_KEY_RE.match(idempotency_key):
        raise HTTPException(status_code=400, detail="Idempotency-Key header is required (8-200 token chars)")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="job body must be a JSON object")

    unknown = sorted(set(body.keys()) - JOB_FIELDS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown job fields: {', '.join(unknown)}")
    _reject_prompt_fields(body)

    identity = _normalize_job_identity(body)
    page_id = identity["pageId"]
    if page_id != x_rt_page_id:
        raise HTTPException(status_code=400, detail="body pageId must match X-RT-Page-Id")
    if identity["lane"] != x_rt_lane:
        raise HTTPException(status_code=400, detail="body lane must match X-RT-Lane")
    engine = identity["engine"]
    recipe_id = identity["lockedRecipeId"]
    recipe_version = identity["recipeVersion"]
    policy_hash = identity["policyHash"]
    if not recipe_id or not recipe_version or not policy_hash:
        raise HTTPException(status_code=400, detail="lockedRecipeId, recipeVersion and policyHash are required")
    quantity = body.get("quantity")
    if type(quantity) is not int or quantity <= 0 or quantity > MAX_JOB_QUANTITY:
        raise HTTPException(status_code=400, detail=f"quantity must be an integer 1..{MAX_JOB_QUANTITY}")
    constraints = body.get("constraints")
    if constraints is not None and not isinstance(constraints, dict):
        raise HTTPException(status_code=400, detail="constraints must be an object")
    if len(json.dumps(body)) > MAX_GENERATION_JOB_BODY_BYTES:
        raise HTTPException(status_code=400, detail="job body too large")
    try:
        excluded_windows = source_window_exclusions((constraints or {}).get("sourceWindowExclusions"))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

    master_pages = exact_intent(
        body.get("masterPages"), body.get("masterPagesHash"),
        expected_page_id=page_id,
    )
    if master_pages is None or master_pages["contentEngine"] != engine:
        raise HTTPException(status_code=409, detail="job Master Pages intent is missing, stale, or engine-mismatched")
    current_master_pages = _current_master_pages_intent(page_id, master_pages)
    if current_master_pages is None or current_master_pages != (master_pages, body["masterPagesHash"]):
        raise HTTPException(status_code=409, detail="job Master Pages intent does not match the current roster")

    publication_binding = load_registered_recipe_binding(
        page_id, recipe_id, engine, recipe_version,
        master_pages, body["masterPagesHash"],
    )
    if publication_binding is None:
        raise HTTPException(status_code=409, detail="hash-bound dossier publication is required")
    publication_page_id, publication = publication_binding
    if not publication_matches_master_pages(
        publication, master_pages, body["masterPagesHash"],
    ):
        raise HTTPException(status_code=409, detail="job intent does not match the registered dossier publication")
    publication_engine = publication.get("engine") if publication else None
    generation_recipe = (
        resolve_generation_recipe(publication)
        if publication_engine in _GENERATED_ENGINES
        else None
    )
    source_recipe = (
        await asyncio.to_thread(_dossier_source_recipe, publication)
        if publication_engine in _SOURCED_ENGINES
        else None
    )
    slideshow_recipe = (
        resolve_slideshow_recipe(publication)
        if publication_engine in _SLIDESHOW_ENGINES
        else None
    )
    if (
        generation_recipe is None
        and source_recipe is None
        and slideshow_recipe is None
    ):
        # A named source refusal (source_master_retired / source_master_held)
        # is the answer, as on /capabilities; otherwise the generic one. Only
        # this refusal path resolves once more, to read the reason.
        source_refusal_reasons = (
            await asyncio.to_thread(_dossier_source_refusal_reasons, publication)
            if publication_engine in _SOURCED_ENGINES
            else []
        )
        raise HTTPException(
            status_code=409,
            detail=source_refusal_reasons[0] if source_refusal_reasons else "recipe_executor_unavailable",
        )
    capability_ceiling = (
        MAX_CAPABILITY_QUANTITY
        if generation_recipe is not None
        else (source_recipe or slideshow_recipe).max_quantity
    )
    if quantity > capability_ceiling:
        raise HTTPException(
            status_code=400,
            detail=f"quantity exceeds recipe ceiling {capability_ceiling}",
        )
    provider_calls = None
    if generation_recipe is not None:
        try:
            provider_calls = generation_recipe.planned_provider_calls(quantity)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
    # Fingerprint only the validated, immutable job contract. Jobs written by
    # older runtimes have no hash; those legacy rows remain replay-compatible.
    job_request_hash = _job_request_hash(
        body, page_id=page_id, lane=x_rt_lane, master_pages=master_pages,
    )
    slideshow_library = None
    if slideshow_recipe is not None:
        # A retry must recover its existing receipt even when the library is
        # temporarily unavailable. The locked check below still closes races
        # with a concurrent creator after this lock is released.
        early_resume: list[str] = []

        def _early_replay() -> dict[str, Any] | None:
            with lock_for(_jobs_path()):
                return _replay_existing_job(
                    _load_jobs(), idempotency_key, job_request_hash, early_resume,
                )

        replay = await asyncio.to_thread(_early_replay)
        for resume_id in early_resume:
            _start_dossier_generation(resume_id)
        if replay is not None:
            return replay
        # The live library read is network I/O and must happen before the
        # durable jobs-store lock is held; the reservation itself is planned
        # and persisted atomically inside the lock below.
        try:
            slideshow_library = await asyncio.to_thread(
                load_recipe_library, slideshow_recipe,
            )
        except SyzygyError as error:
            raise HTTPException(
                status_code=409, detail="recipe_executor_unavailable",
            ) from error

    # The originality feed parse (up to 64 MiB) runs off the event loop and
    # outside the jobs lock; an ON page only (MED-2). Errors surface below.
    preloaded_originality = None
    if scrambler_gate(page_id)[0]:
        try:
            preloaded_originality = await asyncio.to_thread(load_originality_index_cached)
        except ScramblerOriginalityUnavailable as error:
            preloaded_originality = error
    def _create_locked() -> tuple[dict[str, Any] | None, tuple[Any, ...] | None]:
        """The whole locked read-decide-save transaction, run in a worker
        thread so decoding/fsyncing the job store never blocks the event loop."""
        start_generation = False
        start_source = False
        start_truck_recovery = False
        start_slideshow = False
        scrambler_draws = None
        with lock_for(_jobs_path()):
            store = _load_jobs()
            replay = _replay_existing_job(
                store, idempotency_key, job_request_hash, replay_resume,
            )
            if replay is not None:
                return replay, None
            try:
                compaction.read_archive_index(store)
            except compaction.ArchiveIndexUnreadable as error:
                # Unknown archive history: no new job may plan around it.
                raise HTTPException(
                    status_code=503, detail="job store temporarily unavailable",
                ) from error

            job_id = JOB_ID_PREFIX + _secrets.token_hex(8)
            common = {
                "jobId": job_id, "idempotencyKey": idempotency_key,
                "jobRequestHash": job_request_hash,
                "pageId": page_id, "lane": identity["lane"],
                "engine": engine, "recipeId": recipe_id,
                "recipeVersion": recipe_version, "policyHash": policy_hash,
                "recipePublicationPageId": publication_page_id,
                "masterPages": master_pages,
                "masterPagesHash": body["masterPagesHash"],
                "sourceIsolation": body.get("sourceIsolation") or None,
                "constraints": constraints or {}, "quantityRequested": quantity,
                "token": _secrets.token_urlsafe(JOB_TOKEN_BYTES),
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
            recovery_masters = (
                _truck_master_candidates(
                    store, page_id, provider_calls,
                    content_engine=engine,
                    recipe_id=recipe_id,
                    generation_recipe=generation_recipe,
                )
                if generation_recipe is not None
                and recipe_id == TRUCK_RECIPE_ID
                and master_pages["contentNiche"].strip().upper() == "TRUCK"
                else []
            )
            if len(recovery_masters) != provider_calls:
                # Recovery is one complete executor path, not a partial prelude to
                # a fresh provider call. An undersized candidate set cannot satisfy
                # this exact-quantity job, so fall through to fresh prompt planning.
                recovery_masters = []
            if generation_recipe is not None and recovery_masters:
                job_root = (
                    _generation_root() / page_id / recipe_version / job_id
                ).resolve()
                job_root.mkdir(parents=True, exist_ok=False, mode=0o700)
                job = {
                    **common,
                    "sourceKind": "truck_master_recovery",
                    "truckRecoveryClaimVersion": 1,
                    "truckRecoveryAttemptId": _secrets.token_hex(16),
                    "status": "queued",
                    "progress": 0,
                    "clips": [],
                    "artifactRoot": str(job_root),
                    "recoveryMasters": recovery_masters,
                    "dossierRevision": publication["dossierRevision"],
                    "recipeSpecHash": publication["recipeSpecHash"],
                    "engineRegistryHash": generation_recipe.engine_registry_hash,
                    "engineProfileHash": generation_recipe.engine_profile_hash,
                    "formatContractVersion": generation_recipe.format_contract_version,
                    "materialSource": generation_recipe.material_source,
                    "assetType": generation_recipe.asset_type,
                    "executorVersion": generation_recipe.executor_version,
                    "promptCatalogHash": generation_recipe.prompt_catalog_hash,
                    "family": generation_recipe.family_name,
                    "providerModel": generation_recipe.provider_model,
                    "providerCallsPlanned": 0,
                    "providerCallsCompleted": 0,
                    "runtimeId": _GENERATION_RUNTIME_ID,
                }
                start_truck_recovery = True
            elif generation_recipe is not None:
                unavailable_hashes, unavailable_slots = _generated_unavailable_prompts(
                    store, generation_recipe, page_id,
                )
                prompt_plan = plan_prompt_combinations(
                    generation_recipe,
                    idempotency_key,
                    provider_calls,
                    unavailable_hashes,
                    unavailable_slots,
                )
                if len(prompt_plan) != provider_calls:
                    raise HTTPException(
                        status_code=409,
                        detail="prompt_inventory_exhausted",
                        headers={"X-RT-Zero-Reason": PROMPT_INVENTORY_EXHAUSTED},
                    )
                provider_options = new_generation_options(generation_recipe)
                _admit_paid_generation(generation_recipe, provider_options)
                job_root = (
                    _generation_root() / page_id / recipe_version / job_id
                ).resolve()
                job_root.mkdir(parents=True, exist_ok=False, mode=0o700)
                job = {
                    **common,
                    "sourceKind": "generated",
                    "status": "queued",
                    "progress": 0,
                    "clips": [],
                    "artifactRoot": str(job_root),
                    "dossierRevision": publication["dossierRevision"],
                    "recipeSpecHash": publication["recipeSpecHash"],
                    "engineRegistryHash": generation_recipe.engine_registry_hash,
                    "engineProfileHash": generation_recipe.engine_profile_hash,
                    "formatContractVersion": generation_recipe.format_contract_version,
                    "materialSource": generation_recipe.material_source,
                    "assetType": generation_recipe.asset_type,
                    "executorVersion": generation_recipe.executor_version,
                    "promptCatalogHash": generation_recipe.prompt_catalog_hash,
                    "family": generation_recipe.family_name,
                    "providerModel": generation_recipe.provider_model,
                    "providerCallsPlanned": provider_calls,
                    "providerCallsCompleted": 0,
                    "generationOptions": provider_options,
                    "promptPlan": prompt_plan,
                    "generationCheckpointVersion": 1 if PROVIDERS[generation_recipe.engine]["key_id"] == "replicate" else None,
                    "providerCheckpoints": {},
                    "completedGenerationCalls": [],
                    "runtimeId": _GENERATION_RUNTIME_ID,
                }
                start_generation = True
            elif source_recipe is not None:
                job, scrambler_draws = _plan_dossier_source_job(
                    store, source_recipe, publication, common, excluded_windows, preloaded_originality,
                )
                start_source = True
            elif slideshow_recipe is not None:
                if _photo_jobs_paused(store, slideshow_recipe, page_id):
                    raise HTTPException(
                        status_code=409,
                        detail="photo_jobs_cooldown",
                        headers={"X-RT-Zero-Reason": PHOTO_JOBS_COOLDOWN},
                    )
                try:
                    unavailable_signatures = _slideshow_unavailable_signatures(
                        store, slideshow_recipe, page_id,
                    )
                except ValueError as error:
                    raise HTTPException(status_code=503, detail="photo reservation history unavailable") from error
                reserved_keys, opaque_media = _generic_clean_video_reserved_media(
                    store, slideshow_recipe, page_id,
                )
                used_windows = _curated_used_windows(store, slideshow_recipe, page_id)
                plans = plan_slideshows(
                    slideshow_recipe, slideshow_library, quantity,
                    unavailable_signatures, job_id,
                    reserved_media_keys=reserved_keys,
                    opaque_reserved_media=opaque_media,
                    used_windows=used_windows,
                )
                if len(plans) != quantity:
                    # Only an empty plan is explained (the explainer's contract).
                    # A short-but-non-empty plan is a reservation race between the
                    # capability poll and job creation, not a library diagnosis.
                    reason = (
                        explain_empty_slideshow_plan(
                            slideshow_recipe, slideshow_library, quantity,
                            unavailable_signatures,
                            reserved_media_keys=reserved_keys,
                            opaque_reserved_media=opaque_media,
                            used_windows=used_windows,
                        )
                        if not plans
                        else INSUFFICIENT_INVENTORY
                    )
                    raise HTTPException(
                        status_code=409,
                        detail="slideshow_inventory_exhausted",
                        headers={"X-RT-Zero-Reason": reason},
                    )
                # Pin the indexed version of each selected object at admission.
                objects_by_key = {item.key: item for item in slideshow_library.objects}
                generic = (
                    slideshow_recipe.format_slug not in IMAGE_VIDEO_FORMATS
                    and not requires_curated_video_plan(slideshow_recipe)
                )
                for plan in plans:
                    plan["media"] = [
                        {"objectKey": key, "bytes": objects_by_key[key].bytes,
                         **({"sha256": objects_by_key[key].indexed_sha256} if generic else {})}
                        for key in plan["mediaKeys"]
                    ]
                    if generic and any(item["sha256"] is None for item in plan["media"]):
                        raise HTTPException(status_code=409, detail="slideshow_library_object_unindexed")
                job_root = (
                    _generation_root() / page_id / recipe_version / job_id
                ).resolve()
                job_root.mkdir(parents=True, exist_ok=False, mode=0o700)
                job = {
                    **common,
                    "sourceKind": "syzygy_slideshow",
                    "status": "queued",
                    "progress": 0,
                    "clips": [],
                    "artifactRoot": str(job_root),
                    "slideshowPlan": plans,
                    "slideshowClaimVersion": 1,
                    "slideshowAttemptId": _secrets.token_hex(16),
                    "sourceLibraryId": slideshow_recipe.library_id,
                    "librarySnapshotHash": slideshow_library.snapshot_hash,
                    "engineRegistryHash": slideshow_recipe.engine_registry_hash,
                    "engineProfileHash": slideshow_recipe.engine_profile_hash,
                    "formatContractVersion": slideshow_recipe.format_contract_version,
                    "executorVersion": slideshow_recipe.executor_version,
                    "materialSource": slideshow_recipe.material_source,
                    "assetType": slideshow_recipe.asset_type,
                    "dossierRevision": publication["dossierRevision"],
                    "recipeSpecHash": publication["recipeSpecHash"],
                    "runtimeId": _GENERATION_RUNTIME_ID,
                }
                start_slideshow = True
            job[compaction.INSERT_SEQ_KEY] = compaction.allocate_insert_seq(store)
            store["jobs"][job_id] = job
            store["byIdempotency"][idempotency_key] = job_id
            try:
                _save_jobs(store)
            except BaseException:
                # A failed durable save leaves no job, so the Scrambler
                # reservations it reserved must not survive it.
                if scrambler_draws is not None:
                    release_job_reservations(page_id, job_id, reason="enqueue_save_failed")
                raise

        # The attempt id travels with the result so the event-loop launch
        # never re-reads the store to learn it.
        attempt_id = (job.get("truckRecoveryAttemptId") if start_truck_recovery
                      else job.get("slideshowAttemptId") if start_slideshow else None)
        return None, (job_id, job["status"], start_generation, start_source,
                      start_truck_recovery, start_slideshow, attempt_id)

    replay_resume: list[str] = []

    def _launch(result: tuple[Any, Any]) -> None:
        replay, created = result
        for resume_id in replay_resume:
            _start_dossier_generation(resume_id)
        if replay is not None:
            return
        (job_id, _status, start_generation, start_source,
         start_truck_recovery, start_slideshow, attempt_id) = created
        if start_generation:
            _start_dossier_generation(job_id)
        elif start_source:
            _start_dossier_source(job_id)
        elif start_truck_recovery:
            _start_truck_master_recovery(job_id, attempt_id)
        elif start_slideshow:
            _start_syzygy_slideshow(job_id, attempt_id)

    replay, created = await _settle_transaction_then_launch(_create_locked, _launch)
    if replay is not None:
        return replay
    return {"schema": RESPONSE_SCHEMA, "jobId": created[0], "status": created[1]}


@router.post("/v1/jobs")
async def create_job(
    request: Request,
    x_rt_page_id: str | None = Header(default=None),
    x_rt_lane: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    body: dict[str, Any] = Body(default=None),
) -> dict[str, Any]:
    """Exact recipe version under one durable idempotency key.

    Every 409 is logged with its page id and detail so a repeating refusal
    (e.g. ``scrambler_unavailable: origin_mapping_unknown``) is visible in
    Railway logs, not only in the response body.
    """
    try:
        return await _create_job_impl(
            request, x_rt_page_id, x_rt_lane, idempotency_key, authorization,
            body,
        )
    except HTTPException as error:
        if error.status_code == 409:
            page = (x_rt_page_id or "").strip() or "-"
            log.info("POST /api/control-plane/v1/jobs 409 page=%s detail=%s",
                     page, error.detail)
        raise


def _normalize_job_identity(body: dict[str, Any]) -> dict[str, Any]:
    """Share create's scope coercions with receipt lookup and request hashing."""
    return {
        "pageId": str(body.get("pageId") or ""),
        "lane": body.get("lane"),
        "engine": str(body.get("engine") or "").strip(),
        "lockedRecipeId": str(body.get("lockedRecipeId") or "").strip(),
        "recipeVersion": str(body.get("recipeVersion") or "").strip(),
        "policyHash": str(body.get("policyHash") or "").strip(),
    }


def _job_request_hash(
    body: dict[str, Any], *, page_id: str, lane: str,
    master_pages: dict[str, Any],
) -> str:
    """Fingerprint the immutable, canonical create request without IO."""
    identity = _normalize_job_identity(body)
    canonical = {
        **identity,
        "pageId": page_id,
        "lane": str(identity["lane"] or lane),
        "quantity": body.get("quantity"),
        "constraints": body.get("constraints") or {},
        "sourceIsolation": body.get("sourceIsolation") or None,
        "masterPages": master_pages,
        "masterPagesHash": body["masterPagesHash"],
    }
    return "sha256:" + hashlib.sha256(json.dumps(
        canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()


def _replay_photo_reservation(
    reservations: dict[str, Any], key: str, request_hash: str,
) -> dict[str, Any] | None:
    if key not in reservations:
        return None
    record = reservations[key]
    receipt = _photo_reservation_receipt(record)
    if record.get("requestHash") != request_hash:
        raise HTTPException(status_code=409, detail="idempotency_key_reused_with_different_request")
    return receipt


@router.post("/v1/photo-plan-reservations")
def reserve_photo_plan(
    response: Response,
    x_rt_page_id: str | None = Header(default=None),
    x_rt_lane: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    body: dict[str, Any] = Body(default=None),
) -> dict[str, Any]:
    """Reserve one exact managed photo plan for an authenticated remote renderer."""
    require_control_plane_bearer(authorization)
    if (
        not x_rt_page_id or not PAGE_ID_RE.fullmatch(x_rt_page_id)
        or x_rt_lane != CONTROL_PLANE_LANE
        or not idempotency_key or not IDEMPOTENCY_KEY_RE.fullmatch(idempotency_key)
        or not isinstance(body, dict) or set(body) - JOB_FIELDS
        or len(json.dumps(body)) > MAX_GENERATION_JOB_BODY_BYTES
    ):
        raise HTTPException(status_code=400, detail="invalid photo reservation request")
    identity = _normalize_job_identity(body)
    if (
        identity["pageId"] != x_rt_page_id or identity["lane"] != x_rt_lane
        or type(body.get("quantity")) is not int or body["quantity"] != 1
        or body.get("constraints") not in (None, {})
        or body.get("sourceIsolation") != {"partitionKey": f"page:{x_rt_page_id}"}
        or not identity["recipeVersion"] or not identity["policyHash"]
    ):
        raise HTTPException(status_code=400, detail="invalid photo reservation scope")
    recipe_id, engine, version = (
        identity["lockedRecipeId"], identity["engine"], identity["recipeVersion"],
    )
    if recipe_id not in {f"{slug}:master" for slug in IMAGE_VIDEO_FORMATS}:
        raise HTTPException(status_code=409, detail="managed_photo_recipe_required")
    master_pages = exact_intent(body.get("masterPages"), body.get("masterPagesHash"),
                                expected_page_id=x_rt_page_id)
    if master_pages is None or master_pages["contentEngine"] != engine:
        raise HTTPException(status_code=409, detail="job Master Pages intent is missing, stale, or engine-mismatched")

    request_hash = _job_request_hash(
        body, page_id=x_rt_page_id, lane=x_rt_lane, master_pages=master_pages,
    )
    key = hashlib.sha256(idempotency_key.encode()).hexdigest()
    response.headers["Cache-Control"] = "private, no-store"
    try:
        replay = _replay_photo_reservation(_photo_reservations(_read_jobs_snapshot()), key, request_hash)
    except _JobsDecodeFailed as error:
        raise HTTPException(status_code=503, detail="job store temporarily unavailable") from error
    if replay is not None:
        return replay

    intent_hash = body["masterPagesHash"]
    if _current_master_pages_intent(x_rt_page_id, master_pages) != (master_pages, intent_hash):
        raise HTTPException(status_code=409, detail="job Master Pages intent does not match the current roster")
    binding = load_registered_recipe_binding(x_rt_page_id, recipe_id, engine, version, master_pages, intent_hash)
    if binding is None or not publication_matches_master_pages(binding[1], master_pages, intent_hash):
        raise HTTPException(status_code=409, detail="hash-bound dossier publication is required")
    _, publication = binding
    recipe = resolve_slideshow_recipe(publication, require_runtime=False)
    if recipe is None or recipe.format_slug not in IMAGE_VIDEO_FORMATS:
        raise HTTPException(status_code=409, detail="recipe_executor_unavailable")
    try:
        library = load_recipe_library(recipe)
    except SyzygyError as error:
        raise HTTPException(status_code=409, detail="recipe_executor_unavailable") from error

    path = _jobs_path()
    with lock_for(path):
        try:
            # Read fresh inside the same lock as the legacy slideshow writer.
            store = _decode_jobs_snapshot(0).data
        except _JobsDecodeFailed as error:
            raise HTTPException(status_code=503, detail="job store temporarily unavailable") from error
        if not isinstance(store.get("jobs"), dict) or not isinstance(store.get("byIdempotency"), dict):
            raise HTTPException(status_code=503, detail="job store temporarily unavailable")
        reservations = _photo_reservations(store)
        replay = _replay_photo_reservation(reservations, key, request_hash)
        if replay is not None:
            return replay
        try:
            archive = compaction.read_archive_index(store)
        except compaction.ArchiveIndexUnreadable as error:
            raise HTTPException(status_code=503, detail="photo reservation history unavailable") from error
        if (
            compaction.ARCHIVE_INDEX_KEY in store and (
                archive.get("version") != compaction.ARCHIVE_INDEX_VERSION
                or not isinstance(archive.get("slideshow"), list)
            )
            or compaction.ARCHIVE_INDEX_KEY not in store
            and any(entry.is_file() for entry in path.parent.glob(f"{path.name}.archive-*.jsonl"))
        ):
            raise HTTPException(status_code=503, detail="photo reservation history unavailable")
        try:
            unavailable = _slideshow_unavailable_signatures(store, recipe, x_rt_page_id)
        except ValueError as error:
            raise HTTPException(status_code=503, detail="photo reservation history unavailable") from error
        reservation_id = f"photo-{key[:32]}"
        plans = plan_slideshows(recipe, library, 1, unavailable, reservation_id)
        if not plans:
            reason = explain_empty_slideshow_plan(recipe, library, 1, unavailable)
            raise HTTPException(
                status_code=409, detail="slideshow_inventory_exhausted",
                headers={"X-RT-Zero-Reason": reason},
            )
        plan = plans[0]
        receipt = {
            "schema": _PHOTO_RESERVATION_SCHEMA,
            "reservationId": reservation_id,
            "pageId": x_rt_page_id,
            "recipeId": recipe_id,
            "recipeVersion": version,
            "recipeSpecHash": publication["recipeSpecHash"],
            "masterPagesHash": intent_hash,
            "sourceLibraryId": recipe.library_id,
            "librarySnapshotHash": plan["librarySnapshotHash"],
            "photoPlan": plan["photoPlan"],
        }
        _save_jobs({
            **store,
            _PHOTO_RESERVATIONS_KEY: {
                **reservations,
                key: {"requestHash": request_hash, "receipt": receipt},
            },
        })
    return receipt


@router.post("/v1/job-receipts/by-idempotency-key")
def job_by_idempotency_key(
    x_rt_page_id: str | None = Header(default=None),
    x_rt_lane: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    body: dict[str, Any] = Body(default=None),
) -> dict[str, Any]:
    """Reconcile the exact original create request without starting a job."""
    require_control_plane_bearer(authorization)
    if not x_rt_page_id or not PAGE_ID_RE.fullmatch(x_rt_page_id):
        raise HTTPException(status_code=400, detail="X-RT-Page-Id header is required")
    if not x_rt_lane or not LANE_RE.fullmatch(x_rt_lane):
        raise HTTPException(status_code=400, detail="X-RT-Lane header is required")
    if not idempotency_key or not IDEMPOTENCY_KEY_RE.fullmatch(idempotency_key):
        raise HTTPException(status_code=400, detail="Idempotency-Key header is required (8-200 token chars)")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="job body must be a JSON object")
    unknown = sorted(set(body) - JOB_FIELDS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown job fields: {', '.join(unknown)}")
    _reject_prompt_fields(body)
    identity = _normalize_job_identity(body)
    if identity["pageId"] != x_rt_page_id or identity["lane"] != x_rt_lane:
        raise HTTPException(status_code=400, detail="job scope does not match request headers")
    if not all(identity[field]
               for field in ("engine", "lockedRecipeId", "recipeVersion", "policyHash")):
        raise HTTPException(status_code=400, detail="job identity fields are required")
    quantity = body.get("quantity")
    # JSON true is a bool, and bool subclasses int, so older creates stored
    # it (True == 1). This read reconciles that exact original and nothing
    # else. A true that is not already stored, and every other non-int
    # including false, is a 400. This route never writes a job or debits.
    legacy_true = quantity is True
    if not legacy_true and (
        type(quantity) is not int or not 1 <= quantity <= MAX_JOB_QUANTITY
    ):
        raise HTTPException(status_code=400, detail="quantity must be an integer 1..100")
    constraints = body.get("constraints")
    if constraints is not None and not isinstance(constraints, dict):
        raise HTTPException(status_code=400, detail="constraints must be an object")
    if len(json.dumps(body)) > MAX_GENERATION_JOB_BODY_BYTES:
        raise HTTPException(status_code=400, detail="job body too large")
    try:
        source_window_exclusions((constraints or {}).get("sourceWindowExclusions"))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    master_pages = exact_intent(
        body.get("masterPages"), body.get("masterPagesHash"),
        expected_page_id=x_rt_page_id,
    )
    if master_pages is None or master_pages["contentEngine"] != identity["engine"]:
        raise HTTPException(status_code=400, detail="invalid job Master Pages identity")
    request_hash = _job_request_hash(
        body, page_id=x_rt_page_id, lane=x_rt_lane, master_pages=master_pages,
    )

    try:
        store = _read_jobs_snapshot()
    except _JobsDecodeFailed as error:
        raise HTTPException(status_code=503, detail="job store temporarily unavailable") from error
    jobs = store.get("jobs")
    by_idempotency = store.get("byIdempotency")
    if not isinstance(jobs, dict) or not isinstance(by_idempotency, dict):
        raise HTTPException(status_code=503, detail="job store temporarily unavailable")
    job_id = by_idempotency.get(idempotency_key)
    job = jobs.get(job_id) if isinstance(job_id, str) else None
    if (
        not isinstance(job, dict)
        or not re.fullmatch(rf"{JOB_ID_PREFIX}[0-9a-f]{{16}}", job_id)
        or job.get("jobId") != job_id
        or job.get("idempotencyKey") != idempotency_key
        or job.get("pageId") != x_rt_page_id
        or job.get("lane") != x_rt_lane
        or job.get("jobRequestHash") != request_hash
    ):
        # A boolean true is only the historical original above. It is not a
        # quantity for a missing or different request.
        if legacy_true:
            raise HTTPException(
                status_code=400, detail="quantity must be an integer 1..100",
            )
        # Missing, foreign, archived, mismatched and legacy-unhashed rows
        # share a non-enumerating hold response.
        raise HTTPException(status_code=404, detail={"code": "reconciliation_required"})
    if not isinstance(job.get("status"), str) or job["status"] not in GENERATION_RECEIPT_STATUSES:
        raise HTTPException(status_code=503, detail="job store temporarily unavailable")
    return {
        "schema": RESPONSE_SCHEMA,
        "jobId": job_id,
        "status": job["status"],
    }


def _expire_stale_runtime_job(job_id: str, job: dict[str, Any]) -> None:
    """Fail an active job whose runtime is gone (blocking; run in a thread)."""
    if job.get("sourceKind") == "page_source_import":
        # Legacy runners do not hold the claim; a free lock alone does
        # not prove they stopped. New attempts also bind exact identity.
        if _has_source_import_claim(job):
            attempt_id = job["sourceImportAttemptId"]
            with runner_lock(_jobs_path(), job_id) as acquired:
                if acquired:
                    _update_source_import_attempt(
                        job_id, attempt_id, status="failed",
                        error="source_import_runtime_restarted",
                        completedAt=datetime.now(timezone.utc).isoformat(),
                    )
    elif job.get("sourceKind") == "truck_master_recovery":
        if _has_truck_recovery_claim(job):
            with runner_lock(_jobs_path(), job_id) as acquired:
                if acquired:
                    _update_truck_recovery_job(job_id, job["truckRecoveryAttemptId"], job["runtimeId"],
                                               status="failed", error="generation_runtime_restarted",
                                               completedAt=datetime.now(timezone.utc).isoformat())
        else:
            current = _get_job_or_404(job_id)
            if current.get("status") in GENERATION_ACTIVE_STATUSES:
                _update_job(job_id, status="failed", error="generation_runtime_restarted",
                            completedAt=datetime.now(timezone.utc).isoformat())
    elif job.get("sourceKind") == "syzygy_slideshow":
        if _has_slideshow_runner_claim(job):
            with runner_lock(_jobs_path(), job_id) as acquired:
                if acquired:
                    _update_slideshow_job(job_id, job["slideshowAttemptId"], job["runtimeId"],
                                          status="failed", error="generation_runtime_restarted",
                                          completedAt=datetime.now(timezone.utc).isoformat())
        else:
            current = _get_job_or_404(job_id)
            if current.get("status") in GENERATION_ACTIVE_STATUSES:
                _update_job(job_id, status="failed", error="generation_runtime_restarted",
                            completedAt=datetime.now(timezone.utc).isoformat())
    elif job.get("sourceKind") == "dossier_source_dna":
        # Pre-claim owners stay reserved until explicitly reconciled.
        if _has_source_runner_claim(job):
            with runner_lock(_jobs_path(), job_id) as acquired:
                if acquired:
                    current = _get_job_or_404(job_id)
                    if current.get("status") in GENERATION_ACTIVE_STATUSES:
                        expired = _update_source_job(
                            job_id, status="failed",
                            error="generation_runtime_restarted",
                            completedAt=datetime.now(timezone.utc).isoformat(),
                        )
                        if expired is not None and any(
                                isinstance(cut, dict) and "scrambler" in cut
                                for cut in expired.get("sourceCuts", ())):
                            release_job_reservations(expired["pageId"], job_id,
                                                     reason="generation_runtime_restarted")
    else:
        current = _get_job_or_404(job_id)
        if current.get("status") in GENERATION_ACTIVE_STATUSES:
            _update_job(
                job_id, status="failed", error="generation_runtime_restarted",
                completedAt=datetime.now(timezone.utc).isoformat(),
            )


@router.get("/v1/jobs/{job_id}")
async def job_status(
    job_id: str,
    x_rt_page_id: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    require_control_plane_bearer(authorization)
    if not x_rt_page_id or not PAGE_ID_RE.match(x_rt_page_id):
        raise HTTPException(status_code=400, detail="X-RT-Page-Id header is required")
    # Read-only: served from the shared decoded snapshot, decoded off the loop.
    job = await asyncio.to_thread(_get_job_snapshot_or_404, job_id)
    if job["pageId"] != x_rt_page_id:
        raise HTTPException(status_code=404, detail="job not found")
    if _needs_generation_resume(job):
        _start_dossier_generation(job_id)
    should_expire = (
        job.get("sourceKind") in ASYNC_SOURCE_KINDS
        and not _checkpointed_generation(job)
        and job.get("status") in GENERATION_ACTIVE_STATUSES
        and (
            job.get("runtimeId") != _GENERATION_RUNTIME_ID
            or _source_import_active_deadline_expired(job)
        )
    )
    if should_expire:
        if (job.get("sourceKind") == "page_source_import"
                and _has_source_import_claim(job)):
            await _cancel_page_source_import(job_id, job["sourceImportAttemptId"])
        await asyncio.to_thread(_expire_stale_runtime_job, job_id, job)
        job = await asyncio.to_thread(_get_job_snapshot_or_404, job_id)
    if job["pageId"] != x_rt_page_id:
        # A job answers only to the page it belongs to — cross-page status
        # reads would leak what other pages were served.
        raise HTTPException(status_code=404, detail="job not found")
    response = {
        "schema": RESPONSE_SCHEMA,
        "jobId": job["jobId"],
        "status": job["status"],
        "progress": int(job.get("progress") or 0),
    }
    if job["status"] in _FAILURE_TERMINAL_STATUSES:
        # A legacy stored failure may predate the writer invariant. Serve a
        # named marker rather than an empty value, but do not migrate the row
        # during a GET. Active/success states intentionally omit ``error``.
        response["error"] = _terminal_failure_reason(
            job.get("error"), fallback=_UNRECORDED_FAILURE_REASON,
        )
    response.update(_job_status_failure_cause(job))
    return response


# Provider failure cause on the status contract. These patterns mirror the
# Control Plane Worker's tolerant status validator (isLabFailureClass /
# isLabFailureDetail in contentLabClient.js) exactly; a value that does not
# match is dropped, never truncated or rewritten.
_STATUS_FAILURE_CLASS = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}")
_STATUS_FAILURE_DETAIL = re.compile(r"[A-Za-z0-9 _.:,;/()#=+-]{1,64}")
_STATUS_FAILURE_TERMINAL = frozenset({"failed", "error", "cancelled"})


def _job_status_failure_cause(job: dict[str, Any]) -> dict[str, str]:
    """Return the safe errorClass/errorDetail pair for a terminal provider failure.

    Only a job that ended in a terminal failure *because of the provider*
    carries the cause, so a class recorded by an isolated refusal can never be
    attached to an unrelated later failure (ffmpeg, cancellation, restart).
    The values are the short classifier label and provider code the executor
    stored, never the provider message; URL-shaped details are dropped too.
    """
    if (
        job.get("status") not in _STATUS_FAILURE_TERMINAL
        or job.get("error") not in ("provider_generation_failed", "generation_daily_budget_reached")
    ):
        return {}
    cause: dict[str, str] = {}
    error_class = job.get("errorClass")
    if isinstance(error_class, str) and _STATUS_FAILURE_CLASS.fullmatch(error_class):
        cause["errorClass"] = error_class
    detail = job.get("errorDetail")
    if (
        isinstance(detail, str)
        and detail.strip(" ") == detail
        and _STATUS_FAILURE_DETAIL.fullmatch(detail)
        and "://" not in detail
    ):
        cause["errorDetail"] = detail
    return cause
