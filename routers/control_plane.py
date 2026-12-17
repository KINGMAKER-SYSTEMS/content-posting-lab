"""Control Plane supply discovery and source-cut execution.

This is also the entry point for mounting the area's HTTP routers.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import shutil
import sys
import threading
import weakref
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response

from routers.control_plane_recipes import (
    list_registered_recipe_bindings,
    load_registered_recipe,
    require_control_plane_bearer,
)
from routers.control_plane_roster import _current_intent_for_capabilities
from services import (
    clip_similarity,
    generation_budget,
    job_store_compaction as compaction,
    moderation_retry,
    page_source_library,
    qa_gate,
)
from services.clip_transforms import (
    apply_transforms,
    cut_transforms,
    CutTransforms,
    transforms_disabled_reason,
    transforms_enabled,
)
from services.clip_variation import cut_grade, cut_variant, varies_clips
from services.content_engine_registry import (
    job_profile_authority_matches,
    load_engine_registry,
    resolve_material_profile,
)
from services.content_format_contracts import page_niche_admits
from services.control_plane_generation import (
    dossier_clip_crop,
    dossier_clip_speed,
    dossier_filters_to_color_correction,
    filters_to_color_correction,
    GenerationRecipe,
    prompt_combination_space as prompt_combination_space,
    resolve_generation_recipe_with_reason,
    typed_recipe_spec,
)
from services.control_plane_inventory import (
    _capabilities_binding_engines,
    _capabilities_binding_has_slideshow,
    _capabilities_cache_key,
    _capabilities_cache_lookup,
    _capabilities_cache_store,
    _capabilities_single_flight,
    _CAPABILITIES_CACHE_TTL_SECONDS,
    _SOURCED_CAPABILITIES_CACHE_TTL_SECONDS,
    _capabilities_catalog_signature,
    _capabilities_job_views,
    _contracts_freshness_signature,
    _curated_used_windows,
    _dossier_source_recipe,
    _FINISHED_CLIP_FORMATS,
    _GENERATED_ENGINES,
    _generated_capability_quantity,
    _generation_related_jobs_view,
    _generic_clean_video_reserved_media,
    _photo_jobs_paused,
    _POOL_ONLY_FORMATS,
    _SLIDESHOW_ENGINES,
    _SOURCED_ENGINES,
    _slideshow_unavailable_signatures,
    _source_dna_cut_ledger,
)
from services.control_plane_job_media import (
    _cached_source_master,
    _env_flag,
    _generated_manifest,
    _generation_root,
    _job_matches_current_master_pages,
    _latest_page_cut_look,
    _latest_page_cut_transforms,
    _layer_b_probe_unreadable,
    _page_frame_cut_kwargs,
    _similarity_trial,
    _source_provenance,
    _thumbnail_manifest,
    advertise_origin,
)
from services.control_plane_job_store import (
    _exception_failure_reason,
    _GENERATION_RUNTIME_ID,
    _get_job_or_404,
    _get_job_or_404_async,
    _guarded_job_runner,
    _jobs_path,
    _JobsDecodeFailed,
    _load_jobs,
    _read_jobs_snapshot_object,
    _settle_source_call,
    _settle_source_update,
    GENERATION_ACTIVE_STATUSES,
    PAGE_ID_RE,
    RESPONSE_SCHEMA,
    SOURCE_DNA_UNAVAILABLE_STATUSES,
)
from services.control_plane_plan_reasons import (
    explain_empty_slideshow_plan,
    LIBRARY_LOAD_FAILED,
    MATERIAL_PROFILE_MISSING,
    PHOTO_JOBS_COOLDOWN,
    POOL_SUPPLIED,
    PROMPT_INVENTORY_EXHAUSTED,
    RECIPE_UNRESOLVED,
    SLIDESHOW_RUNTIME_UNAVAILABLE,
    SOURCE_IDENTITY_MISSING,
)
from services.control_plane_slideshows import (
    load_syzygy_library,
    plan_slideshows,
    resolve_slideshow_recipe,
    syzygy_runtime_available,
    SyzygyError,
    UGC_FORMAT_SLUG as UGC_FORMAT_SLUG,
)
from services.control_plane_sources import (
    canonical_source_identity,
    CAPABILITY_PLAN_SEED,
    cut_window_recipe,
    explain_empty_source_plan,
    plan_source_cuts,
    scrambler_pending_windows,
    scrambler_recent_canonical_starts,
    ScramblerPlan,
    source_cut_durations,
    source_cut_is_planned,
    source_cut_overlaps_used_frames,
    SOURCE_SPEED_DURATION_UNSUPPORTED,
    SOURCE_WINDOWS_EXHAUSTED,
    SourceRecipe,
)
from services.ffmpeg import (
    _COLOR_CORRECT_GATE,
    _probe_input_duration_seconds as probe_source_output_duration_seconds,
    delivery_encode_args,
    run_color_correct,
)
from services.generation_recovery import runner_lock, store_lock as lock_for
from services.pool_supplied_pages import is_pool_supplied
from services.scrambler import (
    apply_split_swap,
    assert_cut_renderable,
    assert_existing_jobs,
    enrich_job_reservations,
    grade_allowed_for_look,
    GRADE_DELTA_MAX,
    live_reservation_rows,
    mark_cut_rendered,
    release_job_reservations,
    release_undelivered_holds,
    reserve_job_cuts,
    scrambler_enabled,
    scrambler_gate,
    ScramblerDraw,
    ScramblerExhausted,
    ScramblerHistoryCorrupt,
    ScramblerHistoryLost,
)
from services.scrambler_originality import (
    load_originality_index as load_originality_index,
    load_originality_index_cached,
    OriginalityIndex,
    ScramblerOriginalityUnavailable,
)
from services.source_treatment import source_treatment_receipt


log = logging.getLogger("control_plane")

# One alarm per page per episode of plain-cut fallback. The warning still
# lands on every job. The ALERT (the lab's Slack/Telegram path) fires on the
# second fallback in a row, or on the first when the history file itself is
# what refused the remix. A later job that does get a remix draw clears it.
_fallback_streak: dict[str, int] = {}
_fallback_alerted: set[str] = set()
_fallback_alarm_lock = threading.Lock()


def _history_capacity_fallback(reason: object) -> bool:
    text = str(reason)
    return "scrambler_history_" in text and "exceeded" in text


def note_scrambler_fallback(page_id: str, job_id: str, reason: str) -> None:
    """Log the plain-cut fallback, and alarm once when a page keeps doing it."""
    log.warning("scrambler_fallback_plain page=%s job=%s reason=%s",
                page_id, job_id, reason)
    with _fallback_alarm_lock:
        streak = _fallback_streak.get(page_id, 0) + 1
        _fallback_streak[page_id] = streak
        if page_id in _fallback_alerted:
            return
        if not (_history_capacity_fallback(reason) or streak >= 2):
            return
        _fallback_alerted.add(page_id)
    log.error("ALERT scrambler-fallback page=%s job=%s reason=%s",
              page_id, job_id, reason)


def note_scrambler_remix_succeeded(page_id: str) -> None:
    """A remix draw ended this page's fallback episode."""
    with _fallback_alarm_lock:
        _fallback_streak.pop(page_id, None)
        _fallback_alerted.discard(page_id)


_supply_router = APIRouter()


# Pages told, once per process, that their whole library is used up.
_needs_new_footage_logged: set[str] = set()


def _log_needs_new_footage(page_id: str) -> None:
    """Say in plain words, once per page, why the page stays exhausted."""
    if page_id in _needs_new_footage_logged:
        return
    _needs_new_footage_logged.add(page_id)
    log.warning("%s page=%s: %s", SOURCE_WINDOWS_EXHAUSTED, page_id,
                page_source_library.NEEDS_NEW_FOOTAGE)

# Job constraints this Lab understands. Unknown keys and values are ignored,
# never an error. "priority": "low_runway" marks a page close to running out
# of posts; it is kept in the job's stored constraints, but the Lab starts
# every job as soon as it is created (there is no Lab-side queue to reorder),
# so ordering work by priority is the Control Plane Worker's job.
SUPPORTED_CONSTRAINTS = ("sourceWindowExclusions", "priority")
# The deployed Worker rejects any capabilities field it does not know, so
# `supportedConstraints` is advertised only once this flag is set (after the
# Worker accepts the field).
ADVERTISE_CONSTRAINTS_ENV = "CONTENT_LAB_ADVERTISE_SUPPORTED_CONSTRAINTS"
# Same rule for the zero-plan reasons: `zeroReason` on capability entries and
# the top-level `zeroPlanRecipes` list go on the wire only once this flag is
# set (after the Worker allow-lists them). The reasons are still computed and
# cached either way, and the X-RT-Zero-Reason header on 409s is unaffected.
ADVERTISE_ZERO_REASONS_ENV = "CONTENT_LAB_ADVERTISE_ZERO_REASONS"


