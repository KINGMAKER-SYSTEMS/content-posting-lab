"""Control Plane generation, recovered-master and slideshow runners."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets as _secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from providers import PROVIDERS
from providers.base import (
    classify_provider_error,
    generate_one,
    multi_crop_vertical,
    provider_error_code,
)
from routers.control_plane import _debit_paid_submission
from routers.control_plane_recipes import (
    load_registered_recipe,
    publication_matches_master_pages,
)
from services import generation_budget, moderation_retry, qa_gate
from services.content_engine_registry import job_profile_authority_matches
from services.control_plane_generation import (
    compose_prompt_combination,
    CROP_MODE_CLIPS,
    dossier_clip_crop,
    dossier_clip_speed,
    dossier_filters_to_color_correction,
    generation_options,
    load_generation_anchor,
    prompt_sha256,
    resolve_generation_recipe,
    typed_recipe_spec,
)
from services.control_plane_image_video import IMAGE_VIDEO_FORMATS
from services.control_plane_inventory import (
    _claim_unique_generated_clip,
    _claim_unique_slideshow_clip,
    TRUCK_CROP_COUNT,
    TRUCK_CROP_MODE,
)
from services.control_plane_job_media import (
    _generated_manifest,
    _job_matches_current_master_pages,
    _page_frame_cut_kwargs,
    _sha256,
    _source_provenance,
    _thumbnail_manifest,
    _video_geometry,
    _video_geometry_for_delivery,
)
from services.control_plane_job_store import (
    _checkpointed_generation,
    _exception_failure_reason,
    _GENERATION_RUNTIME_ID,
    _get_job_or_404,
    _get_job_or_404_async,
    _guarded_job_runner,
    _has_slideshow_runner_claim,
    _has_truck_recovery_claim,
    _jobs_path,
    _load_jobs,
    _save_prediction_checkpoint,
    _settle_source_call,
    _update_job,
    _update_slideshow_job,
    _update_truck_recovery_job,
    GENERATION_ACTIVE_STATUSES,
)
from services.control_plane_slideshows import (
    CLEAN_VIDEO_FORMATS,
    COFFEE_FORMAT_SLUG,
    curated_plan_for_recipe,
    curated_plan_signature,
    curated_variant_number,
    download_syzygy_artifact,
    load_recipe_library,
    observe_library_media,
    poll_syzygy_render,
    requires_curated_video_plan,
    resolve_slideshow_recipe,
    retired_ugc_recipe,
    submit_syzygy_render,
    syzygy_revision,
    ugc_encode_args,
)
from services.ffmpeg import delivery_encode_args, run_color_correct
from services.generation_recovery import (
    PredictionCheckpoint,
    runner_lock,
    store_lock as lock_for,
)
from services.json_store import atomic_save
from services.page_frame import resolved_frame, VERTICAL_FRAME
from services.source_treatment import derived_source_treatment, source_treatment_receipt


log = logging.getLogger("control_plane")


def _prediction_checkpoint_key(call_index: int, attempt: int) -> str:
    return str(call_index) if attempt == 0 else f"{call_index}:{attempt}"


def _attempts_copy(attempts: Any) -> Any:
    """Independent deep copy of the attempts map for `_update_job`.

    `_update_job` publishes its values by reference into the shared read-only
    job snapshot; the executor keeps mutating `attempts` and its row dicts.
    """
    return json.loads(json.dumps(attempts))


def _reserve_moderation_retry(
    job_id: str, call_index: int, attempts: dict[str, list[dict[str, Any]]],
    entry: dict[str, Any],
) -> bool:
    """Atomically reserve one retry against the page's UTC-day budget.

    The reservation is the durable attempt row itself, written in the same
    transaction that counts every job's retries for the page, so concurrent
    jobs and restarts share one budget. First attempts never pass through here.
    """
    budget = moderation_retry.daily_budget()
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store["jobs"][job_id]
        if job.get("status") not in GENERATION_ACTIVE_STATUSES:
            raise RuntimeError("generation_checkpoint_job_not_active")
        used = moderation_retry.retries_used(store, job.get("pageId"), entry["at"][:10])
        if used >= budget:
            return False
        key = str(call_index)
        updated = json.loads(json.dumps(attempts))
        updated.setdefault(key, []).append(dict(entry))
        job["generationAttempts"] = updated
        atomic_save(_jobs_path(), store)
    attempts.setdefault(key, []).append(dict(entry))
    return True


def _verify_preserved_generation(job_root: Path, clips: list) -> None:
    for clip in clips:
        for artifact in [clip, clip.get("source"), clip.get("thumbnail"), clip.get("generatedStill")]:
            if artifact is None:
                continue
            if not isinstance(artifact, dict) or not isinstance(artifact.get("path"), str):
                raise RuntimeError("generation_checkpoint_artifact_invalid")
            path = (job_root / artifact["path"]).resolve()
            if (job_root not in path.parents or not path.is_file()
                    or path.stat().st_size != artifact.get("bytes")
                    or _sha256(path) != artifact.get("sha256")):
                raise RuntimeError("generation_checkpoint_artifact_mismatch")


def _validated_provider_candidates(entry: dict[str, Any], crop_mode: Any) -> list[dict[str, Any]]:
    """A multi-crop provider call must fulfill its complete commissioned set."""
    candidates = entry.get("crops") or [{"file": entry.get("file")}]
    counts = CROP_MODE_CLIPS
    expected = counts.get(crop_mode)
    if expected is not None:
        if not isinstance(candidates, list) or len(candidates) != expected or any(
            not isinstance(candidate, dict)
            or candidate.get("cropMode") != crop_mode
            or type(candidate.get("cropCount")) is not int
            or candidate["cropCount"] != expected
            or type(candidate.get("cropIndex")) is not int
            for candidate in candidates
        ) or {candidate["cropIndex"] for candidate in candidates} != set(range(expected)):
            raise RuntimeError("provider_crop_set_invalid")
        candidates = sorted(candidates, key=lambda candidate: candidate["cropIndex"])
    elif any(isinstance(candidate, dict) and candidate.get("cropMode") in counts for candidate in candidates):
        raise RuntimeError("provider_crop_mode_uncommissioned")
    return candidates


async def _run_dossier_generation(job_id: str) -> None:
    await _get_job_or_404_async(job_id)  # Validate the id before deriving a lock filename.
    with runner_lock(_jobs_path(), job_id) as acquired:
        if not acquired:
            return  # Another live runtime still owns this exact provider work.
        job = await _get_job_or_404_async(job_id)
        if job.get("status") not in GENERATION_ACTIVE_STATUSES:
            return
        await asyncio.to_thread(_update_job, job_id, runtimeId=_GENERATION_RUNTIME_ID)
        await _run_owned_dossier_generation(job_id)


async def _run_owned_dossier_generation(job_id: str) -> None:
    job = await _get_job_or_404_async(job_id)
    if not _job_matches_current_master_pages(job):
        await asyncio.to_thread(_update_job,
            job_id,
            status="failed",
            error="master_pages_strategy_changed",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    publication = load_registered_recipe(
        job.get("recipePublicationPageId") or job["pageId"],
        job["recipeId"], job["engine"], job["recipeVersion"],
    )
    recipe = resolve_generation_recipe(publication) if publication else None
    if (
        recipe is None
        or not job_profile_authority_matches(job, recipe.engine_profile_hash, {
            "formatContractVersion": recipe.format_contract_version,
            "executorVersion": recipe.executor_version,
            "promptCatalogHash": recipe.prompt_catalog_hash,
            "family": recipe.family_name,
            "providerModel": recipe.provider_model,
            "materialSource": recipe.material_source,
            "assetType": recipe.asset_type,
        })
        or job.get("formatContractVersion") != recipe.format_contract_version
        or job.get("promptCatalogHash") != recipe.prompt_catalog_hash
        or job.get("executorVersion") != recipe.executor_version
        or job.get("family") != recipe.family_name
        or job.get("providerModel") != recipe.provider_model
        or job.get("materialSource") != recipe.material_source
        or job.get("assetType") != recipe.asset_type
    ):
        await asyncio.to_thread(_update_job,
            job_id,
            status="failed",
            error="recipe_executor_unavailable",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return

    job_root = Path(job["artifactRoot"]).resolve()
    durable = _checkpointed_generation(job)
    local = generation_budget.is_local_provider(recipe.engine)
    resuming = durable and bool(job.get("providerCheckpoints") or job.get("clips"))
    # Never rewrite bytes already referenced by a preserved manifest when an
    # interrupted crop/treatment is rebuilt from the same paid prediction.
    render_root = job_root / ("renders-resume-" + _secrets.token_hex(6) if resuming else "renders")
    treated_root = job_root / "treated"
    render_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    # New jobs pin their effective provider options at admission. Legacy jobs
    # retain their original inputs, including an already-paid 1080p prediction.
    options = (dict(job["generationOptions"]) if "generationOptions" in job
               else generation_options(recipe))
    duration = int(options.pop("duration", 6))
    resolution = str(options.pop("resolution", "1080p"))
    aspect_ratio = str(options.pop("aspect_ratio", "9:16"))
    calls = int(job["providerCallsPlanned"])
    color_correction = dossier_filters_to_color_correction(recipe)
    clip_speed = dossier_clip_speed(recipe)
    clip_crop = dossier_clip_crop(recipe)
    # A framed page's candidate is always cut into its band, even when the
    # recipe has no grade, speed or crop of its own.
    framed = (resolved_frame(recipe.recipe_spec["renderTreatment"])[0] != VERTICAL_FRAME
              and "frameFit" in recipe.recipe_spec["renderTreatment"])
    manifests: list[dict[str, Any]] = list(job.get("clips", [])) if durable else []
    provider_failures: list[dict[str, Any]] = list(job.get("providerFailures", [])) if durable else []
    # Provider clips the QA gate blocked (services/qa_gate.py, L57098): the
    # paid provider file stays on disk as evidence; it never becomes a clip.
    qa_refused_clips: list[dict[str, Any]] = list(job.get("qaRefusedClips", [])) if durable else []
    qa_mode = qa_gate.gate_mode()
    completed_calls = list(job.get("completedGenerationCalls", [])) if durable else []
    attempts: Any = json.loads(json.dumps(job.get("generationAttempts") or {})) if durable else {}
    provider_calls_completed = len(completed_calls)
    prompt_plan = job.get("promptPlan")
    if (
        not isinstance(prompt_plan, list)
        or len(prompt_plan) != calls
        or any(
            not isinstance(item, dict)
            or not isinstance(item.get("combinationId"), int)
            or not isinstance(item.get("promptHash"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", item["promptHash"])
            for item in prompt_plan
        )
    ):
        await asyncio.to_thread(_update_job,
            job_id,
            status="failed",
            error="prompt_plan_invalid",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    await asyncio.to_thread(_update_job,job_id, status="running", resumePending=False,
                           providerCallsCompleted=provider_calls_completed)

    try:
        if (any(type(index) is not int or index < 0 or index >= calls for index in completed_calls)
                or len(completed_calls) != len(set(completed_calls))):
            raise RuntimeError("generation_checkpoint_invalid")
        if not isinstance(attempts, dict):
            raise RuntimeError("generation_checkpoint_invalid")

        def prompt_provenance_ok(clip: dict[str, Any], index: int) -> bool:
            # The plan's prompt, or a variant whose exact hash a durable
            # succeeded attempt row for this same call recorded.
            plan_hash = prompt_plan[index]["promptHash"]
            variant = clip.get("promptVariant")
            if variant is None:
                return (clip.get("promptHash") == plan_hash
                        and clip.get("basePromptHash", plan_hash) == plan_hash)
            return clip.get("basePromptHash") == plan_hash and any(
                isinstance(row, dict) and row.get("outcome") == "succeeded"
                and type(row.get("attempt")) is int and row["attempt"] >= 1
                and row.get("promptVariant") == variant
                and row.get("promptHash") == clip.get("promptHash")
                for row in (attempts.get(str(index)) or [])
            )

        if manifests:
            await asyncio.to_thread(_verify_preserved_generation, job_root, manifests)
        expected_crops = CROP_MODE_CLIPS.get(options.get("crop_mode"), 1)
        seen_candidates = set()
        for clip in manifests:
            index = clip.get("generationIndex")
            crop = clip.get("delivery", {}).get("crop", {})
            candidate_index = crop.get("index", 0)
            if (type(index) is not int or not 0 <= index < calls
                    or not prompt_provenance_ok(clip, index)
                    or clip.get("promptCombinationId") != prompt_plan[index]["combinationId"]
                    or type(candidate_index) is not int or not 0 <= candidate_index < expected_crops
                    or (index, candidate_index) in seen_candidates
                    or (expected_crops > 1 and crop.get("count") != expected_crops)
                    or clip.get("sourceTreatment") != source_treatment_receipt(
                        job, recipe.recipe_spec["renderTreatment"], clip["sha256"],
                        clip_speed=clip_speed, clip_crop=clip_crop)):
                raise RuntimeError("generation_checkpoint_provenance_mismatch")
            seen_candidates.add((index, candidate_index))
        for index in range(calls):
            group = [clip for clip in manifests if clip.get("generationIndex") == index]
            # A candidate the QA gate refused is accounted for, not missing: its
            # paid file stays as evidence and its row is in qaRefusedClips.
            accounted = ({clip.get("delivery", {}).get("crop", {}).get("index", 0) for clip in group}
                         | {row.get("candidateIndex") for row in qa_refused_clips
                            if row.get("generationIndex") == index})
            complete = (accounted == set(range(expected_crops))
                        and all(prompt_provenance_ok(clip, index) for clip in group))
            if complete and group and index not in completed_calls:
                # The last claim may have been committed immediately before
                # death, without the subsequent completed-call counter write.
                completed_calls.append(index)
            elif index in completed_calls and not complete:
                raise RuntimeError("generation_checkpoint_incomplete_call")
        provider_calls_completed = len(completed_calls)
        # Commission cap: bind this job before its first paid create (and again,
        # idempotently, on every resume) so every create below is also reserved
        # against its commission's lifetime caps. No commission configured for
        # the page: nothing changes. Malformed config or ledger: fail closed here.
        if not local:
            await asyncio.to_thread(
                generation_budget.bind_commission_job,
                generation_budget.jobs_store_path(), job_id, job.get("pageId"),
            )
        for call_index in range(calls):
            if not _job_matches_current_master_pages(job):
                raise RuntimeError("master_pages_strategy_changed")
            if call_index in completed_calls:
                continue
            prior_failure = next((failure for failure in provider_failures
                                  if failure.get("generationIndex") == call_index), None)
            if prior_failure is not None:
                if prior_failure.get("class") == "qa_gate":
                    # The paid call ran and every clip it kept was refused
                    # (qaRefusedClips is the evidence). Never re-pay it; the
                    # batch moves on exactly as the uninterrupted run did.
                    continue
                if (prior_failure.get("class") == "moderation"
                        and isinstance(prior_failure.get("providerRequestId"), str)
                        and prior_failure["providerRequestId"].strip()
                        and str(prior_failure.get("detail", "")).startswith("Replicate failed:")):
                    continue
                raise RuntimeError("provider_generation_failed")
            prompt_entry = prompt_plan[call_index]
            base_prompt, slots = compose_prompt_combination(
                recipe, prompt_entry["combinationId"],
            )
            if prompt_sha256(base_prompt) != prompt_entry["promptHash"]:
                raise RuntimeError("prompt_plan_authority_mismatch")
            anchor = await load_generation_anchor(
                recipe, job["idempotencyKey"], call_index,
            )
            image_data_uri = anchor[0] if anchor else None
            anchor_metadata = anchor[1] if anchor else None
            call_key = str(call_index)
            rows = attempts.get(call_key, [])
            if not isinstance(rows, list) or any(
                not isinstance(row, dict) or row.get("attempt") != number
                for number, row in enumerate(rows)
            ):
                raise RuntimeError("generation_checkpoint_invalid")
            if rows and rows[-1].get("outcome") == "refused":
                # The refusal is recorded; decide its retry exactly once more.
                attempt, reserve = rows[-1]["attempt"] + 1, True
            elif rows:
                # Resume the same paid attempt through its own checkpoint.
                attempt, reserve = rows[-1]["attempt"], False
            else:
                attempt, reserve = 0, False
            attempt_cost = 0.0 if local else moderation_retry.attempt_cost_usd(
                recipe.provider_model, duration, resolution=resolution,
                parameters={**options, "aspect_ratio": aspect_ratio, "image_data_uri": image_data_uri},
            )
            if attempt_cost is None:
                # Every paid submission must be priced to be metered; an
                # unlisted model fails closed rather than metering as free.
                attempt_cost = generation_budget.charged_cost_per_gen(
                    recipe.provider_config.get("cost_per_gen_usd")
                )
            terminal = None
            succeeded = False
            budget_exhausted = False
            while True:
                if reserve:
                    reserve = False
                    if attempt > moderation_retry.RETRIES_PER_CALL:
                        terminal = moderation_retry.RETRIES_EXHAUSTED
                        break
                    if not _job_matches_current_master_pages(job):
                        raise RuntimeError("master_pages_strategy_changed")
                    retry_prompt, retry_variant = moderation_retry.variant_prompt(
                        base_prompt, attempt, recipe.family_name)
                    reserved = await asyncio.to_thread(
                        _reserve_moderation_retry, job_id, call_index, attempts, {
                            "attempt": attempt,
                            "promptHash": prompt_sha256(retry_prompt),
                            "promptVariant": retry_variant,
                            "providerRequestId": None,
                            "class": None,
                            "errorDetail": None,
                            "costUsd": None,
                            "outcome": "pending",
                            "at": datetime.now(timezone.utc).isoformat(),
                        },
                    )
                    if not reserved:
                        terminal = moderation_retry.BUDGET_EXHAUSTED
                        break
                prompt, prompt_variant = moderation_retry.variant_prompt(
                    base_prompt, attempt, recipe.family_name)
                used_prompt_hash = prompt_sha256(prompt)
                rows = attempts.setdefault(call_key, [])
                if attempt == len(rows):
                    rows.append({"attempt": attempt, "promptHash": used_prompt_hash,
                                 "promptVariant": prompt_variant,
                                 "at": datetime.now(timezone.utc).isoformat()})
                row = rows[attempt]
                if row.get("promptHash") != used_prompt_hash or row.get("promptVariant") != prompt_variant:
                    # A row reserved before its family was marked people-free
                    # keeps that reconstruction under the same variant id, so
                    # its paid prediction can still be polled. A hash that
                    # matches neither reconstruction is still a mismatch.
                    for older, older_variant in moderation_retry.attempt_prompts(
                            base_prompt, attempt, recipe.family_name)[1:]:
                        digest = prompt_sha256(older)
                        if row.get("promptHash") == digest and row.get("promptVariant") == older_variant:
                            prompt, prompt_variant, used_prompt_hash = older, older_variant, digest
                            break
                    else:
                        raise RuntimeError("prompt_plan_authority_mismatch")
                provider_job_id = f"{job_id}-g{call_index:02d}" + (f"-r{attempt}" if attempt else "")
                provider_jobs = {
                    provider_job_id: {
                        "videos": [{"index": 0, "status": "queued"}],
                    }
                }
                if durable:
                    checkpoint_key = _prediction_checkpoint_key(call_index, attempt)
                    def persist(record, key=checkpoint_key):
                        _save_prediction_checkpoint(job_id, key, record)
                    provider_jobs[provider_job_id]["videos"][0]["_prediction_checkpoint"] = PredictionCheckpoint(
                        job.get("providerCheckpoints", {}).get(checkpoint_key), persist,
                    )
                # Daily total generation budget: reserve this new billable
                # submission at its own UTC submission day, idempotently. The
                # debit id embeds job/call/attempt, so a moderation retry (or a
                # resumed prediction with the same id) reserves exactly once.
                # Polling/resuming the SAME prediction stays free.
                debit_id = f"{provider_job_id}:s0"
                if not local and not await _debit_paid_submission(attempt_cost, debit_id):
                    row.update({"providerRequestId": None, "class": "generation_budget",
                                "errorDetail": "daily_budget", "costUsd": None,
                                "outcome": "refused",
                                "detail": "Daily paid-generation budget reached before submission"})
                    terminal = "generation_daily_budget_reached"
                    budget_exhausted = True
                    break
                await generate_one(
                    provider_job_id,
                    0,
                    recipe.engine,
                    prompt,
                    aspect_ratio,
                    resolution,
                    duration,
                    image_data_uri,
                    provider_jobs,
                    render_root,
                    "",
                    model_id=recipe.provider_model,
                    cost_usd=attempt_cost,
                    **options,
                )
                entry = provider_jobs[provider_job_id]["videos"][0]
                request_id = entry.get("provider_request_id")
                if entry.get("status") == "done":
                    # A successful prediction is billed; record its estimate.
                    row.update({"providerRequestId": request_id, "class": None,
                                "errorDetail": None, "costUsd": attempt_cost,
                                "outcome": "succeeded"})
                    succeeded = True
                    if attempt:
                        # Recovery accepts a variant prompt hash only from a
                        # durable succeeded row, so persist it before claims.
                        await asyncio.to_thread(_update_job, job_id,
                            generationAttempts=_attempts_copy(attempts),
                            moderationRetryCostUsd=moderation_retry.retry_cost_total(attempts))
                    break
                provider_error = str(entry.get("error") or "")
                if provider_error == "generation_daily_budget_reached":
                    # A provider-layer HTTP/PA retry hit the same daily meter.
                    # Preserve the already-paid ID and use the named terminal
                    # contract, just as an outer planned-call refusal does.
                    row.update({"providerRequestId": request_id, "class": "generation_budget",
                                "errorDetail": "daily_budget", "detail": provider_error,
                                "costUsd": attempt_cost if request_id else None, "outcome": "refused"})
                    terminal = provider_error
                    budget_exhausted = True
                    break
                error_class = classify_provider_error(provider_error)
                refused = not local and moderation_retry.confirmed_refusal(error_class, request_id, provider_error)
                # A refused Replicate prediction is billed like a successful
                # one; no prediction id means nothing was created or billed.
                row.update({"providerRequestId": request_id, "class": error_class,
                            "errorDetail": provider_error_code(provider_error),
                            "detail": provider_error[:300],
                            "costUsd": attempt_cost if request_id else None,
                            "outcome": "refused" if refused else "failed"})
                if not refused:
                    break
                terminal = moderation_retry.retry_blocked(provider_error)
                if terminal is not None:
                    break
                await asyncio.to_thread(_update_job, job_id,
                    generationAttempts=_attempts_copy(attempts),
                    moderationRetryCostUsd=moderation_retry.retry_cost_total(attempts))
                log.info("job=%s generation=%d attempt=%d moderation refusal; considering varied retry",
                         job_id, call_index, attempt)
                attempt += 1
                reserve = True
            if not succeeded:
                # Keep the terminal error code stable and persist why the
                # provider failed: Railway logs rotate, the job store does not,
                # and credit exhaustion needs a different response than a
                # transient provider fault. The status route returns the safe
                # class/code only for a terminal provider failure (see
                # _job_status_failure_cause). A refusal that was retried is
                # not a failure until its retries or budget end.
                last = attempts[call_key][-1]
                provider_error = str(last.get("detail") or "")
                error_class = last.get("class")
                error_detail = last.get("errorDetail")
                failure = {
                    "class": error_class,
                    "provider": recipe.engine,
                    "model": recipe.provider_model,
                    "generationIndex": call_index,
                    "providerRequestId": last.get("providerRequestId"),
                    "detail": provider_error,
                    "at": datetime.now(timezone.utc).isoformat(),
                }
                if terminal is not None:
                    failure["terminal"] = terminal
                    failure["attempts"] = len(attempts[call_key])
                provider_failures.append(failure)
                # errorClass/errorDetail (latest failure) are logged and stored
                # on the job. GET /v1/jobs/{id} returns them only once the job
                # ends failed with provider_generation_failed, sanitised to the
                # Worker's tolerant status validator (opus/lab-errorclass),
                # which must be live before this Lab change is deployed.
                log.warning(
                    "job=%s generation=%d provider=%s errorClass=%s errorDetail=%s terminal=%s",
                    job_id, call_index, recipe.engine, error_class, error_detail, terminal,
                )
                await asyncio.to_thread(_update_job,
                    job_id,
                    errorClass=error_class,
                    errorDetail=error_detail,
                    providerFailure=failure,
                    # list(...): the same aliasing hazard _update_job's
                    # docstring warns about — this loop keeps appending to
                    # provider_failures on a later failed call, after an
                    # earlier call already published this exact list object
                    # into the cache (Tides review of PR #185, round 2,
                    # minor finding: SERVED 2 / ON_DISK 1 without this).
                    providerFailures=list(provider_failures),
                    generationAttempts=_attempts_copy(attempts),
                    moderationRetryCostUsd=moderation_retry.retry_cost_total(attempts),
                )
                if last.get("outcome") == "refused":
                    if budget_exhausted:
                        # Fleet-wide USD budget reached: no later candidate can
                        # reserve either, so stop the remaining plan now (like a
                        # credit failure), preserving any already-claimed output
                        # through the underfilled-batch handling. Raised under
                        # its own name so the executor records the Worker's
                        # refusal contract (error/errorClass/errorDetail).
                        raise RuntimeError("generation_daily_budget_reached")
                    # A confirmed refused prediction whose bounded varied
                    # retries (or the page's daily retry budget) are spent
                    # stays refused. Continue only to the next distinct
                    # candidate already in this job's immutable plan.
                    await asyncio.to_thread(_update_job, job_id,
                        progress=int(((call_index + 1) / calls) * 100))
                    continue
                raise RuntimeError("provider_generation_failed")
            candidates = _validated_provider_candidates(entry, options.get("crop_mode"))
            for candidate_index, candidate in enumerate(candidates):
                if any(clip.get("generationIndex") == call_index
                       and clip.get("delivery", {}).get("crop", {}).get("index", 0) == candidate_index
                       for clip in manifests):
                    continue  # Exact preserved bytes were checked above.
                rel_path = candidate.get("file") if isinstance(candidate, dict) else None
                if not isinstance(rel_path, str) or not rel_path:
                    raise RuntimeError("provider_artifact_missing")
                source = (render_root / rel_path).resolve()
                if render_root.resolve() not in source.parents or not source.is_file():
                    raise RuntimeError("provider_artifact_invalid")
                artifact = source
                frame_cut = {}
                if color_correction or clip_speed != 1.0 or clip_crop is not None or framed:
                    treated_root.mkdir(parents=True, exist_ok=True, mode=0o700)
                    artifact = treated_root / f"g{call_index:02d}-c{candidate_index:02d}.mp4"
                    frame_cut = await _page_frame_cut_kwargs(
                        recipe.recipe_spec["renderTreatment"], source,
                    )
                    await run_color_correct(
                        str(source), str(artifact), color_correction, scale=None,
                        playback_speed=clip_speed,
                        clip_crop=clip_crop,
                        **frame_cut,
                    )
                # QA gate on a provider clip (services/qa_gate.py; L57062 +
                # L57098): broken file, rotation/orientation, codec, SAR,
                # stripped-provider audio and the picture-level sideways test
                # BLOCK; look issues are scored. A SAR-only fault is repaired
                # into treated/ (the provider file is paid evidence and is
                # never rewritten). A blocked candidate is skipped: when a
                # call keeps no candidate it is recorded as a provider
                # failure under class qa_gate, so the existing terminal
                # handling completes the batch with the other clips or fails
                # it with zero, and the consumer plans the deficit.
                qa_manifest = None
                if qa_mode != qa_gate.MODE_OFF:
                    treated_root.mkdir(parents=True, exist_ok=True, mode=0o700)
                    # run_gate never raises (a tool outage passes the clip as
                    # in shadow) and repairs only under enforce.
                    verdict = await asyncio.to_thread(
                        qa_gate.run_gate, artifact,
                        qa_gate.policy_for_generated_clip(recipe, PROVIDERS.get(recipe.engine)), qa_mode,
                        repaired_destination=treated_root / f"g{call_index:02d}-c{candidate_index:02d}-sar1.mp4")
                    log.info("content_lab.qa_gate job_id=%s page_id=%s generation=%s candidate=%s mode=%s"
                             " ok=%s score=%s blocks=%s warnings=%s repaired_sar=%s healed=%s elapsed_ms=%d",
                             job_id, job["pageId"], call_index, candidate_index, qa_mode, verdict.ok,
                             verdict.score, [item.code for item in verdict.blocks],
                             [item.code for item in verdict.warnings], verdict.repaired_sar, list(verdict.healed),
                             int(verdict.elapsed_s * 1000))
                    if (verdict.repaired_sar or verdict.healed) and verdict.path is not None:
                        artifact = Path(verdict.path)
                    if not verdict.ok and qa_mode == qa_gate.MODE_ENFORCE:
                        if artifact != source:
                            artifact.unlink(missing_ok=True)
                        qa_refused_clips.append({
                            "generationIndex": call_index,
                            "candidateIndex": candidate_index,
                            "file": rel_path,
                            "reason": verdict.reason,
                            "detail": verdict.detail[:200],
                        })
                        log.warning("content_lab.qa_gate_refused page=%s job=%s generation=%s candidate=%s"
                                    " reason=%s detail=%s", job["pageId"], job_id, call_index,
                                    candidate_index, verdict.reason, verdict.detail)
                        await asyncio.to_thread(_update_job, job_id, qaRefusedClips=list(qa_refused_clips))
                        if candidate_index == len(candidates) - 1 and not any(
                                clip.get("generationIndex") == call_index for clip in manifests):
                            blocked = [row for row in qa_refused_clips if row["generationIndex"] == call_index]
                            failure = {
                                "class": "qa_gate",
                                "provider": recipe.engine,
                                "model": recipe.provider_model,
                                "generationIndex": call_index,
                                "providerRequestId": None,
                                "detail": blocked[0]["reason"],
                                "terminal": blocked[0]["reason"],
                                "at": datetime.now(timezone.utc).isoformat(),
                            }
                            provider_failures.append(failure)
                            await asyncio.to_thread(_update_job, job_id,
                                errorClass="qa_gate", errorDetail=blocked[0]["reason"],
                                providerFailure=failure, providerFailures=list(provider_failures))
                        continue
                    qa_manifest = verdict.manifest(mode=qa_mode)
                manifest = _generated_manifest(job_root, artifact)
                if qa_manifest is not None:
                    manifest["qaGate"] = qa_manifest
                manifest["generationIndex"] = call_index
                manifest["promptCombinationId"] = prompt_entry["combinationId"]
                # promptHash is the prompt actually sent; the immutable plan's
                # hash stays alongside it, with the deterministic variant id
                # (None for the plan's own prompt).
                manifest["promptHash"] = used_prompt_hash
                manifest["basePromptHash"] = prompt_entry["promptHash"]
                manifest["promptVariant"] = prompt_variant
                manifest["promptSlots"] = slots
                manifest["clipSpeed"] = clip_speed
                manifest["clipCrop"] = clip_crop
                if frame_cut:
                    manifest["frameCut"] = {"frame": frame_cut["page_frame"], "frameFit": frame_cut["frame_fit"]}
                manifest["sourceTreatment"] = source_treatment_receipt(
                    job,
                    recipe.recipe_spec["renderTreatment"],
                    manifest["sha256"],
                    clip_speed=clip_speed,
                    clip_crop=clip_crop,
                )
                provider_source = source
                provider_image_rel_path = entry.get("provider_image_file")
                provider_image = None
                if provider_image_rel_path is not None:
                    if not isinstance(provider_image_rel_path, str) or not provider_image_rel_path:
                        raise RuntimeError("provider_image_missing")
                    provider_image = (render_root / provider_image_rel_path).resolve()
                    if render_root.resolve() not in provider_image.parents or not provider_image.is_file():
                        raise RuntimeError("provider_image_invalid")
                delivery = None
                if isinstance(candidate, dict) and candidate.get("cropMode") in {
                    "dual", "triptych", "both",
                }:
                    master_rel_path = entry.get("provider_master_file")
                    if not isinstance(master_rel_path, str) or not master_rel_path:
                        raise RuntimeError("provider_master_missing")
                    provider_source = (render_root / master_rel_path).resolve()
                    if render_root.resolve() not in provider_source.parents or not provider_source.is_file():
                        raise RuntimeError("provider_master_invalid")
                    crop_index = candidate.get("cropIndex")
                    crop_count = candidate.get("cropCount")
                    crop_width = candidate.get("width")
                    crop_height = candidate.get("height")
                    if (
                        not isinstance(crop_index, int)
                        or not isinstance(crop_count, int)
                        or crop_index < 0
                        or crop_index >= crop_count
                        or not isinstance(crop_width, int)
                        or crop_width <= 0
                        or not isinstance(crop_height, int)
                        or crop_height <= 0
                    ):
                        raise RuntimeError("provider_crop_geometry_invalid")
                    provider_master = _generated_manifest(job_root, provider_source)
                    delivery = {
                        "aspectRatio": "9:16",
                        "width": crop_width,
                        "height": crop_height,
                        "crop": {
                            "mode": candidate["cropMode"],
                            "index": crop_index,
                            "count": crop_count,
                            "groupId": f"sha256:{provider_master['sha256']}",
                            "sourceSha256": provider_master["sha256"],
                        },
                    }
                    manifest["delivery"] = delivery
                source_manifest = _generated_manifest(job_root, provider_source)
                manifest["source"] = _source_provenance(job, {
                    "recipeId": recipe.recipe_id,
                    "recipeVersion": job["recipeVersion"],
                    "path": source_manifest["path"],
                    "sha256": source_manifest["sha256"],
                    "bytes": source_manifest["bytes"],
                })
                manifest["thumbnail"] = await _thumbnail_manifest(
                    job_root, artifact, len(manifests),
                )
                if anchor_metadata is not None:
                    manifest["anchor"] = anchor_metadata
                if provider_image is not None:
                    manifest["generatedStill"] = _generated_manifest(job_root, provider_image)
                if not _job_matches_current_master_pages(job):
                    raise RuntimeError("master_pages_strategy_changed")
                # The claim locks, decodes and fsyncs the job store: keep it
                # off the event loop like the progress write below it.
                await asyncio.to_thread(_claim_unique_generated_clip, job_id, manifest)
                manifests.append(manifest)
            if any(clip.get("generationIndex") == call_index for clip in manifests):
                # A call that kept no clip (every candidate QA-refused) is not
                # completed: its failure row stays, and a resume never re-pays it.
                provider_calls_completed += 1
                completed_calls.append(call_index)
            # `_update_job` now publishes the saved dict straight to the
            # read cache (_save_jobs). A caller-owned list handed to it is
            # therefore aliased into that cache, not copied — this loop
            # keeps appending to `completed_calls` on later iterations, so
            # passing the live reference would let the published snapshot's
            # job silently grow past what was actually published for it.
            # `list(...)` freezes what this write actually saw.
            await asyncio.to_thread(_update_job,
                job_id,
                progress=int(((call_index + 1) / calls) * 100),
                providerCallsCompleted=provider_calls_completed,
                completedGenerationCalls=list(completed_calls),
                generationAttempts=_attempts_copy(attempts),
                moderationRetryCostUsd=moderation_retry.retry_cost_total(attempts),
            )
        if provider_failures:
            # Retain the same truthful partial/zero-output terminal handling,
            # including the error, after all independent planned candidates.
            raise RuntimeError("provider_generation_failed")
    except asyncio.CancelledError as cancelled:
        if durable and cancelled.args == ("generation_runtime_shutdown",):
            # Only application shutdown pauses work. An explicit cancellation
            # or changed strategy retains its existing terminal behavior.
            await asyncio.to_thread(_update_job, job_id, status="queued", resumePending=True)
            raise
        shutil.rmtree(job_root, ignore_errors=True)
        await asyncio.to_thread(_update_job,
            job_id,
            status="failed",
            error="generation_cancelled",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        raise
    except Exception as error:  # provider and ffmpeg failures are job state
        complete_manifests = [clip for clip in manifests
                              if not durable or clip.get("generationIndex") in completed_calls]
        if str(error) == "generation_daily_budget_reached":
            # A later billable submission (retry / PA resubmission / second call)
            # could not reserve against the daily meter. End failed under the
            # Worker's refusal contract and PRESERVE any already-claimed paid
            # output (do not discard work). errorClass/errorDetail were already
            # persisted by the executor loop; report the reset within the
            # Worker's existing closed terminal-error envelope.
            budget_detail = generation_budget.failure_detail()
            await asyncio.to_thread(_update_job,
                job_id,
                status="failed",
                error="generation_daily_budget_reached",
                errorClass="generation_budget",
                errorDetail=budget_detail,
                clips=complete_manifests,
                uncompletedGenerationClips=[clip for clip in manifests if clip not in complete_manifests],
                providerCallsCompleted=len(completed_calls),
                completedGenerationCalls=list(completed_calls),
                completedAt=datetime.now(timezone.utc).isoformat(),
            )
            return
        if (str(error) == "provider_generation_failed" and complete_manifests
                and _job_matches_current_master_pages(job)):
            # Earlier calls already produced fully treated, claimed clips. A
            # later provider failure ends this batch, not those paid outputs.
            # Preserve requested/completed counts and the error; the consumer
            # admits the actual artifacts and plans the remaining deficit.
            await asyncio.to_thread(_update_job,
                job_id,
                status="completed",
                progress=100,
                clips=complete_manifests,
                uncompletedGenerationClips=[clip for clip in manifests if clip not in complete_manifests],
                providerCallsCompleted=len(completed_calls),
                completedGenerationCalls=list(completed_calls),
                error=str(error),
                completedAt=datetime.now(timezone.utc).isoformat(),
            )
            return
        if not resuming:
            shutil.rmtree(job_root, ignore_errors=True)
        await asyncio.to_thread(_update_job,
            job_id,
            status="failed",
            error=_exception_failure_reason(error),
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return

    if not _job_matches_current_master_pages(job):
        await asyncio.to_thread(_update_job,
            job_id,
            status="failed",
            error="master_pages_strategy_changed",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    await asyncio.to_thread(_update_job,
        job_id,
        status="completed",
        progress=100,
        clips=manifests,
        providerCallsCompleted=len(completed_calls),
        completedGenerationCalls=list(completed_calls),
        completedAt=datetime.now(timezone.utc).isoformat(),
        **({"qaRefusedClips": list(qa_refused_clips)} if qa_refused_clips else {}),
    )


_TRUCK_RECOVERY_ATTEMPT_UNSET = object()


async def _run_truck_master_recovery(job_id: str, expected_attempt: Any = _TRUCK_RECOVERY_ATTEMPT_UNSET,
                                     expected_runtime: Any = _TRUCK_RECOVERY_ATTEMPT_UNSET) -> None:
    initial = await _get_job_or_404_async(job_id)
    attempt = initial.get("truckRecoveryAttemptId") if expected_attempt is _TRUCK_RECOVERY_ATTEMPT_UNSET else expected_attempt
    runtime = _GENERATION_RUNTIME_ID if expected_runtime is _TRUCK_RECOVERY_ATTEMPT_UNSET else expected_runtime
    with runner_lock(_jobs_path(), job_id) as acquired:
        if not acquired:
            return
        current = await _get_job_or_404_async(job_id)
        if (not _has_truck_recovery_claim(current) or current.get("sourceKind") != "truck_master_recovery"
                or current.get("truckRecoveryAttemptId") != attempt or current.get("runtimeId") != runtime
                or current.get("status") not in GENERATION_ACTIVE_STATUSES):
            return
        try:
            await _run_owned_truck_master_recovery(job_id, attempt, runtime)
        except BaseException as error:
            await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime,
                                      status="failed", error=("generation_cancelled"
                                      if isinstance(error, asyncio.CancelledError) else _exception_failure_reason(error)),
                                      completedAt=datetime.now(timezone.utc).isoformat())
            if not isinstance(error, Exception):
                raise


async def _run_owned_truck_master_recovery(job_id: str, attempt: str, runtime: str) -> None:
    """Turn preserved paid truck masters into five exact portrait deliveries.

    This path never calls a model. It copies and re-hashes the previously
    completed output, proves it is landscape, then uses the same five-way crop
    executor as new truck generations. The new job's normal artifact endpoint
    lets the existing Control Plane replenishment transaction download, hash,
    admit, scan and approve the results without a parallel write path.
    """
    job = await _get_job_or_404_async(job_id)
    if not _job_matches_current_master_pages(job):
        await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime,
            status="failed",
            error="master_pages_strategy_changed",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    publication = load_registered_recipe(
        job.get("recipePublicationPageId") or job["pageId"],
        job["recipeId"], job["engine"], job["recipeVersion"],
    )
    recipe_spec = typed_recipe_spec(publication) if publication else None
    if (
        recipe_spec is None
        or publication.get("recipeSpecHash") != job.get("recipeSpecHash")
        or publication.get("recipeSpecHash") != "sha256:" + hashlib.sha256(
            publication["recipeSpecCanonical"].encode("utf-8"),
        ).hexdigest()
        or not publication_matches_master_pages(publication, job["masterPages"], job["masterPagesHash"])
    ):
        await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime, status="failed", error="truck_master_recipe_unavailable",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    job_root = Path(job["artifactRoot"]).resolve()
    master_root = job_root / "masters"
    master_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    masters = job.get("recoveryMasters")
    if not isinstance(masters, list) or not masters:
        await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime, status="failed", error="truck_master_recovery_empty",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    manifests: list[dict[str, Any]] = []
    if await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime, status="running", progress=0) is None:
        return
    try:
        for master_index, candidate in enumerate(masters):
            if not _job_matches_current_master_pages(job):
                raise RuntimeError("master_pages_strategy_changed")
            source_root = Path(candidate["artifactRoot"]).resolve()
            source = (source_root / candidate["path"]).resolve()
            if (
                source_root not in source.parents
                or not source.is_file()
                or source.stat().st_size != candidate["bytes"]
                or _sha256(source) != candidate["sha256"]
            ):
                raise RuntimeError("truck_master_bytes_changed")
            await _video_geometry(source)
            copied = master_root / f"{candidate['sha256']}.mp4"
            if not copied.is_file():
                shutil.copyfile(source, copied)
            copied_manifest = _generated_manifest(job_root, copied)
            if (
                copied_manifest["sha256"] != candidate["sha256"]
                or copied_manifest["bytes"] != candidate["bytes"]
            ):
                raise RuntimeError("truck_master_copy_mismatch")
            crops = await multi_crop_vertical(copied, TRUCK_CROP_MODE)
            if len(crops) != TRUCK_CROP_COUNT:
                raise RuntimeError("truck_master_crop_count_invalid")
            crop_width, crop_height = await _video_geometry_for_delivery(crops[0])
            for crop_index, crop in enumerate(crops):
                geometry = await _video_geometry_for_delivery(crop)
                if geometry != (crop_width, crop_height):
                    raise RuntimeError("truck_master_crop_geometry_mismatch")
                manifest = _generated_manifest(job_root, crop)
                inherited_treatment = derived_source_treatment(
                    candidate.get("sourceTreatment"), candidate["sha256"],
                    manifest["sha256"], job, recipe_spec["renderTreatment"],
                    parent_job_id=candidate.get("sourceJobId"),
                )
                if inherited_treatment is not None:
                    manifest["sourceTreatment"] = inherited_treatment
                source_authority = candidate["source"]
                manifest["source"] = _source_provenance(job, {
                    "recipeId": source_authority.get("recipeId") or job["recipeId"],
                    "recipeVersion": source_authority.get("recipeVersion") or job["recipeVersion"],
                    "path": copied_manifest["path"],
                    "sha256": copied_manifest["sha256"],
                    "bytes": copied_manifest["bytes"],
                })
                manifest["delivery"] = {
                    "aspectRatio": "9:16",
                    "width": crop_width,
                    "height": crop_height,
                    "crop": {
                        "mode": TRUCK_CROP_MODE,
                        "index": crop_index,
                        "count": TRUCK_CROP_COUNT,
                        "groupId": f"sha256:{copied_manifest['sha256']}",
                        "sourceSha256": copied_manifest["sha256"],
                    },
                }
                manifest["thumbnail"] = await _thumbnail_manifest(
                    job_root, crop, len(manifests),
                )
                manifests.append(manifest)
            if await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime,
                    progress=int(((master_index + 1) / len(masters)) * 100)) is None:
                return
    except asyncio.CancelledError:
        failed = await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime,
            status="failed",
            error="generation_cancelled",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        if failed is not None and not failed.get("clips"):
            shutil.rmtree(job_root, ignore_errors=True)
        raise
    except Exception as error:
        failed = await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime, status="failed", error=_exception_failure_reason(error),
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        if failed is not None and not failed.get("clips"):
            shutil.rmtree(job_root, ignore_errors=True)
        return
    if not _job_matches_current_master_pages(job):
        await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime,
            status="failed",
            error="master_pages_strategy_changed",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    await _settle_source_call(_update_truck_recovery_job, job_id, attempt, runtime,
        status="completed", progress=100, clips=manifests,
        completedAt=datetime.now(timezone.utc).isoformat(),
    )


_SLIDESHOW_ATTEMPT_UNSET = object()


async def _run_syzygy_slideshow(job_id: str, expected_attempt: Any = _SLIDESHOW_ATTEMPT_UNSET,
                                  expected_runtime: Any = _SLIDESHOW_ATTEMPT_UNSET) -> None:
    initial = await _get_job_or_404_async(job_id)
    attempt = initial.get("slideshowAttemptId") if expected_attempt is _SLIDESHOW_ATTEMPT_UNSET else expected_attempt
    runtime = _GENERATION_RUNTIME_ID if expected_runtime is _SLIDESHOW_ATTEMPT_UNSET else expected_runtime
    with runner_lock(_jobs_path(), job_id) as acquired:
        if not acquired:
            return
        current = await _get_job_or_404_async(job_id)
        if (not _has_slideshow_runner_claim(current) or current.get("sourceKind") != "syzygy_slideshow"
                or current.get("slideshowAttemptId") != attempt or current.get("runtimeId") != runtime
                or current.get("status") not in GENERATION_ACTIVE_STATUSES):
            return
        try:
            await _run_owned_syzygy_slideshow(job_id, attempt, runtime)
        except BaseException as error:
            await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime,
                                      status="failed", error=("slideshow_render_cancelled"
                                      if isinstance(error, asyncio.CancelledError) else _exception_failure_reason(error)),
                                      completedAt=datetime.now(timezone.utc).isoformat())
            if not isinstance(error, Exception):
                raise


async def _run_owned_syzygy_slideshow(job_id: str, attempt: str, runtime: str) -> None:
    """Render reserved Syzygy plans under one page's locked recipe."""
    job = await _get_job_or_404_async(job_id)
    if not _job_matches_current_master_pages(job):
        await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime,
            status="failed",
            error="master_pages_strategy_changed",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    publication = load_registered_recipe(
        job.get("recipePublicationPageId") or job["pageId"],
        job["recipeId"], job["engine"], job["recipeVersion"],
    )
    recipe = (
        resolve_slideshow_recipe(publication)
        if isinstance(publication, dict)
        else None
    )
    # A job planned before an ugc-slideshow executor change still runs the plan
    # it was given: a version in the closed retired map resolves to that exact
    # file. Any other mismatch still fails closed below.
    if recipe is not None:
        recipe = retired_ugc_recipe(recipe, job) or recipe
    if (
        recipe is None
        or job.get("sourceLibraryId") != recipe.library_id
        or not job_profile_authority_matches(job, recipe.engine_profile_hash, {
            "engine": recipe.engine,
            "sourceLibraryId": recipe.library_id,
            "formatContractVersion": recipe.format_contract_version,
            "executorVersion": recipe.executor_version,
            "materialSource": recipe.material_source,
            "assetType": recipe.asset_type,
        })
        or job.get("engine") != recipe.engine
        or job.get("formatContractVersion") != recipe.format_contract_version
        or job.get("executorVersion") != recipe.executor_version
        or job.get("materialSource") != recipe.material_source
        or job.get("assetType") != recipe.asset_type
    ):
        await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime,
            status="failed",
            error="slideshow_recipe_executor_unavailable",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return

    if recipe.format_slug == "lyric-video":
        from services.control_plane_lyric_video import validate_managed_lyric_job
        try:
            validate_managed_lyric_job(job, publication, recipe.recipe_spec)
        except (KeyError, TypeError, ValueError):
            await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime, status="failed",
                error="lyric_recipe_authority_mismatch", completedAt=datetime.now(timezone.utc).isoformat())
            return

    job_root = Path(job["artifactRoot"]).resolve()
    treated_root = job_root / "treated"
    treated_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    renders_root = job_root / "renders"
    renders_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    color_correction = dossier_filters_to_color_correction(recipe)
    clip_speed = dossier_clip_speed(recipe)
    # The slideshow executor always delivers 9:16. A missing custom crop
    # means the neutral centered crop, never a renderer-default frame.
    clip_crop = dossier_clip_crop(recipe) or {
        "zoom": 1.0, "focusX": 0.5, "focusY": 0.5,
    }
    plans = job.get("slideshowPlan")
    if not isinstance(plans, list) or not plans:
        await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime,
            status="failed",
            error="slideshow_recipe_selection_missing",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    templates = {template.slug: template for template in recipe.templates}
    manifests: list[dict[str, Any]] = []
    if await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime, status="running", progress=0) is None:
        return
    try:
        library = await asyncio.to_thread(load_recipe_library, recipe)
        if library.library_id != recipe.library_id:
            raise RuntimeError("slideshow_library_binding_changed")
        objects_by_key = {item.key: item for item in library.objects}
        for index, plan in enumerate(plans):
            if not _job_matches_current_master_pages(job):
                raise RuntimeError("master_pages_strategy_changed")
            if not isinstance(plan, dict):
                raise RuntimeError("slideshow_plan_invalid")
            template_slug = plan.get("templateSlug")
            media_keys = plan.get("mediaKeys")
            signature = plan.get("signature")
            snapshot_hash = plan.get("librarySnapshotHash")
            planned_media = plan.get("media")
            template = (
                templates.get(template_slug)
                if isinstance(template_slug, str)
                else None
            )
            image_video = recipe.format_slug in IMAGE_VIDEO_FORMATS
            curated = requires_curated_video_plan(recipe)
            if (
                not (curated or image_video)
                and isinstance(planned_media, list)
                and any(isinstance(item, dict) and "sha256" not in item for item in planned_media)
            ):
                raise RuntimeError("slideshow_source_pin_missing")
            if curated and not isinstance(plan.get("windows"), list):
                raise RuntimeError("slideshow_plan_invalid")
            if not curated and "windows" in plan:
                raise RuntimeError("slideshow_plan_invalid")
            if image_video:
                from services.control_plane_image_video import (
                    image_video_plan_signature,
                    image_video_variant_number,
                    recipe_image_video_plan_for_variant,
                )
                photo_plan = plan.get("photoPlan") if isinstance(plan, dict) else None
                variant = image_video_variant_number(photo_plan)
                canonical = (
                    recipe_image_video_plan_for_variant(recipe, library, variant)
                    if variant is not None else None
                )
                if (
                    canonical is None
                    or not isinstance(photo_plan, dict)
                    or not isinstance(photo_plan.get("media"), list)
                    or signature != canonical["signature"]
                    or signature != image_video_plan_signature(photo_plan)
                    or media_keys != canonical["mediaKeys"]
                ):
                    raise RuntimeError("slideshow_plan_invalid")
                pinned_by_key = {row["key"]: (row["sha256"], row["bytes"]) for row in photo_plan["media"]}
                if (not isinstance(planned_media, list)
                        or planned_media != [{"objectKey": key, "bytes": pinned_by_key[key][1]} for key in media_keys]):
                    raise RuntimeError("slideshow_plan_invalid")
            elif curated:
                # The approved montage (variant 0) or one re-chop variant,
                # re-derived from the pinned executor and the live library.
                variant = curated_variant_number(plan)
                canonical = (
                    curated_plan_for_recipe(recipe, library, variant)
                    if variant is not None else None
                )
                if canonical is None:
                    raise RuntimeError("slideshow_plan_invalid")
                if (
                    signature != canonical["signature"]
                    or signature != curated_plan_signature(plan)
                    or media_keys != canonical["mediaKeys"]
                    or any(
                        not isinstance(window, dict)
                        or window.get("key") is None
                        for window in plan["windows"]
                    )
                ):
                    raise RuntimeError("slideshow_plan_invalid")
                # Unique 15-key media for observation/receipt, plus full windows.
                if len(set(media_keys)) != len(media_keys):
                    raise RuntimeError("slideshow_plan_invalid")
                pinned_by_key = {
                    window["key"]: (window["sourceSha256"], window["sourceBytes"])
                    for window in plan["windows"]
                }
                if len(pinned_by_key) != len(media_keys):
                    raise RuntimeError("slideshow_plan_invalid")
                valid = (
                    not isinstance(signature, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", signature)
                    or not isinstance(snapshot_hash, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", snapshot_hash)
                    or not isinstance(planned_media, list)
                    or [
                        item.get("objectKey") if isinstance(item, dict) else None
                        for item in planned_media
                    ] != media_keys
                    or any(
                        not isinstance(item.get("bytes"), int)
                        or isinstance(item.get("bytes"), bool)
                        or item.get("bytes") <= 0
                        for item in planned_media
                        if isinstance(item, dict)
                    )
                )
                if valid:
                    raise RuntimeError("slideshow_plan_invalid")
            elif (
                template is None
                or not isinstance(media_keys, list)
                or len(media_keys) != template.media_count
                or any(not isinstance(key, str) for key in media_keys)
                or not isinstance(signature, str)
                or not re.fullmatch(r"[0-9a-f]{64}", signature)
                or signature != hashlib.sha256(json.dumps(
                    {"templateSlug": template_slug, "mediaKeys": media_keys},
                    sort_keys=True, separators=(",", ":"),
                ).encode()).hexdigest()
                or not isinstance(snapshot_hash, str)
                or not re.fullmatch(r"[0-9a-f]{64}", snapshot_hash)
                or not isinstance(planned_media, list)
                or [
                    item.get("objectKey") if isinstance(item, dict) else None
                    for item in planned_media
                ] != media_keys
                or any(
                    not isinstance(item.get("bytes"), int)
                    or isinstance(item.get("bytes"), bool)
                    or item.get("bytes") <= 0
                    or not isinstance(item.get("sha256"), str)
                    or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
                    for item in planned_media
                    if isinstance(item, dict)
                )
            ):
                raise RuntimeError("slideshow_plan_invalid")
            if not (curated or image_video):
                pinned_by_key = {
                    item["objectKey"]: (item["sha256"], item["bytes"])
                    for item in planned_media
                }
            for item in planned_media:
                live = objects_by_key.get(item["objectKey"])
                if live is None or live.bytes != item["bytes"]:
                    raise RuntimeError("slideshow_library_object_changed")
                if not (curated or image_video) and live.indexed_sha256 != item["sha256"]:
                    raise RuntimeError("slideshow_library_object_changed")
            before = await observe_library_media(library, media_keys)
            # Verify actual streamed bytes against the admission pin before
            # submitting to Syzygy, including ordinary photo slideshows.
            observed = {row["objectKey"]: row for row in before}
            for key in media_keys:
                row = observed.get(key)
                pinned_sha, pinned_bytes = pinned_by_key[key]
                if (
                    row is None
                    or row["sha256"] != pinned_sha
                    or row["bytes"] != pinned_bytes
                ):
                    raise RuntimeError("slideshow_source_sha_mismatch")
            # The renderer may roll between plans; each artifact records the
            # exact revision observed immediately before its own submission.
            renderer_revision = await syzygy_revision()
            render_job_id, _quality = await submit_syzygy_render(
                plan,
                page_id=job["pageId"],
                recipe_version=job["recipeVersion"],
                format_slug=recipe.format_slug,
                lab_job_id=job_id,
            )
            play_url = await poll_syzygy_render(render_job_id)
            raw_render = renders_root / f"render-{index:04d}.mp4"
            await download_syzygy_artifact(play_url, raw_render)
            after = await observe_library_media(library, media_keys)
            if after != before:
                raise RuntimeError("slideshow_source_mutated_during_render")
            destination = treated_root / f"slideshow-{index:04d}.mp4"
            encode_args = (
                ugc_encode_args(recipe.encode_preset)
                if recipe.format_slug in CLEAN_VIDEO_FORMATS or recipe.format_slug in IMAGE_VIDEO_FORMATS or recipe.format_slug == COFFEE_FORMAT_SLUG
                else delivery_encode_args(recipe.encode_preset)
            )
            await run_color_correct(
                str(raw_render), str(destination), color_correction,
                scale=None,
                encode_args=encode_args,
                playback_speed=clip_speed,
                clip_crop=clip_crop,
                clip_crop_size=(recipe.output_width, recipe.output_height),
            )
            manifest = _generated_manifest(job_root, destination)
            manifest["clipSpeed"] = clip_speed
            manifest["clipCrop"] = clip_crop
            manifest["sourceTreatment"] = source_treatment_receipt(
                job,
                recipe.recipe_spec["renderTreatment"],
                manifest["sha256"],
                clip_speed=clip_speed,
                clip_crop=clip_crop,
            )
            if recipe.format_slug == "lyric-video":
                from services.control_plane_lyric_video import managed_lyric_binding
                manifest["lyricTiming"] = managed_lyric_binding(job, publication, recipe.recipe_spec, manifest["sha256"])
            manifest["source"] = _source_provenance(job, {
                "schema": "content-lab.syzygy-slideshow-source.v1",
                "kind": "syzygy_slideshow",
                "recipeId": recipe.recipe_id,
                "recipeVersion": job["recipeVersion"],
                "sourceLibraryId": recipe.library_id,
                "librarySnapshotHash": snapshot_hash,
                "templateSlug": template_slug,
                "planSignature": signature,
                "rendererRevision": renderer_revision,
                "renderJobId": render_job_id,
                "media": after,
                **({"photoPlan": plan["photoPlan"]} if image_video else {}),
            })
            manifest["thumbnail"] = await _thumbnail_manifest(
                job_root, destination, len(manifests),
            )
            # The claim locks, decodes and fsyncs the job store: keep it
            # off the event loop, like the settled status writes around it.
            await asyncio.to_thread(
                _claim_unique_slideshow_clip, job_id, manifest, signature, attempt, runtime,
            )
            manifests.append(manifest)
            if await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime,
                    progress=int(((index + 1) / len(plans)) * 100)) is None:
                return
    except asyncio.CancelledError:
        # A cancelled runner becomes terminal; already exposed partial clips
        # retain their plan and digest reservations.
        await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime,
            status="failed",
            error="slideshow_render_cancelled",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        raise
    except Exception as error:
        await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime,
            status="failed",
            error=_exception_failure_reason(error),
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    if not _job_matches_current_master_pages(job):
        await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime,
            status="failed",
            error="master_pages_strategy_changed",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    await _settle_source_call(_update_slideshow_job, job_id, attempt, runtime,
        status="completed",
        progress=100,
        clips=manifests,
        completedAt=datetime.now(timezone.utc).isoformat(),
    )


_generation_tasks: dict[str, asyncio.Task] = {}


_truck_recovery_tasks: dict[str, asyncio.Task] = {}


_syzygy_slideshow_tasks: dict[str, asyncio.Task] = {}


def _start_dossier_generation(job_id: str) -> None:
    current = _generation_tasks.get(job_id)
    if current is not None and not current.done():
        return
    task = asyncio.create_task(
        _guarded_job_runner(_run_dossier_generation, job_id, "generation_setup_failed"),
    )
    _generation_tasks[job_id] = task
    task.add_done_callback(lambda completed: _generation_tasks.pop(job_id, None)
                           if _generation_tasks.get(job_id) is completed else None)


async def shutdown_dossier_generation() -> None:
    """Checkpoint before the event loop's undifferentiated task cancellation."""
    tasks = list(_generation_tasks.values())
    for task in tasks:
        task.cancel("generation_runtime_shutdown")
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


# Sentinel for a starter called without the attempt its caller already holds.
_ATTEMPT_UNKNOWN = object()


def _start_truck_master_recovery(job_id: str, attempt_id: Any = _ATTEMPT_UNKNOWN) -> None:
    """Launch the recovery runner.

    Job creation passes the attempt id its worker-thread transaction saved, so
    this event-loop launch never decodes the job store; other callers may omit
    it and pay the synchronous lookup.
    """
    current = _truck_recovery_tasks.get(job_id)
    if current is not None and not current.done():
        return
    if attempt_id is _ATTEMPT_UNKNOWN:
        attempt_id = _get_job_or_404(job_id).get("truckRecoveryAttemptId")
    task = asyncio.create_task(_run_truck_master_recovery(job_id, attempt_id, _GENERATION_RUNTIME_ID))
    _truck_recovery_tasks[job_id] = task
    task.add_done_callback(lambda completed: _truck_recovery_tasks.pop(job_id, None)
                           if _truck_recovery_tasks.get(job_id) is completed else None)


def _start_syzygy_slideshow(job_id: str, attempt_id: Any = _ATTEMPT_UNKNOWN) -> None:
    """Launch the slideshow runner (see `_start_truck_master_recovery`)."""
    current = _syzygy_slideshow_tasks.get(job_id)
    if current is not None and not current.done():
        return
    if attempt_id is _ATTEMPT_UNKNOWN:
        attempt_id = _get_job_or_404(job_id).get("slideshowAttemptId")
    attempt, runtime = attempt_id, _GENERATION_RUNTIME_ID
    task = asyncio.create_task(_run_syzygy_slideshow(job_id, attempt, runtime))
    _syzygy_slideshow_tasks[job_id] = task
    task.add_done_callback(
        lambda completed: _syzygy_slideshow_tasks.pop(job_id, None)
        if _syzygy_slideshow_tasks.get(job_id) is completed else None,
    )