class _ScramblerFallback(Exception):
    """A page-level reason the Scrambler cannot draw this job: plan plain cuts."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# The live Worker's capability entry allow-list
# (control-plane-worker/src/adapters/contentLabClient.js,
# CAPABILITY_ENTRY_ALLOWED_FIELDS). Every entry is projected onto it, so a new
# entry field never reaches the Worker by accident. Pinned by
# tests/fixtures/worker_capabilities_contract.json: change both together, and
# only after the Worker ships the same list.
WORKER_CAPABILITY_ENTRY_FIELDS = frozenset(
    {"recipeId", "engine", "recipeVersion", "maxQuantity", "sourceIdentities"}
)


def _zero_plan_recipe(
    publication: dict[str, Any], reason: str, detail: str | None = None,
) -> dict[str, Any]:
    """A zeroPlanRecipes row: only the fields the binding actually carries."""
    entry: dict[str, Any] = {"zeroReason": reason}
    if detail:
        entry["detail"] = detail
    for key in ("recipeId", "engine", "recipeVersion"):
        value = publication.get(key)
        if isinstance(value, str):
            entry[key] = value
    return entry


def _capabilities_response(
    entries: list[dict[str, Any]],
    zero_plan_recipes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    advertise_zero_reasons = _env_flag(ADVERTISE_ZERO_REASONS_ENV)
    allowed = (
        WORKER_CAPABILITY_ENTRY_FIELDS | {"zeroReason"}
        if advertise_zero_reasons
        else WORKER_CAPABILITY_ENTRY_FIELDS
    )
    # New dicts every time: the cached entries keep their zeroReason.
    response: dict[str, Any] = {
        "schema": RESPONSE_SCHEMA,
        "capabilities": [
            {key: value for key, value in entry.items() if key in allowed}
            for entry in entries
        ],
    }
    if advertise_zero_reasons and zero_plan_recipes:
        response["zeroPlanRecipes"] = zero_plan_recipes
    if _env_flag(ADVERTISE_CONSTRAINTS_ENV):
        response["supportedConstraints"] = list(SUPPORTED_CONSTRAINTS)
    return response


# The client caps the response at 200 entries and rejects anything larger, so
# stay well inside it rather than discovering the ceiling in production.
MAX_CAPABILITIES = 100


def _require_capabilities_bearer(authorization: str | None = Header(default=None)) -> None:
    require_control_plane_bearer(authorization)


@_supply_router.get("/v1/safety-controls", dependencies=[Depends(_require_capabilities_bearer)])
def safety_controls(response: Response) -> dict[str, Any]:
    # Auth runs before the flag and before any configuration is read.
    if os.getenv("CONTENT_LAB_SAFETY_CONTROLS_ENABLED") != "1":
        raise HTTPException(404, "Not found")
    from routers import post_renders
    from services.safety_controls import snapshot
    response.headers["Cache-Control"] = "no-store"
    return snapshot(post_renders._started_service)


def _pool_supplied_recipe_without_library(publication: dict[str, Any]) -> bool:
    """A listed pool-supplied page whose production carries no Lab library id.

    The Worker posts these pages' finished clips from its vault pool, so the
    Lab advertises the recipe at zero (replenish blocked) instead of trying to
    resolve a renderable slideshow recipe that can never bind a library.
    """
    spec = typed_recipe_spec(publication)
    if spec is None:
        return False
    production = spec.get("production")
    return (
        isinstance(production, dict)
        and production.get("sourceLibraryId") is None
    )


@_supply_router.get("/v1/capabilities", dependencies=[Depends(_require_capabilities_bearer)])
def capabilities(
    x_rt_page_id: str | None = Header(default=None),
    x_page_id: str | None = Header(default=None),
) -> dict[str, Any]:
    """Exact dossier recipes this page may run.

    The page id is required — the plane's client always sends it, and answering
    without one would let a caller enumerate every recipe in the Lab from a
    single unscoped request. The header is `X-RT-Page-Id`, which is what
    ContentLabClient#headers actually emits; `X-Page-Id` is accepted as an
    alias so this stays testable by hand with curl.

    Legacy project markers are executor inventory, not page capabilities. They
    are deliberately omitted here: advertising every shared project to every
    page is how a Coffee or POV page appears eligible for truck media. A row is
    returned only after the page's hash-bound dossier publication resolves
    through the closed Master Pages content-engine registry.
    """
    page_id = x_rt_page_id or x_page_id
    if not page_id or not PAGE_ID_RE.match(page_id):
        raise HTTPException(status_code=400, detail="X-RT-Page-Id header is required")

    current = _current_intent_for_capabilities(page_id)
    if current is None:
        return _capabilities_response([])
    master_pages, master_pages_hash = current

    try:
        jobs_snapshot = _read_jobs_snapshot_object()
    except _JobsDecodeFailed as error:
        # Fail closed: never answer from a snapshot whose signature no
        # longer matches the file (T3). The Worker already treats a 503 the
        # same as its own client timeout, so this degrades exactly like
        # today's behaviour instead of ever over-admitting maxQuantity.
        raise HTTPException(
            status_code=503, detail="job store temporarily unavailable",
        ) from error

    # Fetched before the job-store views below because they all feed the
    # cache key (see the comment above _capabilities_cache_lock): a cache
    # hit skips everything from page_jobs_view down through the whole
    # registered_bindings loop.
    registered_bindings = list_registered_recipe_bindings(
        page_id, master_pages, master_pages_hash,
    )
    try:
        profiles, registry_hash = load_engine_registry()
    except (OSError, ValueError, json.JSONDecodeError) as error:
        # Fail closed: a malformed/drifted registry must surface as a service
        # failure, not an HTTP 200 with an empty (and cacheable) capability
        # list that silently stops all replenishment. The loader already
        # rejects empty/drifted registries (content_engine_registry.py), so
        # reaching here means the commissioned bindings cannot be resolved.
        log.error("content engine registry unavailable: %s", error)
        raise HTTPException(
            status_code=503, detail="engine_registry_unavailable",
        ) from error

    # A registered slideshow binding resolves through a LIVE networked
    # fetch with no cheap pre-fetch version signal at all (see the comment
    # above _capabilities_cache_lock) — never cached, never read from
    # cache. The key is still built for it (a few stat calls) so that
    # callers asking at the same moment share one computation below.
    cacheable = not _capabilities_binding_has_slideshow(registered_bindings)
    cache_ttl = (
        None if not cacheable
        else _SOURCED_CAPABILITIES_CACHE_TTL_SECONDS
        if any(publication.get("engine") in _SOURCED_ENGINES
               for _, publication in registered_bindings)
        else _CAPABILITIES_CACHE_TTL_SECONDS
    )
    contracts_signature = _contracts_freshness_signature()
    catalog_signature = _capabilities_catalog_signature(registered_bindings)
    binding_engines = _capabilities_binding_engines(registered_bindings)
    cache_key = _capabilities_cache_key(
        page_id, jobs_snapshot.generation, master_pages_hash, registry_hash,
        contracts_signature, registered_bindings, binding_engines,
        catalog_signature,
    )
    if cacheable:
        cached_entries = _capabilities_cache_lookup(cache_key)
        if cached_entries is not None:
            return _capabilities_response(list(cached_entries[0]), cached_entries[1])

    # The Lab is one process (main.py). Every capabilities request runs in a
    # worker thread and the planning below is pure-Python CPU, so concurrent
    # identical requests (the Worker retrying after its own client timeout)
    # each held the GIL and starved the async /api/health. Callers with the
    # same key now wait on ONE computation; a different page, or any changed
    # input, is a different key and never shares a result.
    entries, zero_plan_recipes = _capabilities_single_flight(
        cache_key,
        lambda: _capabilities_entries(
            page_id, master_pages, jobs_snapshot, registered_bindings, profiles,
        ),
        ttl=cache_ttl,
    )
    return _capabilities_response(list(entries), zero_plan_recipes)


def _capabilities_entries(
    page_id: str,
    master_pages: dict[str, Any],
    jobs_snapshot: Any,
    registered_bindings: list[tuple[str, dict[str, Any]]],
    profiles: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The uncached capability computation for one page (entries, zero plans)."""
    entries: list[dict[str, Any]] = []
    zero_plan_recipes: list[dict[str, Any]] = []
    # capabilities() for one page only ever needs that page's own jobs, plus
    # (for the two async source-recipe kinds below) the jobs of the specific
    # sourceKinds those checks scope by. Slicing through the snapshot's
    # indices here means every helper below touches only its relevant slice
    # of the store instead of a full scan (C3) — none of their own bodies
    # change, since each already re-checks pageId/sourceKind/status itself,
    # so a narrower input can only ever produce the identical result.
    # All three views are O(page) / O(1): they union existing index buckets,
    # never copy or scan the whole store.
    #
    # generation_related_jobs_view used to be `by_source_kind["generated"] |
    # by_source_kind["truck_master_recovery"]` — store-wide over the
    # dominant, ever-growing "generated" kind, and the actual C3 violation a
    # Tides review caught (PR #185): the perf test's bindings=[] patch meant
    # nothing ever measured it. `_generated_unavailable_prompts` and the
    # second (candidate) loop of `_truck_master_candidates` both already
    # require pageId == page_id, so this page's own jobs are exactly the
    # "generated" jobs either function can ever match — `by_page[page_id]`
    # is the equivalent, page-scoped replacement. Only
    # `_truck_master_candidates`'s FIRST loop (the cross-page
    # truck_master_recovery reservation set) genuinely needs every page's
    # jobs of that one kind, so that bucket alone stays store-wide.
    page_jobs_view, dossier_source_dna_view = _capabilities_job_views(jobs_snapshot, page_id)
    try:
        archive_index = compaction.read_archive_index(page_jobs_view)
    except compaction.ArchiveIndexUnreadable as error:
        # Fail closed like a torn snapshot: unknown archive history must
        # never advertise maxQuantity for any page.
        raise HTTPException(
            status_code=503, detail="job store temporarily unavailable",
        ) from error
    generation_related_jobs_view: dict[str, Any] | None = None
    completed_import_identities = sorted({
        identity
        for job in page_jobs_view["jobs"].values()
        if isinstance(job, dict)
        and job.get("sourceKind") == "page_source_import"
        and job.get("status") == "completed"
        for identity in [canonical_source_identity(job.get("sourceUrl"))]
        if identity is not None
    } | set((archive_index.get("sourceIdentities") or {}).get(page_id) or []))
    # registered_bindings and profiles were already fetched above (they
    # feed the cache key). A page-bound intent is itself enough to expose
    # the commissioned format route before its first dossier publication.
    # The publication list below remains authoritative for versions already
    # registered; this bootstrap entry lets a new page reach the Dossier
    # editor instead of becoming an empty-capability dead end.
    intent_niche = master_pages.get("contentNiche")
    intent_engine = master_pages.get("contentEngine")
    bootstrap = next((profile for profile in profiles.values()
                      if page_niche_admits(profile.content_niche, intent_niche, intent_engine)
                      and profile.content_engine == intent_engine
                      and profile.execution_status == "commissioned"), None)
    if bootstrap is not None and not registered_bindings:
        # Keep the discovery row for the Dossier editor. The vault supplies
        # finished clips for these listed pages from their first publication.
        bootstrap_pool_supplied = bootstrap.format_slug in _POOL_ONLY_FORMATS or (
            is_pool_supplied(page_id) and (
                bootstrap.content_engine in _SLIDESHOW_ENGINES
                or bootstrap.format_slug in _FINISHED_CLIP_FORMATS
            )
        )
        entries.append({
            "recipeId": f"{bootstrap.format_slug}:master",
            "engine": bootstrap.content_engine,
            "recipeVersion": bootstrap.format_contract_version,
            "maxQuantity": 0 if bootstrap_pool_supplied else bootstrap.max_quantity,
            **({"zeroReason": POOL_SUPPLIED} if bootstrap_pool_supplied else {}),
            **({"sourceIdentities": completed_import_identities}
               if bootstrap.content_engine in _SOURCED_ENGINES and completed_import_identities
               else {}),
        })
    # Sourced-video capacity is consumable inventory, not a static executor
    # ceiling. Load the durable job store lazily and only once for this request
    # so every sourced capability advertises the number of unique windows that
    # can actually be reserved right now. Without this, a 10-per-job executor
    # can advertise 10 after six of a ten-window master have already crossed the
    # API boundary; Control Plane then asks for six and the exact-quantity job
    # contract rejects the whole refill even though four safe windows remain.
    # The store was loaded above so completed page-source imports can contribute
    # their canonical identities to both bootstrap and registered capabilities.
    # A dossier version is executable only when its server-owned base prompt
    # family, exact provider model, runtime credential, and typed treatment are
    # all available. Registration alone never becomes a capability.
    # One page intent per request. Equal frozen material profiles resolve to
    # the same library, but each recipe still plans against its own reservations.
    libraries_by_profile = {}
    for _, publication in registered_bindings:
        publication_engine = publication.get("engine")
        # A listed pool-supplied page with no Lab library id still advertises
        # its registered recipe, but at zero: the Worker supplies the finished
        # clips from its vault pool, so the Lab never renders it. This holds
        # for sourced_video too: a listed page whose finished cuts are made
        # outside the Lab (Good Boy Drop Line POV) has no master, so its
        # no-library policy must never reach the source-recipe planner.
        # A pool-only format is zero on every page, before any resolver runs.
        pool_supplied_zero = (
            str(publication.get("recipeId")).removesuffix(":master") in _POOL_ONLY_FORMATS
            or (
                (publication_engine in _SLIDESHOW_ENGINES
                 or publication_engine in _SOURCED_ENGINES)
                and is_pool_supplied(page_id)
                and _pool_supplied_recipe_without_library(publication)
            )
        )
        if pool_supplied_zero:
            generation_recipe = None
            generation_unavailable_reason = None
            source_refusal_reasons: list[str] = []
            source_recipe = None
            slideshow_recipe = None
        else:
            if publication_engine in _GENERATED_ENGINES:
                generation_recipe, generation_unavailable_reason = (
                    resolve_generation_recipe_with_reason(publication)
                )
            else:
                generation_recipe = None
                generation_unavailable_reason = None
            source_refusal_reasons: list[str] = []
            source_recipe = (
                _dossier_source_recipe(publication, source_refusal_reasons)
                if publication_engine in _SOURCED_ENGINES
                else None
            )
            slideshow_recipe = (
                resolve_slideshow_recipe(publication)
                if publication_engine in _SLIDESHOW_ENGINES
                else None
            )
        if (
            not pool_supplied_zero
            and generation_recipe is None
            and source_recipe is None
            and slideshow_recipe is None
        ):
            if source_refusal_reasons:
                unresolved_reason = source_refusal_reasons[0]
                unresolved_detail = None
            elif publication_engine in _SLIDESHOW_ENGINES and not syzygy_runtime_available():
                unresolved_reason = SLIDESHOW_RUNTIME_UNAVAILABLE
                unresolved_detail = None
            elif publication_engine in _SLIDESHOW_ENGINES:
                recipe_spec = typed_recipe_spec(publication)
                unresolved_reason = (
                    MATERIAL_PROFILE_MISSING
                    if recipe_spec is not None
                    and resolve_material_profile(publication, recipe_spec) is None
                    else RECIPE_UNRESOLVED
                )
                unresolved_detail = None
            else:
                unresolved_reason = RECIPE_UNRESOLVED
                unresolved_detail = generation_unavailable_reason
            zero_plan_recipes.append(
                _zero_plan_recipe(publication, unresolved_reason, unresolved_detail)
            )
            continue
        photo_jobs_paused = False
        if pool_supplied_zero:
            max_quantity = 0
        elif slideshow_recipe is not None:
            slideshow_recipe_profile = resolve_material_profile(
                publication, slideshow_recipe.recipe_spec,
            )
            if slideshow_recipe_profile is None:
                zero_plan_recipes.append(
                    _zero_plan_recipe(publication, MATERIAL_PROFILE_MISSING)
                )
                continue
            try:
                if slideshow_recipe_profile not in libraries_by_profile:
                    libraries_by_profile[slideshow_recipe_profile] = load_syzygy_library(
                        slideshow_recipe_profile, master_pages,
                    )
                library = libraries_by_profile[slideshow_recipe_profile]
            except (SyzygyError, AttributeError):
                zero_plan_recipes.append(
                    _zero_plan_recipe(publication, LIBRARY_LOAD_FAILED)
                )
                continue
            try:
                unavailable = _slideshow_unavailable_signatures(
                    page_jobs_view, slideshow_recipe, page_id,
                )
            except ValueError as error:
                raise HTTPException(status_code=503, detail="photo reservation history unavailable") from error
            reserved_keys, opaque_media = _generic_clean_video_reserved_media(
                page_jobs_view, slideshow_recipe, page_id,
            )
            used_windows = _curated_used_windows(page_jobs_view, slideshow_recipe, page_id)
            max_quantity = len(plan_slideshows(
                slideshow_recipe, library, slideshow_recipe.max_quantity,
                unavailable,
                f"capability:{page_id}:{slideshow_recipe.executor_version}",
                reserved_media_keys=reserved_keys,
                opaque_reserved_media=opaque_media,
                used_windows=used_windows,
            ))
            if _photo_jobs_paused(page_jobs_view, slideshow_recipe, page_id):
                max_quantity = 0
                photo_jobs_paused = True
        elif source_recipe is not None:
            unavailable_slots, cut_history = _source_dna_cut_ledger(
                dossier_source_dna_view, source_recipe, publication["recipeVersion"],
            )
            # 0 means no never-cut window is left (explain_empty_source_plan
            # names why at job creation). Other pages' reservations arrive
            # only with a job, so this count does not subtract them.
            max_quantity = len(plan_source_cuts(
                source_recipe, source_recipe.max_quantity, unavailable_slots,
                history=cut_history,
                shadow_page_id=page_id,
            ))
            if max_quantity == 0:
                # The bound masters are used up (#407 part 7): the page's own
                # library (services/page_source_library.py) may still hold
                # unused spans. Evidence of posted footage comes from every
                # job of the page (page_jobs_view, any kind), the ledger is
                # re-read for the wider master set, so every earlier cut on
                # those masters stays reserved.
                pooled = page_source_library.library_recipe(
                    source_recipe, page_jobs_view, cut_rows_store=dossier_source_dna_view,
                )
                if pooled is not None:
                    source_recipe = pooled
                    unavailable_slots, cut_history = _source_dna_cut_ledger(
                        dossier_source_dna_view, pooled, publication["recipeVersion"],
                    )
                    max_quantity = len(plan_source_cuts(
                        pooled, pooled.max_quantity, unavailable_slots,
                        history=cut_history,
                        shadow_page_id=page_id,
                    ))
        else:
            if generation_related_jobs_view is None:
                generation_related_jobs_view = _generation_related_jobs_view(
                    jobs_snapshot, page_jobs_view, page_id,
                )
            max_quantity = _generated_capability_quantity(
                generation_related_jobs_view, generation_recipe, page_id, master_pages,
            )
        source_identities = None
        if source_recipe is not None:
            identities = [canonical_source_identity(master.provenance.get("sourceUrl")) for master in source_recipe.masters]
            identities.extend(completed_import_identities)
            if not identities or any(identity is None for identity in identities):
                zero_plan_recipes.append(
                    _zero_plan_recipe(publication, SOURCE_IDENTITY_MISSING)
                )
                continue
            source_identities = sorted(set(identities))
        zero_reason = None
        if max_quantity == 0:
            if pool_supplied_zero:
                zero_reason = POOL_SUPPLIED
            elif photo_jobs_paused:
                zero_reason = PHOTO_JOBS_COOLDOWN
            elif slideshow_recipe is not None:
                zero_reason = explain_empty_slideshow_plan(
                    slideshow_recipe, library, slideshow_recipe.max_quantity, unavailable,
                    used_windows=used_windows,
                )
            elif source_recipe is not None:
                zero_reason = explain_empty_source_plan(source_recipe, unavailable_slots, None)
                if zero_reason == SOURCE_WINDOWS_EXHAUSTED:
                    _log_needs_new_footage(page_id)
            else:
                zero_reason = PROMPT_INVENTORY_EXHAUSTED
        registered_entry = {
            **({"sourceIdentities": source_identities} if source_identities is not None else {}),
            **({"zeroReason": zero_reason} if zero_reason is not None else {}),
            "recipeId": publication["recipeId"],
            "engine": publication["engine"],
            "recipeVersion": publication["recipeVersion"],
            "maxQuantity": max_quantity,
        }
        if not any(entry["recipeId"] == registered_entry["recipeId"]
                   and entry["engine"] == registered_entry["engine"]
                   and entry["recipeVersion"] == registered_entry["recipeVersion"]
                   for entry in entries):
            entries.append(registered_entry)
        if len(entries) >= MAX_CAPABILITIES:
            break

    return entries, zero_plan_recipes


# Registry reads must not queue behind network-heavy capability/catalog work
# in Starlette's shared synchronous endpoint pool. Keep disk IO off the loop.


def generation_budget_status() -> dict[str, Any]:
    """Read-only current daily generation-budget totals for internal use."""
    return generation_budget.summary_at(_jobs_path())


def _admit_paid_generation(
    generation_recipe: GenerationRecipe, provider_options: dict[str, Any],
) -> None:
    if not generation_budget.is_local_provider(generation_recipe.engine):
        try:
            catalog_cost = generation_budget.charged_cost_per_gen(
                generation_recipe.provider_config.get("cost_per_gen_usd")
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=500, detail=f"generation_pricing_unavailable: {exc}"
            ) from exc
        # Cheap admission gate (the per-submission debit remains the real
        # cap): refuse BEFORE creating any job row when the day's metered
        # spend already leaves no room for the job's FIRST billable
        # submission. One clock sample feeds the admission decision, body
        # `resets_at` and `Retry-After` header. No job
        # row, no ghost state on refusal.
        first_call_cost = moderation_retry.attempt_cost_usd(
            generation_recipe.provider_model,
            int(provider_options.get("duration", 6)),
            resolution=str(provider_options.get("resolution", "1080p")),
            parameters=provider_options,
        )
        if first_call_cost is None:
            first_call_cost = catalog_cost
        now = datetime.now(timezone.utc)
        if not generation_budget.can_reserve_at(_jobs_path(), first_call_cost, now=now):
            resets_at = generation_budget.next_reset_iso(now)
            raise HTTPException(
                status_code=429,
                detail={
                    "error": "generation_daily_budget_reached",
                    "resets_at": resets_at,
                },
                headers={
                    "Retry-After": str(generation_budget.retry_after_seconds(now)),
                },
            )


async def _debit_paid_submission(attempt_cost: float, debit_id: str) -> bool:
    return await asyncio.to_thread(
        generation_budget.debit_generation_spend_at,
        generation_budget.jobs_store_path(), attempt_cost, debit_id,
    )


def _plan_dossier_source_job(
    store: dict[str, Any],
    source_recipe: SourceRecipe,
    publication: dict[str, Any],
    common: dict[str, Any],
    excluded_windows: list[tuple[str, str | None, int, int]],
    preloaded_originality: OriginalityIndex | ScramblerOriginalityUnavailable | None,
) -> tuple[dict[str, Any], list[ScramblerDraw] | None]:
    """Plan and reserve source windows while the caller holds the jobs lock."""
    page_id = common["pageId"]
    job_id = common["jobId"]
    idempotency_key = common["idempotencyKey"]
    quantity = common["quantityRequested"]
    recipe_version = common["recipeVersion"]
    if source_recipe.format_slug == "pov-club" and not source_cut_durations(source_recipe):
        raise HTTPException(
            status_code=409,
            detail=SOURCE_SPEED_DURATION_UNSUPPORTED,
        )
    served_slots, cut_history = _source_dna_cut_ledger(
        store, source_recipe, publication["recipeVersion"],
    )
    # The recipe as bound; a library pass below may widen the masters.
    bound_source_recipe = source_recipe
    # A per-job seed varies the time frames each run cuts; it is
    # recorded so the plan is reproducible. Capability counted with
    # the capability seed, so fall back to it rather than refuse a
    # quantity that seed can still fill.
    cut_plan_seed = hashlib.sha256(
        f"{idempotency_key}\0{job_id}".encode(),
    ).hexdigest()[:16]
    # The Scrambler (services/scrambler.py) is default OFF: only an
    # enabled AND allow-listed AND not-denied page reserves per-cut
    # draws here. Every OFF page plans exactly as before,
    # byte-identically. ON reserves the FULL origin span (offset +
    # length x effective speed) BEFORE the window is chosen - a 7.5 s
    # output at 1.3x reserves 9.75 s - then hands the planner one
    # drawn span per cut (draw-before-plan). Footage eligibility is
    # the material contract (this whole branch IS a resolved
    # source_library/source_dna_recut recipe): no account or
    # storage-prefix exclusion exists - the BTL v2 library under a
    # tt-warner- storage scope is Eric-approved sourced footage and is
    # scrambled like any other source library.
    scrambler_draws = None
    scrambler_skip_reason = None
    per_job_plan_seed = cut_plan_seed
    originality_index = None
    page_handles: frozenset[str] = frozenset()
    _gate_on, _gate_reason = scrambler_gate(page_id)
    if _gate_reason == "scrambler_worker_source_window_compat_required":
        # Operator turned the switches on without acknowledging the
        # Worker source-window release dependency. Refuse LOUDLY: a
        # silent legacy fallback would hide the misconfiguration and
        # the reserved spans could never deliver. Never falsify cut
        # bounds to fit the Worker's current 5-10 s origin-span
        # admission (proved in ../worker-admission-proof).
        raise HTTPException(
            status_code=409,
            detail=("scrambler_unavailable: "
                    "scrambler_worker_source_window_compat_required"),
        )
    if _gate_on:
        try:
            master_pages = source_recipe.recipe_spec.get("masterPages")
            handle = master_pages.get("handle") if isinstance(master_pages, dict) else None
            if not isinstance(handle, str) or not handle.strip():
                # Ownership mapping is required: without the page's real
                # handle the usage ledger cannot tell this page's own
                # shows from another page's, and unknown ownership
                # refuses ON.
                raise _ScramblerFallback("scrambler_unavailable: scrambler_page_handle_missing")
            page_handles = frozenset({handle})
            look_filters = {}
            render_treatment = source_recipe.recipe_spec.get("renderTreatment")
            if isinstance(render_treatment, dict):
                filters = render_treatment.get("filters")
                if isinstance(filters, dict):
                    look_filters = filters
            # Real-ledger show limits, ON only: the authoritative
            # usage/origins/retired feed is REQUIRED (unset raises and
            # fails this job closed); the OFF path never reads it.
            # Loading BEFORE the reserve means a feed failure can never
            # leak a just-committed reservation.
            try:
                if preloaded_originality is None:
                    # Switch flipped ON after the preload: load here.
                    preloaded_originality = load_originality_index_cached()
                if isinstance(preloaded_originality, BaseException):
                    raise preloaded_originality
                originality_index = preloaded_originality
                assert_existing_jobs(
                    (old_id for old_id, old_job in store["jobs"].items()
                     if any(isinstance(cut, dict) and "scrambler" in cut
                            for cut in old_job.get("sourceCuts", ()))),
                    prune_released=True,
                )
                # The jobs lock serializes every enqueue. A RESERVED
                # operation absent from the durable job store never became
                # executable (e.g. crash between reserve and save).
                orphaned = {(row["pageId"], row["jobId"])
                            for row in live_reservation_rows()
                            if row["jobId"] not in store["jobs"]
                            and row["state"] == "reserved"}
                for orphan_page, orphan_job in orphaned:
                    release_job_reservations(orphan_page, orphan_job,
                                             reason="uncommitted_enqueue_recovered")
                # Rendered cuts whose job failed never deliver: release
                # their origin-window holds after the grace period.
                release_undelivered_holds(
                    lambda held: (store["jobs"].get(held) or {}).get("status"))
                pending_windows = scrambler_pending_windows(originality_index, job_id)
                prior_canonical_starts = scrambler_recent_canonical_starts(
                    originality_index, page_id, job_id)
            except (ScramblerOriginalityUnavailable, ScramblerHistoryCorrupt,
                    ScramblerHistoryLost) as error:
                raise _ScramblerFallback(f"scrambler_unavailable: {error}")
            try:
                scrambler_draws = reserve_job_cuts(
                    page_id, job_id, quantity,
                    grade_allowed=grade_allowed_for_look(look_filters.get("brightness")),
                )
            except ScramblerExhausted:
                raise _ScramblerFallback("scrambler_combo_space_exhausted")
            except (
                ScramblerHistoryCorrupt, ScramblerHistoryLost,
                ScramblerOriginalityUnavailable, ValueError,
            ) as error:
                raise _ScramblerFallback(f"scrambler_unavailable: {error}")
        except _ScramblerFallback as fallback:
            # Never refuse a post because the remix cannot run on this
            # page right now (Eric 11-22, control-plane NORTH-STAR.md:
            # every page posts on time). Nothing was reserved yet at
            # this stage, so the job simply plans as a plain cut.
            scrambler_skip_reason = fallback.reason
            scrambler_draws = None
    if scrambler_draws is not None:
        scrambler_plan = ScramblerPlan(
            page_id=page_id,
            spans=tuple(draw.span_ms() for draw in scrambler_draws),
            originality=originality_index,
            page_handles=page_handles,
            pending_windows=pending_windows,
            prior_canonical_starts=prior_canonical_starts,
        )
        try:
            cuts = plan_source_cuts(
                source_recipe, quantity, served_slots, excluded_windows,
                seed=cut_plan_seed, history=cut_history,
                scrambler=scrambler_plan,
            )
            if len(cuts) != quantity:
                cut_plan_seed = CAPABILITY_PLAN_SEED
                cuts = plan_source_cuts(
                    source_recipe, quantity, served_slots, excluded_windows,
                    seed=cut_plan_seed, history=cut_history,
                    scrambler=scrambler_plan,
                )
        except BaseException as error:
            # A planner refusal (e.g. retired master) after a
            # committed reserve must not orphan the reservations.
            release_job_reservations(page_id, job_id, reason="source_plan_failed")
            if not isinstance(error, (ScramblerOriginalityUnavailable,
                                      ScramblerHistoryCorrupt, ScramblerHistoryLost)):
                raise
            scrambler_skip_reason = f"scrambler_unavailable: {error}"
            scrambler_draws = None
        if scrambler_draws is not None and len(cuts) != quantity:
            # The drawn spans cannot be planned on this library:
            # release the reservations (named) and plan plain cuts.
            release_job_reservations(page_id, job_id, reason="source_plan_short")
            scrambler_skip_reason = "scrambler_source_windows_unavailable"
            scrambler_draws = None
    if scrambler_skip_reason is not None:
        # One named line per job, so a page that keeps posting plain
        # is visible (and its cause fixable) without refusing a post.
        # A repeat, or a history-file capacity refusal, also alarms once.
        note_scrambler_fallback(page_id, job_id, scrambler_skip_reason)
        cut_plan_seed = per_job_plan_seed
    elif scrambler_draws is not None:
        note_scrambler_remix_succeeded(page_id)
    if scrambler_draws is None:
        job_plan_seed = cut_plan_seed
        cuts = plan_source_cuts(
            source_recipe, quantity, served_slots, excluded_windows,
            seed=cut_plan_seed, history=cut_history,
            shadow_page_id=page_id, shadow_job_id=job_id,
        )
        if len(cuts) != quantity:
            cut_plan_seed = CAPABILITY_PLAN_SEED
            cuts = plan_source_cuts(
                source_recipe, quantity, served_slots, excluded_windows,
                seed=cut_plan_seed, history=cut_history,
                shadow_page_id=page_id, shadow_job_id=job_id,
            )
        if not cuts:
            # The bound masters are used up (#407 part 7): plan again
            # on the page's own library, with the ledger re-read for
            # the wider master set (services/page_source_library.py).
            pooled = page_source_library.library_recipe(source_recipe, store)
            if pooled is not None:
                source_recipe = pooled
                served_slots, cut_history = _source_dna_cut_ledger(
                    store, pooled, publication["recipeVersion"],
                )
                cut_plan_seed = job_plan_seed
                cuts = plan_source_cuts(
                    pooled, quantity, served_slots, excluded_windows,
                    seed=cut_plan_seed, history=cut_history,
                    shadow_page_id=page_id, shadow_job_id=job_id,
                )
                if len(cuts) != quantity:
                    cut_plan_seed = CAPABILITY_PLAN_SEED
                    cuts = plan_source_cuts(
                        pooled, quantity, served_slots, excluded_windows,
                        seed=cut_plan_seed, history=cut_history,
                        shadow_page_id=page_id, shadow_job_id=job_id,
                    )
    if not cuts:
        # source_master_too_short, source_windows_exhausted (every
        # window already cut: the page needs new footage) or
        # source_windows_reserved_by_other_pages. The same code rides
        # the X-RT-Zero-Reason header for a future Worker reader.
        reason = (
            "scrambler_source_windows_unavailable" if scrambler_draws is not None
            else explain_empty_source_plan(
                source_recipe, served_slots, excluded_windows)
        )
        response_headers = {"X-RT-Zero-Reason": reason}
        if reason == SOURCE_WINDOWS_EXHAUSTED:
            # Every span of every library source is used too: say so
            # in plain words beside the unchanged code.
            _log_needs_new_footage(page_id)
            response_headers[page_source_library.ZERO_REASON_HELP_HEADER] = (
                page_source_library.NEEDS_NEW_FOOTAGE
            )
        raise HTTPException(
            status_code=409,
            detail=reason,
            headers=response_headers,
        )
    library_masters = page_source_library.library_masters_used(
        bound_source_recipe, source_recipe, cuts, store,
    )
    if len(cuts) != quantity:
        raise HTTPException(status_code=409, detail="insufficient_inventory")
    job_root = (
        _generation_root() / page_id / recipe_version / job_id
    ).resolve()
    try:
        job_root.mkdir(parents=True, exist_ok=False, mode=0o700)
    except BaseException:
        if scrambler_draws is not None:
            release_job_reservations(page_id, job_id, reason="job_root_unavailable")
        raise
    if scrambler_draws is not None:
        # The Lab-private draw record rides the job's own cut entry
        # (never a receipt, wire or identity-hash field); the executor
        # keys off its presence, so a restart or a switch change never
        # redraws a committed job.
        try:
            enriched_rows = []
            for index, cut in enumerate(cuts):
                # KG-A: the ledger row stores the CANONICAL upstream
                # origin window (same private API the planner judged
                # the candidate with), not the descriptor's public
                # source offset. The descriptor is never rewritten.
                _kind, _oid, origin_start, origin_end = (
                    originality_index.canonical_origin_window(
                        cut.master.sha256,
                        cut.start_ms + scrambler_draws[index].offset_ms,
                        scrambler_draws[index].window_ms(),
                    )
                )
                enriched_rows.append({
                    "cutIndex": index,
                    "masterSha256": cut.master.sha256,
                    "masterSourceId": cut.master.source_id,
                    "libraryStartMs": cut.start_ms,
                    "originKind": _kind,
                    "originId": _oid,
                    "originStartMs": origin_start,
                    "originEndMs": origin_end,
                })
            enrich_job_reservations(page_id, job_id, enriched_rows)
        except BaseException as error:
            # Any enrich failure (corrupt ledger, mapping gap, I/O,
            # unexpected value) releases: the reservations must not
            # outlive the enqueue that created them.
            release_job_reservations(page_id, job_id, reason="enrich_failed")
            if isinstance(error, (ScramblerHistoryCorrupt, ScramblerHistoryLost,
                                  ScramblerOriginalityUnavailable)):
                raise HTTPException(
                    status_code=409,
                    detail=f"scrambler_unavailable: {error}",
                )
            raise
    job = {
        **common,
        "sourceKind": "dossier_source_dna",
        "sourceClaimVersion": 1,
        "status": "queued",
        "progress": 0,
        "clips": [],
        "artifactRoot": str(job_root),
        "sourceCuts": [{
            "slotId": cut.slot_id,
            "masterSha256": cut.master.sha256,
            "libraryStartMs": cut.start_ms,
            "startMs": cut.start_ms,
            "durationMs": cut.duration_ms,
            **({
                "scrambler": {
                    **scrambler_draws[index].manifest(),
                    "cutIndex": index,
                    "slotId": f"{job_id}#cut-{index}",
                },
            } if scrambler_draws is not None else {}),
        } for index, cut in enumerate(cuts)],
        "cutPlanSeed": cut_plan_seed,
        "sourceLibraryId": source_recipe.source_library_id,
        "sourceLibraryHash": source_recipe.source_library_hash,
        "engineRegistryHash": source_recipe.engine_registry_hash,
        "engineProfileHash": source_recipe.engine_profile_hash,
        "formatContractVersion": source_recipe.format_contract_version,
        "executorVersion": source_recipe.executor_version,
        "materialSource": source_recipe.material_source,
        "assetType": source_recipe.asset_type,
        "dossierRevision": publication["dossierRevision"],
        "recipeSpecHash": publication["recipeSpecHash"],
        "runtimeId": _GENERATION_RUNTIME_ID,
        # Library masters this job cuts (whole manifest rows), so the
        # executor rebuilds exactly what was planned. Absent for a
        # job cut from the bound library alone.
        **({page_source_library.JOB_LIBRARY_MASTERS_KEY: library_masters}
           if library_masters else {}),
    }
    return job, scrambler_draws


class _ScramblerCutRefused(RuntimeError):
    """One Scrambler cut failed a per-cut check; skip it, keep the others."""


async def _skip_refused_scrambler_cut(job: dict, job_id: str, record: dict,
                                      error: BaseException, refused: list) -> None:
    """Release the refused cut's own reservation and remember why (logged only)."""
    reason = str(error)[:200] or type(error).__name__
    log.warning("scrambler_cut_refused page=%s job=%s cut=%s reason=%s",
                job["pageId"], job_id, record.get("cutIndex"), reason)
    await _settle_source_call(release_job_reservations, job["pageId"], job_id,
                            reason="cut_refused:" + reason,
                            cut_index=int(record["cutIndex"]))
    refused.append(reason)


def _legacy_source_cut_freshness_refusal(job_id, recipe, master, start_ms, duration_ms):
    """Recheck queued legacy cuts against durable local-master reservations.

    Current job owns its own already-stored reservation. Other queued/running,
    completed and archived cuts still block the entire used interval. Enqueue
    uses the same lock and sees this job's reservation, so a fresh plan cannot
    race this check by allocating the same local-master seconds.
    """
    with lock_for(_jobs_path()):
        store = _load_jobs()
        if job_id not in store["jobs"]:
            raise RuntimeError("source_freshness_history_unknown")
        other_store = {**store, "jobs": {
            key: value for key, value in store["jobs"].items() if key != job_id
        }}
        # Lost bounds for this exact master cannot be treated as unused.
        # Keep this refusal candidate-specific so unrelated master siblings
        # can still deliver. The archive uses the same compact cut fields.
        prior_cuts = [
            cut for prior in other_store["jobs"].values()
            if isinstance(prior, dict)
            and prior.get("sourceKind") == "dossier_source_dna"
            and prior.get("status") in SOURCE_DNA_UNAVAILABLE_STATUSES
            for cut in prior.get("sourceCuts", []) if isinstance(cut, dict)
        ]
        prior_cuts.extend(compaction.read_archive_index(other_store).get("sourceDnaCuts", []))
        for cut in prior_cuts:
            if not isinstance(cut, dict) or cut.get("masterSha256") != master.sha256:
                continue
            prior_start, prior_duration = cut.get("startMs"), cut.get("durationMs")
            if (type(prior_start) is not int or type(prior_duration) is not int
                    or prior_start < 0 or prior_duration <= 0
                    or prior_start + prior_duration > master.duration_ms):
                return "source_freshness_history_unknown"
        slots, _history = _source_dna_cut_ledger(other_store, recipe, "")
        return ("source_fresh_cut_needed" if source_cut_overlaps_used_frames(
            recipe, slots, master, start_ms, duration_ms) else None)


_scrambler_page_gates = weakref.WeakValueDictionary()


async def _run_dossier_source(job_id: str) -> None:
    """Hold the source job claim until its reserved cuts are terminal."""
    await _get_job_or_404_async(job_id)  # Validate before deriving a lock filename.
    with runner_lock(_jobs_path(), job_id) as acquired:
        if not acquired:
            return
        job = await _get_job_or_404_async(job_id)
        if job.get("status") not in GENERATION_ACTIVE_STATUSES:
            return
        await _run_owned_dossier_source(job_id)


@asynccontextmanager
async def _scrambler_source_cleanup(job_id: str, job: dict):
    """Finish durable side effects before the caller releases its claims."""
    try:
        yield
    except BaseException as error:
        try:
            await _settle_source_call(release_job_reservations, job["pageId"], job_id,
                                    reason="execution_setup_failed")
        finally:
            # A second cancellation can arrive while release drains. Persist
            # the terminal state before any acquired claim is allowed to drop.
            await _settle_source_update(
                job_id, status="failed",
                error=("generation_cancelled" if isinstance(error, asyncio.CancelledError)
                       else str(error)[:300]),
                completedAt=datetime.now(timezone.utc).isoformat())
        if isinstance(error, asyncio.CancelledError):
            raise
    finally:
        # Rendered rows are immutable; only unrendered commitments release.
        await _settle_source_call(release_job_reservations, job["pageId"], job_id,
                                reason="execution_finished")


async def _run_owned_dossier_source(job_id: str) -> None:
    """Hold acquired page ownership through execution AND settled cleanup."""
    job = await _get_job_or_404_async(job_id)
    scramble = any(isinstance(cut, dict) and isinstance(cut.get("scrambler"), dict)
                   for cut in job.get("sourceCuts", ()) or ())
    if not scramble:
        return await _run_dossier_source_inner(job_id)
    entered_page = False
    try:
        # One ON execution per page, across tasks and processes. Waiting is
        # cooperative; no jobs-store or ledger lock spans an await.
        gate = _scrambler_page_gates.setdefault(job["pageId"], asyncio.Lock())
        async with gate:
            lock_id = "scrambler-page-" + hashlib.sha256(job["pageId"].encode()).hexdigest()
            while True:
                with runner_lock(_jobs_path(), lock_id) as acquired:
                    if acquired:
                        entered_page = True
                        async with _scrambler_source_cleanup(job_id, job):
                            await _run_dossier_source_inner(job_id)
                        return
                await asyncio.sleep(0.25)
    except BaseException:
        if entered_page:
            # The inner context already drained cleanup under the page claim.
            raise
        # A cancelled waiter never entered the page's render lane. Terminalize
        # and release only its own queued draws under the outer job claim.
        async with _scrambler_source_cleanup(job_id, job):
            raise


async def _run_dossier_source_inner(job_id: str) -> None:
    """Cut unique windows from one page's immutable source DNA."""
    job = await _get_job_or_404_async(job_id)
    if not _job_matches_current_master_pages(job):
        await _settle_source_update(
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
    recipe = await _settle_source_call(_dossier_source_recipe, publication)
    if (
        recipe is None
        or job.get("sourceLibraryId") != recipe.source_library_id
        or job.get("sourceLibraryHash") != recipe.source_library_hash
        or not job_profile_authority_matches(job, recipe.engine_profile_hash, {
            "engine": recipe.engine,
            "sourceLibraryId": recipe.source_library_id,
            "sourceLibraryHash": recipe.source_library_hash,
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
        await _settle_source_update(
            job_id,
            status="failed",
            error="source_recipe_executor_unavailable",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return

    # A job planned on the page's library (#407 part 7) carries the whole
    # rows of the library masters it cuts; execution rebuilds exactly those
    # beside the bound masters. The bound library id and hash were checked
    # above unchanged. A broken record rebuilds nothing, so such a cut fails
    # source_recipe_cut_invalid below instead of guessing a master.
    recipe = page_source_library.with_job_masters(recipe, job)
    job_root = Path(job["artifactRoot"]).resolve()
    treated_root = job_root / "treated"
    treated_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    color_correction = dossier_filters_to_color_correction(recipe)
    clip_speed = dossier_clip_speed(recipe)
    # The sourced format contract always requires 9:16 delivery. A missing
    # custom crop means the neutral centered crop, not source-aspect output.
    clip_crop = dossier_clip_crop(recipe) or {
        "zoom": 1.0, "focusX": 0.5, "focusY": 0.5,
    }
    source_cuts = job.get("sourceCuts")
    if not isinstance(source_cuts, list) or not source_cuts:
        await _settle_source_update(
            job_id,
            status="failed",
            error="source_recipe_selection_missing",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    manifests: list[dict[str, Any]] = []
    delivered_cuts: list[dict[str, Any]] = []
    if await _settle_source_update(job_id, status="running", progress=0) is None:
        return
    # The Scrambler (services/scrambler.py) supersedes Layer A variety for a
    # job that carries per-cut draw records: the speed/treatment/offset were
    # drawn and reserved atomically at job creation, so this run never redraws
    # (a restart or a switch change replays the committed job's own draws).
    # Every job without records - every OFF page - runs exactly as before.
    scramble = any(
        isinstance(source_cut, dict) and isinstance(source_cut.get("scrambler"), dict)
        for source_cut in source_cuts
    )
    if scramble and not scrambler_enabled(job["pageId"]):
        # Execute-time kill switch: the switches are read per call, so turning
        # the Scrambler off (or deny-listing the page) stops this queued job
        # SAFELY - a reserved Scrambler span (origin window = length x drawn
        # speed, up to 9.9 s) must never be rendered through the legacy
        # duration/speed. The reverse direction needs no
        # guard: execution keys off the job's own records, so a legacy job
        # stays legacy even after the switches turn on. A dropped Worker
        # source-window compat acknowledgment fails the same safe way under
        # its own named reason.
        _exec_on, _exec_reason = scrambler_gate(job["pageId"])
        kill_error = (
            "scrambler_worker_source_window_compat_required"
            if _exec_reason == "scrambler_worker_source_window_compat_required"
            else "scrambler_disabled_at_execution"
        )
        await _settle_source_update(
            job_id,
            status="failed",
            error=kill_error,
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        await _settle_source_call(
            release_job_reservations, job["pageId"], job_id,
            reason=kill_error,
        )
        return
    # A page listed in services/clip_variation.py cuts every clip at its own
    # speed and framing (Layer A); sourced source-video cuts may also get
    # mirror / motion / reverse transforms (Layer B). Layer B is wider than
    # Layer A: every source-cut page gets fresh looks, but only a clip-varying
    # page gets its own speed/crop/grade. Layer B transforms are recorded on
    # the manifest only; they DO change the delivered bytes (sourceSha256
    # follows them).
    #
    # Scrambler precedence (PR #281 rebased onto #284): a job that carries
    # Scrambler draw records (scramble=True, and the execute-time gate above
    # has just passed) gets NEITHER Layer A NOR Layer B - the Scrambler owns
    # all variation for its cuts, so transforms never stack on a Scrambler
    # cut. Every job without records (Scrambler OFF, or any other page) takes
    # exactly main's Layer A / Layer B path. Records are all-or-none per job
    # (enqueue writes them on every cut or on none).
    vary_look = varies_clips(job["pageId"]) and not scramble
    vary_transforms = (vary_look or transforms_enabled(job["pageId"], recipe.format_slug)) and not scramble
    layer = "A" if vary_look else "B" if vary_transforms else "none"
    if not vary_transforms:
        # Layer B is off for the whole job: one line up front names the first
        # gate that turned it off (the kill-switch, the format allow-list or
        # the page deny-list), so a log sweep can tell "off by design" from
        # "on but nothing drawn" (the per-cut lines below). The reason can be
        # None only when the gate itself was swapped out (tests do that); the
        # helper answers through the gate's own checks, so in production it
        # always names one of the three. A Scrambler job (records present)
        # has Layer B off because the Scrambler owns its variation, so its
        # reason is "scrambler" (Scrambler OFF: never this branch's value).
        log.info("content_lab.source_cut_transforms_off job_id=%s page_id=%s format_slug=%s reason=%s",
                 job_id, job["pageId"], recipe.format_slug,
                 "scrambler" if scramble else
                 transforms_disabled_reason(job["pageId"], recipe.format_slug))
    previous_variant = previous_transforms = None
    transforms = None
    recent_cuts: list = []
    skipped_backup_cuts: list = []
    refused_scrambler_cuts: list = []
    refused_legacy_cuts: list[str] = []
    # Cuts the QA gate blocked (services/qa_gate.py): durable evidence on the
    # job so a later planner change can skip a window that cut badly.
    qa_refused_cuts: list[dict[str, Any]] = []
    qa_mode = qa_gate.gate_mode()
    try:
        if vary_look or vary_transforms:
            # One read of the job store, inside the try that terminalizes the
            # job: the page's latest cut seeds the "never the same look twice"
            # rule across jobs, and the TRIAL similarity gate compares against
            # the page's recent cuts (well-formed entries only: they vary the
            # look, they never block a cut by themselves). Both seeds also read
            # the page's compact archived facts from the archive index, so
            # compaction cannot change them. Corrupt or unknown archive history
            # (a missing section, a malformed entry) raises
            # ArchiveIndexUnreadable — a RuntimeError, so the enclosing handler
            # terminalizes this job as failed (fail closed) instead of reading
            # the seeds as "nothing archived".
            jobs_store = await _settle_source_call(_load_jobs)
            page_jobs = jobs_store["jobs"]
            archive_index = compaction.read_archive_index(jobs_store)
            if archive_index:
                page_archived_cut = compaction.page_seed(
                    archive_index, "latestSourceCut", job["pageId"])
                page_archived_fingerprints = compaction.page_seed(
                    archive_index, "clipFingerprints", job["pageId"])
            else:
                # No archiveIndex at all: nothing has ever been archived.
                page_archived_cut = None
                page_archived_fingerprints = None
            if vary_look:
                previous_variant = _latest_page_cut_look(job["pageId"], job_id, page_jobs, page_archived_cut)
                recent_cuts = clip_similarity.recent_fingerprints(page_jobs, job["pageId"], job_id,
                                                                  clip_similarity.now_utc(),
                                                                  page_archived_fingerprints)
            if vary_transforms:
                previous_transforms = _latest_page_cut_transforms(job["pageId"], job_id, page_jobs,
                                                                  page_archived_cut)
        masters = {master.sha256: master for master in recipe.masters}
        for index, source_cut in enumerate(source_cuts):
            if not _job_matches_current_master_pages(job):
                raise RuntimeError("master_pages_strategy_changed")
            if not isinstance(source_cut, dict):
                raise RuntimeError("source_recipe_manifest_invalid")
            master = masters.get(source_cut.get("masterSha256"))
            start_ms = source_cut.get("startMs")
            duration_ms = source_cut.get("durationMs")
            scram_record = source_cut.get("scrambler")
            if not isinstance(scram_record, dict):
                scram_record = None
            if (
                master is None
                or start_ms != source_cut.get("libraryStartMs")
                or not source_cut_is_planned(
                    recipe, master, start_ms, duration_ms, source_cut.get("slotId"),
                    scrambler=scram_record,
                )
            ):
                raise RuntimeError("source_recipe_cut_invalid")
            if scram_record is not None:
                # A refused cut is skipped and its own reservation released;
                # the job's vetted cuts still deliver (MED-1).
                try:
                    # Recheck fresh producer authority after a queue delay. A
                    # retirement or newly posted show must block before encoding.
                    # The parse is shared while the feed files are unchanged.
                    current_originality = await _settle_source_call(load_originality_index_cached)
                    kind, oid, origin_start, origin_end = (
                        current_originality.canonical_origin_window(
                            master.sha256, start_ms + scram_record["offsetMs"],
                            scram_record["windowMs"]))
                    handles = recipe.recipe_spec.get("masterPages", {})
                    handle = handles.get("handle") if isinstance(handles, dict) else None
                    if not isinstance(handle, str) or not handle:
                        raise _ScramblerCutRefused("scrambler_page_handle_missing")
                    allowed, reason = current_originality.window_allowed(
                        job["pageId"], master.sha256, origin_start, origin_end,
                        page_handles=frozenset({handle}))
                    if not allowed:
                        raise _ScramblerCutRefused("scrambler_execution_originality_refused:" + reason)
                    rows = await _settle_source_call(live_reservation_rows)
                    commitment = next((row for row in rows
                        if row["pageId"] == job["pageId"] and row["jobId"] == job_id
                        and row["cutIndex"] == scram_record["cutIndex"]), None)
                    keys = ("speed", "lengthMs", "treatment", "mirror", "offsetMs",
                            "windowMs", "spanMs", "gradeBrightnessDelta")
                    if (commitment is None or commitment["state"] != "reserved"
                            or any(commitment.get(key) != scram_record.get(key) for key in keys)
                            or commitment.get("masterSha256") != master.sha256
                            or commitment.get("libraryStartMs") != start_ms
                            or commitment.get("originStartMs") != origin_start
                            or commitment.get("originEndMs") != origin_end):
                        raise _ScramblerCutRefused("scrambler_execution_commitment_mismatch")
                    # Frozen draws are never redrawn after a skipped/released
                    # predecessor. Refuse a now-conflicting suffix before encoding.
                    await _settle_source_call(assert_cut_renderable, job["pageId"], job_id,
                                            int(scram_record["cutIndex"]))
                except (_ScramblerCutRefused, ScramblerExhausted,
                        ScramblerOriginalityUnavailable) as refusal:
                    await _skip_refused_scrambler_cut(job, job_id, scram_record, refusal,
                                                      refused_scrambler_cuts)
                    continue
            if scram_record is None:
                reason = await _settle_source_call(
                    _legacy_source_cut_freshness_refusal,
                    job_id, recipe, master, start_ms, duration_ms,
                )
                if reason:
                    # Old queued snippets do not inherit freshness from a
                    # former planner verdict. Skip only this candidate.
                    log.warning("source_cut_refused page=%s job=%s cut=%s reason=%s",
                                job["pageId"], job_id, index, reason)
                    refused_legacy_cuts.append(reason)
                    continue
            try:
                source = await _cached_source_master(job["pageId"], master, job_id)
            except RuntimeError as error:
                # Missing backup footage may be skipped; primaries fail the
                # job. A later frozen Scrambler cut must still pass actual
                # render-order variety before it can encode.
                if master.role != "backup" or not str(error).startswith("source_dna_master"):
                    raise
                log.warning("source_cut_skipped_backup_unavailable page=%s job=%s master=%s error=%s",
                            job["pageId"], job_id, master.sha256, error)
                skipped_backup_cuts.append(source_cut.get("slotId"))
                continue
            destination = treated_root / f"source-{index:04d}.mp4"
            frame_cut = await _page_frame_cut_kwargs(
                recipe.recipe_spec["renderTreatment"], source,
            )
            cut_speed, cut_crop = clip_speed, clip_crop
            cut_filters, cut_cc = None, color_correction
            if vary_transforms:
                # Layer B: draw the mirror / motion / reverse / loop-swap set,
                # seeded by the cut's own time frame so a resumed job recuts it
                # identically, and never the previous cut's combination.
                transforms = cut_transforms(job["pageId"], f"{master.sha256}:{start_ms}:{duration_ms}",
                                            previous_transforms)
                previous_transforms = transforms
            if vary_look:
                # Layer A (a clip-varying page): the cut's own speed, crop and
                # grade. A loop-swapped cut re-orders but never lengthens the
                # clip, so keep the delivered duration at or under 9.0 s when
                # one is drawn (the Worker admits 5-10 s; slow speeds stay in
                # the pool).
                cut_speed, cut_crop = cut_variant(job["pageId"], f"{master.sha256}:{start_ms}:{duration_ms}",
                                                  clip_speed, clip_crop, previous_variant,
                                                  duration_ms=duration_ms,
                                                  max_output_ms=9_000 if transforms.loop_swap else None)
                previous_variant = (cut_speed, cut_crop)
                # A backup master's declared brightness replaces the recipe's
                # before the jitter (source_dna_registry.GRADE_OVERRIDE_BOUNDS).
                # The page look is the recipe's own brightness; cut_grade clamps
                # a darker-only page's cut back to it so an override can never
                # brighten a cut above the look.
                recipe_filters = recipe.recipe_spec["renderTreatment"]["filters"]
                cut_filters = cut_grade(job["pageId"], f"{master.sha256}:{start_ms}:{duration_ms}",
                                        {**recipe_filters, **(master.grade_override or {})},
                                        look=float(recipe_filters.get("brightness", 1.0)))
                cut_cc = filters_to_color_correction(cut_filters)
            # A scrambler cut renders the drawn sub-window (the offset head of
            # the reserved span is skipped) at the drawn EFFECTIVE speed; the
            # receipt below keeps the recipe's clipSpeed/clipCrop/filters
            # unchanged (Worker admission), so the receipt stays byte-identical
            # to OFF while the manifest-only record carries the truth.
            scram_transforms: CutTransforms | None = None
            scram_split_swap = False
            scram_grade_brightness = None
            if scram_record is not None:
                render_start_ms = start_ms + int(scram_record["offsetMs"])
                render_duration_ms = int(scram_record["windowMs"])
                render_speed = float(scram_record["speed"])
                scram_transforms = CutTransforms(
                    mirror=bool(scram_record["mirror"]),
                    motion="push_in" if scram_record.get("treatment") == "camera" else None,
                    reverse=scram_record.get("treatment") == "reverse",
                )
                scram_split_swap = scram_record.get("treatment") == "split_swap"
                if scram_record.get("treatment") == "grade":
                    # The darker-only grade is REALLY applied to the pixels:
                    # the drawn delta (0.004..0.040) darkens the page look for
                    # this cut only, quantized down to 0.001 inside the same
                    # 0.04 lower admission band the Worker already admits for
                    # a per-cut brightness jitter. The receipt keeps the
                    # recipe's exact filters (cut_filters stays None); the
                    # applied value is a private manifest field.
                    look_filters = recipe.recipe_spec["renderTreatment"]["filters"]
                    try:
                        look = float(look_filters["brightness"])
                    except (KeyError, TypeError, ValueError):
                        raise RuntimeError("scrambler_grade_look_unreadable")
                    delta = float(scram_record.get("gradeBrightnessDelta") or 0.0)
                    scram_grade_brightness = max(
                        math.ceil(max(0.0, look - GRADE_DELTA_MAX) * 1000) / 1000,
                        float((Decimal(str(look)) - Decimal(str(delta))).quantize(
                            Decimal("0.001"), rounding=ROUND_FLOOR)),
                    )
                    cut_cc = filters_to_color_correction({
                        **look_filters, "brightness": scram_grade_brightness,
                    })
            else:
                render_start_ms, render_duration_ms, render_speed = start_ms, duration_ms, cut_speed
            await run_color_correct(
                str(source), str(destination), cut_cc, scale=None,
                encode_args=delivery_encode_args(recipe.encode_preset),
                playback_speed=render_speed,
                clip_crop=cut_crop,
                clip_crop_size=(recipe.output_width, recipe.output_height),
                clip_start_ms=render_start_ms,
                clip_duration_ms=render_duration_ms,
                **frame_cut,
            )
            if vary_transforms and transforms.any():
                # Mirror, camera move, reverse and loop-swap work on the finished
                # short clip (services/clip_transforms.py). They are full 1080x1920
                # x264 encodes (~0.9 GB each, measured), so they take the same
                # process-wide one-encode gate as run_color_correct: without it
                # a transform could overlap another job's cut encode.
                async with _COLOR_CORRECT_GATE:
                    await _settle_source_call(apply_transforms, destination, transforms,
                                            delivery_encode_args(recipe.encode_preset))
            if vary_transforms:
                # One INFO line per cut pins what Layer B did to it: the
                # manifest records the drawn set, but Railway logs are what a
                # release can grep to prove transforms apply (an 1182-line
                # release check found zero transform lines). applied is True
                # only when apply_transforms really re-encoded this cut, so a
                # drawn-but-not-applied cut (none in this build) reads honestly.
                log.info("content_lab.source_cut_transforms job_id=%s page_id=%s"
                         " format_slug=%s cut_slot_id=%s mirror=%s motion=%s"
                         " reverse=%s loop_swap=%s layer=%s applied=%s",
                         job_id, job["pageId"], recipe.format_slug,
                         f"{master.sha256}:{start_ms}:{duration_ms}",
                         transforms.mirror, transforms.motion, transforms.reverse,
                         transforms.loop_swap, layer, transforms.any())
            if scram_transforms is not None and scram_transforms.any():
                # Same finished-clip transform lane as Layer B (full 1080x1920
                # re-encode), under the same one-encode gate.
                async with _COLOR_CORRECT_GATE:
                    await _settle_source_call(apply_transforms, destination, scram_transforms,
                                            delivery_encode_args(recipe.encode_preset))
            if scram_split_swap:
                # split_swap is the Scrambler's own LOOP9-style halves swap,
                # one pass, audio swapped in lockstep when present.
                async with _COLOR_CORRECT_GATE:
                    await _settle_source_call(apply_split_swap, destination,
                                            delivery_encode_args(recipe.encode_preset))
            if (vary_look or recipe.format_slug == "pov-club" or (vary_transforms and transforms.any())
                    or scram_record is not None):
                measured_duration = await _settle_source_call(
                    probe_source_output_duration_seconds, str(destination),
                )
                # A delivered cut is bounded by what the Worker admits (5-10 s).
                # Scrambler outputs, pov-club and loop-swapped cuts must land at
                # or under 9.0 s after the final re-encode. Layer B probes the
                # delivered duration too, so a transform that lands outside the
                # format's bounds fails the job here rather than shipping to the
                # Worker. (vary_transforms is False on a Scrambler job, so
                # `transforms` is only read for a Layer B cut drawn this pass.)
                maximum = (9.0 if scram_record is not None
                           or recipe.format_slug == "pov-club"
                           or (vary_transforms and transforms.loop_swap) else 10.0)
                if scram_record is not None and (
                        measured_duration is None
                        or not 5.0 <= measured_duration <= maximum):
                    # A Scrambler cut whose delivered duration is unreadable or
                    # outside 5-9 s is refused on its own: its output is deleted,
                    # only its reservation is released, and the job's other cuts
                    # still deliver. If every cut is refused the job fails with
                    # this reason (source_output_duration_unsupported), so a
                    # Scrambler cut never takes the Layer B warn-and-deliver path.
                    destination.unlink(missing_ok=True)
                    await _skip_refused_scrambler_cut(
                        job, job_id, scram_record,
                        _ScramblerCutRefused("source_output_duration_unsupported"),
                        refused_scrambler_cuts)
                    continue
                if measured_duration is None:
                    if vary_look or recipe.format_slug == "pov-club":
                        # Strict: a clip-varying (Layer A) cut or a pov-club cut
                        # whose delivered duration cannot be read is not
                        # admissible, so the job fails here.
                        raise RuntimeError("source_output_duration_unsupported")
                    # Layer-B-only page: the probe could not read the file. Warn
                    # and deliver the already-encoded cut; an out-of-bounds value
                    # is still rejected below on the next read, and the Worker
                    # re-probes before admitting anything — but only while the
                    # unreadable-probe window is under its max: at the max the
                    # breaker trips (one error) and this cut fails like the
                    # strict path above.
                    _layer_b_probe_unreadable(job["pageId"], job_id)
                elif not 5.0 <= measured_duration <= maximum:
                    raise RuntimeError("source_output_duration_unsupported")
            # QA gate (services/qa_gate.py; standard item 3, ruling L57062):
            # the finished cut is probed and decoded once before it can become
            # a clip. A SAR-only container fault is repaired in place (stream
            # copy, frame-identical). A hard fault (broken file, wrong frame,
            # codec, audio, length) drops THIS cut through the existing
            # refusal paths - a Scrambler cut releases its reservation, a
            # legacy cut is skipped - and the job fails with the gate's reason
            # only when no cut survives, so a bad body never reaches a row.
            # Look issues (tail cut, black run, freeze, sound window) are
            # scored and recorded on the manifest; they never block.
            qa_manifest = None
            if qa_mode != qa_gate.MODE_OFF:
                # The policy probes the cut's own rate (ffprobe) to count its
                # frames, so it runs off the event loop like the gate itself.
                qa_policy = await _settle_source_call(
                    qa_gate.policy_for_source_cut, recipe, render_duration_ms, render_speed,
                    job=job, encode_args=delivery_encode_args(recipe.encode_preset),
                    cut_path=destination)
                # run_gate never raises (a tool outage passes the cut as in
                # shadow) and repairs only under enforce.
                verdict = await _settle_source_call(
                    qa_gate.run_gate, destination, qa_policy, qa_mode)
                log.info("content_lab.qa_gate job_id=%s page_id=%s cut=%s mode=%s ok=%s"
                         " score=%s blocks=%s warnings=%s repaired_sar=%s healed=%s elapsed_ms=%d",
                         job_id, job["pageId"], index, qa_mode, verdict.ok, verdict.score,
                         [item.code for item in verdict.blocks],
                         [item.code for item in verdict.warnings],
                         verdict.repaired_sar, list(verdict.healed), int(verdict.elapsed_s * 1000))
                if not verdict.ok and qa_mode == qa_gate.MODE_ENFORCE:
                    destination.unlink(missing_ok=True)
                    qa_refused_cuts.append({
                        "cutIndex": index,
                        "slotId": source_cut.get("slotId"),
                        "reason": verdict.reason,
                        "detail": verdict.detail[:200],
                    })
                    if scram_record is not None:
                        await _skip_refused_scrambler_cut(
                            job, job_id, scram_record,
                            _ScramblerCutRefused(verdict.reason), refused_scrambler_cuts)
                    else:
                        log.warning("source_cut_refused page=%s job=%s cut=%s reason=%s detail=%s",
                                    job["pageId"], job_id, index, verdict.reason, verdict.detail)
                        refused_legacy_cuts.append(verdict.reason)
                    continue
                qa_manifest = verdict.manifest(mode=qa_mode)
            manifest = _generated_manifest(job_root, destination)
            if qa_manifest is not None:
                manifest["qaGate"] = qa_manifest
            manifest["clipSpeed"] = cut_speed
            manifest["clipCrop"] = cut_crop
            if vary_transforms:
                manifest["clipTransforms"] = transforms.manifest()
            if vary_look:
                manifest["similarity"] = await _similarity_trial(
                    job, destination, measured_duration, transforms, recent_cuts,
                    [(f"{job_id}/{done}", (clip.get("similarity") or {}).get("fingerprint"))
                     for done, clip in enumerate(manifests)])
            if scram_record is not None:
                # Lab-private manifest-only records: the drawn effective speed
                # and transforms. Never a receipt or wire field, and never an
                # input to any library-id/version/catalogVersion hash.
                manifest["clipTransforms"] = {
                    **(scram_transforms.manifest() if scram_transforms else {}),
                    "split_swap": scram_split_swap,
                }
                manifest["scrambler"] = {
                    **scram_record,
                    "renderedStartMs": render_start_ms,
                    "renderedDurationMs": render_duration_ms,
                    "effectiveSpeed": render_speed,
                    **({"gradeBrightness": scram_grade_brightness}
                       if scram_grade_brightness is not None else {}),
                }
            if frame_cut:
                manifest["frameCut"] = {"frame": frame_cut["page_frame"], "frameFit": frame_cut["frame_fit"]}
            manifest["sourceTreatment"] = source_treatment_receipt(
                job,
                recipe.recipe_spec["renderTreatment"],
                manifest["sha256"],
                clip_speed=cut_speed,
                clip_crop=cut_crop,
                filters=cut_filters,
            )
            # A library master's receipt names the manifest it really came
            # from (#407 part 7); the job's binding itself does not move.
            receipt_library_id, receipt_library_version = page_source_library.receipt_library(
                recipe, job, master,
            )
            manifest["source"] = _source_provenance(job, {
                "recipeId": recipe.recipe_id,
                "sourceLibraryId": receipt_library_id,
                "sourceLibraryVersion": receipt_library_version,
                "master": {
                    "sourceId": master.source_id,
                    "sha256": master.sha256,
                    "bytes": master.bytes,
                    "filename": master.filename,
                    "mimeType": master.mime_type,
                    "storageKey": master.storage_key,
                    "durationMs": master.duration_ms,
                    "sourceOffsetMs": master.source_offset_ms,
                    "provenance": master.provenance,
                # The Worker allow-lists origin/recipe only once
                # CONTENT_LAB_ADVERTISE_ORIGIN is set (see above); the
                # values still come from this cut's ACTUAL render.
                **({"origin": master.origin}
                   if master.origin and advertise_origin() else {}),
                },
                "cutWindow": {
                    # The window actually rendered (a scrambler cut skips the
                    # reserved span's offset head and cuts windowMs at the
                    # effective speed), so the provenance never over- or
                    # under-reports the origin seconds shown.
                    "libraryStartMs": render_start_ms,
                    "libraryEndMs": render_start_ms + render_duration_ms,
                    "durationMs": render_duration_ms,
                    "originalStartMs": master.source_offset_ms + render_start_ms,
                    "originalEndMs": master.source_offset_ms + render_start_ms + render_duration_ms,
                },
                # `recipe` is a SIBLING of master/cutWindow (the agreed
                # originality/growth-brain contract, Worker allow-list change
                # g-worker-allow-origin-1028): cutWindow keeps exactly the
                # Worker's five cut fields in every mode.
                **({"recipe": cut_window_recipe(
                    # A Scrambler cut's true render values deliberately stay
                    # out of the Worker-compared treatment receipt above, but
                    # the advertised-origin recipe is originality evidence and
                    # must describe the pixels that were actually rendered.
                    # Legacy/non-Scrambler cuts retain their byte-identical
                    # mapping from Layer B's drawn transforms.
                    (render_speed if scram_record is not None else cut_speed),
                    cut_crop,
                    reverse=(scram_transforms.reverse if scram_record is not None
                             else (transforms.reverse if vary_transforms else None)),
                    hflip=(scram_transforms.mirror if scram_record is not None
                           else (transforms.mirror if vary_transforms else None)),
                    # Both render lanes can reorder a cut's halves. Describe
                    # the active lane's actual draw in the origin recipe.
                    loop_split=((scram_split_swap if scram_record is not None
                                 else (transforms.loop_swap if vary_transforms else None))
                                or None),
                )} if advertise_origin() else {}),
            })
            manifest["thumbnail"] = await _thumbnail_manifest(
                job_root, destination, len(manifests),
            )
            if scram_record is not None:
                # Durable private recovery checkpoint precedes the ledger
                # commit. A crash cannot leave a committed asset unlocated.
                if await _settle_source_update(job_id,
                        scramblerRenderedClips=[*manifests, manifest]) is None:
                    return
                # Rendered-state commit: the finished clip exists with this
                # sha. A failure below or before never records a success; the
                # job's failure path releases the reservation instead.
                await _settle_source_call(
                    mark_cut_rendered,
                    job["pageId"], job_id, int(scram_record["cutIndex"]),
                    asset_sha256=manifest["sha256"],
                )
            manifests.append(manifest)
            delivered_cuts.append(source_cut)
            await _settle_source_update(
                job_id,
                progress=int(((index + 1) / len(source_cuts)) * 100),
            )
        if skipped_backup_cuts and not manifests:
            raise RuntimeError("source_dna_master_unavailable")
        if refused_scrambler_cuts and not manifests:
            raise RuntimeError(refused_scrambler_cuts[0])
        if refused_legacy_cuts and not manifests:
            raise RuntimeError(refused_legacy_cuts[0])
    except asyncio.CancelledError:
        if not scramble:
            shutil.rmtree(job_root, ignore_errors=True)
        if scramble:
            await _settle_source_call(release_job_reservations, job["pageId"], job_id,
                                    reason="generation_cancelled")
        await _settle_source_update(
            job_id,
            status="failed",
            error="generation_cancelled",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        raise
    except Exception as error:
        if not scramble:
            shutil.rmtree(job_root, ignore_errors=True)
        if scramble:
            # Release only unrendered commitments. Completed assets, variety
            # and reverse credit remain durable for private recovery.
            await _settle_source_call(release_job_reservations, job["pageId"], job_id,
                                    reason="render_failed")
        await _settle_source_update(
            job_id,
            status="failed",
            error=_exception_failure_reason(error),
            completedAt=datetime.now(timezone.utc).isoformat(),
            **({"qaRefusedCuts": list(qa_refused_cuts)} if qa_refused_cuts else {}),
        )
        return
    if not _job_matches_current_master_pages(job):
        if scramble:
            await _settle_source_call(release_job_reservations, job["pageId"], job_id,
                                    reason="master_pages_strategy_changed")
        await _settle_source_update(
            job_id,
            status="failed",
            error="master_pages_strategy_changed",
            completedAt=datetime.now(timezone.utc).isoformat(),
        )
        return
    if skipped_backup_cuts and scramble:
        # Backup-skipped cuts rendered nothing: at completion every rendered
        # cut is already RENDERED, so a whole-job release tombstones exactly
        # the skipped cuts' rows instead of stranding them as RESERVED.
        await _settle_source_call(release_job_reservations, job["pageId"], job_id,
                                reason="backup_cut_skipped")
    await _settle_source_update(
        job_id,
        status="completed",
        progress=100,
        clips=manifests,
        sourceCuts=delivered_cuts,
        completedAt=datetime.now(timezone.utc).isoformat(),
        **({"qaRefusedCuts": list(qa_refused_cuts)} if qa_refused_cuts else {}),
    )


_source_tasks: dict[str, asyncio.Task] = {}


def _start_dossier_source(job_id: str) -> None:
    task = asyncio.create_task(
        _guarded_job_runner(_run_dossier_source, job_id, "source_setup_failed"),
    )
    _source_tasks[job_id] = task
    task.add_done_callback(lambda _: _source_tasks.pop(job_id, None))


# Application setup and existing callers can continue to mount the original
# router. Leaf modules have their own routers and import their dependencies
# directly. Load them here after this module has defined its supply functions.
@cache
def _mount_control_plane() -> APIRouter:
    from routers import (
        control_plane_artifacts,
        control_plane_jobs,
        control_plane_maintenance,
        control_plane_roster,
        control_plane_source_imports,
    )
    from services import (
        control_plane_inventory,
        control_plane_job_media,
        control_plane_job_runners,
        control_plane_job_store,
    )

    combined = APIRouter()
    combined.include_router(_supply_router)
    route_modules = (
        control_plane_roster,
        control_plane_maintenance,
        control_plane_source_imports,
        control_plane_jobs,
        control_plane_artifacts,
    )
    for module in route_modules:
        combined.include_router(module.router)

    # Keep the old module as a live import surface, including its dependency
    # overrides. A re-export of a mutable binding such as the job snapshot
    # would freeze the value. Forward reads and writes to the split modules.
    support_modules = (
        control_plane_job_store,
        control_plane_inventory,
        control_plane_job_media,
        control_plane_job_runners,
    )
    bindings: dict[str, list[dict[str, Any]]] = {}
    for module in (*route_modules, *support_modules):
        namespace = vars(module)
        for name in namespace:
            if not name.startswith("__") and name != "router":
                bindings.setdefault(name, []).append(namespace)
    for name, namespaces in bindings.items():
        if name in globals():
            namespaces.insert(0, globals())
        setattr(_ControlPlaneModule, name, _ModuleBinding(name, namespaces))
    return combined


class _ModuleBinding:
    def __init__(self, name: str, namespaces: list[dict[str, Any]]):
        self.name = name
        self.namespaces = namespaces

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        return self.namespaces[0][self.name]

    def __set__(self, instance, value):
        for namespace in self.namespaces:
            namespace[self.name] = value


class _ControlPlaneModule(ModuleType):
    @property
    def router(self) -> APIRouter:
        return _mount_control_plane()

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("__"):
            _mount_control_plane()
            return ModuleType.__getattribute__(self, name)
        raise AttributeError(f"module {self.__name__!r} has no attribute {name!r}")

    def __setattr__(self, name: str, value: Any) -> None:
        if not name.startswith("__"):
            _mount_control_plane()
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _ControlPlaneModule
