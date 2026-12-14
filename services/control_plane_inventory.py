"""Control Plane inventory and reservation views shared by reads and job planning."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Lock
from typing import Any, Callable

from fastapi import HTTPException

from project_manager import PROJECTS_DIR
from services import job_store_compaction as compaction
from services.content_engine_registry import job_profile_authority_matches, load_content_engines
from services.content_format_contracts import CONTRACTS_PATH
from services.control_plane_generation import (
    CATALOG_PATH,
    CROP_MODE_CLIPS,
    MAX_CAPABILITY_QUANTITY,
    TRUCK_SCENIC_CATALOG,
    plan_prompt_combinations,
)
from services.control_plane_image_video import IMAGE_VIDEO_FORMATS, image_video_plan_signature
from services.control_plane_job_store import (
    _has_slideshow_runner_claim,
    _jobs_path,
    _JobsSnapshot,
    _load_jobs,
    _save_jobs,
    GENERATION_ACTIVE_STATUSES,
    SOURCE_DNA_UNAVAILABLE_STATUSES,
)
from services.control_plane_slideshows import (
    CURATED_FRESH_FOOTAGE_PAGES,
    curated_history_spans,
    UNREADABLE_CURATED_HISTORY,
)
from services.control_plane_sources import cut_use_time, CutUse, resolve_source_recipe
from services.generation_recovery import store_lock as lock_for
from services.source_treatment import recovery_treatment_matches


log = logging.getLogger("control_plane")


ENGINE = "content_lab"
RECIPES_DIR_NAME = "recipes"
PROMPTS = "prompts.json"


# Default ceiling on clips per job. Overridable per recipe in recipe.json; kept
# modest because every unit is real spend on a real provider.
DEFAULT_MAX_QUANTITY = 10


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _recipe_version(project_dir: Path) -> str | None:
    """Content hash of the project's prompts, or None if it has none.

    Versioning on content rather than on a hand-typed number means a recipe
    cannot be edited without its version moving. A recipe whose prompts changed
    but whose version did not would let the plane keep asserting an approval
    that no longer describes anything.
    """
    prompts = project_dir / PROMPTS
    if not prompts.is_file():
        return None
    raw = prompts.read_bytes()
    if not raw.strip():
        return None
    return "v" + hashlib.sha256(raw).hexdigest()[:12]


def _recipes_dir() -> Path:
    return PROJECTS_DIR.parent / RECIPES_DIR_NAME


def _registered_recipes() -> list[dict[str, Any]]:
    """Every project explicitly registered as a recipe, with a live version."""
    recipes_dir = _recipes_dir()
    if not recipes_dir.is_dir() or not PROJECTS_DIR.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for marker in sorted(recipes_dir.glob("*.json")):
        meta = _read_json(marker)
        if not isinstance(meta, dict) or meta.get("registered") is not True:
            continue
        name = meta.get("project") or marker.stem
        if not isinstance(name, str) or "/" in name or name in ("", ".", ".."):
            continue
        project_dir = PROJECTS_DIR / name
        if not project_dir.is_dir():
            # Nominated but absent. A marker for a project that exists only on
            # someone's laptop must not become a capability here.
            continue
        version = _recipe_version(project_dir)
        if version is None:
            # Registered but its prompts are gone or empty. Silently offering it
            # would hand the plane a recipe that generates nothing.
            continue
        quantity = meta.get("maxQuantity", DEFAULT_MAX_QUANTITY)
        if not isinstance(quantity, int) or quantity <= 0:
            quantity = DEFAULT_MAX_QUANTITY
        out.append({
            "recipeId": name,
            "engine": ENGINE,
            "recipeVersion": version,
            "maxQuantity": quantity,
            "_pages": meta.get("pages") if isinstance(meta.get("pages"), list) else None,
        })
    return out


# Reader hot-path cache (Tides review of PR #185, round 2, defect 3 — writer
# starvation under a zero-gap read burst): capabilities() is deterministic
# in everything it reads — the job snapshot, the resolved Master Pages
# intent, the engine registry, and the registered bindings — so many
# reader threads asking for the SAME page between the same two writes were
# each redoing the identical, non-trivial reservation scan
# (_generated_unavailable_prompts / _truck_master_candidates / etc.) from
# scratch. Under a genuinely concurrent, zero-gap burst that meant many
# CPU-bound Python threads competing for the GIL against the writer's own
# read-modify-write, which is what starved it (profiled: ~60us of Python
# work per capabilities() call, dominated by the two reservation scans —
# cheap once, but multiplied by thousands of redundant calls/second under
# a tight-loop burst).
#
# The cache key folds in every input capabilities() reads that has a cheap
# version signal: the page, the job-snapshot generation (so a write is
# ALWAYS a hard, immediate miss — C2's read-after-write bound is unaffected,
# it never depends on the TTL below), the resolved intent hash, the
# engine-registry file hash, a collision-safe stat signature for the
# format-contracts file (MaterialProfile fields are parsed FROM the matching
# contract, not just the registry — services/content_engine_registry.py's
# load_engine_registry passes contracts[format_slug] into _parse_profile —
# so registry_hash alone does not capture a contract-only edit), the exact
# content of every registered binding (recipeSpecHash is registration-time
# bound to recipeSpecCanonical, rejected at POST /v1/recipes if they do not
# match — routers/control_plane_recipes.py :435-436 — so it stands in for
# the full spec bytes, the only other publication field the resolvers read
# besides recipeId/engine), the SET of engines among those bindings (belt
# and suspenders alongside the per-binding tuples — see
# _capabilities_binding_engines), and a collision-safe stat signature for
# every prompt-catalog file resolve_generation_recipe can read, when any
# registered binding is ai_video (its content is not implied by anything
# else in the key).
#
# Signature format, everywhere in this cache (Tides review of PR #185,
# round 3): (path, st_ino, st_mtime_ns, st_size, st_ctime_ns) — the SAME
# four fields T1 uses for the job-store signature, not just mtime_ns+size.
# mtime_ns+size alone collides on a same-second, same-length in-place
# rewrite; ino distinguishes a replace (new inode) and ctime catches an
# in-place rewrite that lands within the same mtime tick. A plain content
# hash (as an earlier version of this used for both contracts and the
# catalog) is collision-proof too but pays a full read+parse(+hash) on
# every request; a first version that did this for the prompt catalog alone
# measured a real p95 regression (~20ms to ~206ms under the C5 load test —
# it reads and re-parses up to three files). A stat is one syscall.
#
# Audited and NOT cacheable at all: a registered slideshow binding
# (sourced_slideshow / lyrics_slideshows / sourced_image) resolves through
# load_syzygy_library, a LIVE networked fetch with no cheap pre-fetch
# version signal at all — not even a stat, since there is no local file.
# capabilities() never caches (reads or stores) a response for a page with
# any slideshow binding registered; it always computes fresh for those,
# same as base did for every page. The binding-engine set is ALSO in the
# key (not just this bypass) so that a page whose bindings change from
# ai_video to slideshow between two calls at the SAME job generation can
# never be served the earlier, now-stale ai_video response: the bypass
# alone would already prevent it (cacheable is re-evaluated fresh every
# call from the CURRENT registered_bindings), but the key changing too
# means this holds even if the bypass logic is ever refactored to be less
# strict for some other binding kind later.
#
# The photo failure cooldown (_photo_jobs_paused) reads the clock only for
# slideshow bindings, which bypass this cache (above). For cacheable
# generated/source bindings:
# Audited and found NOT a factor: no time/wall-clock read (datetime.now(),
# a lease or expiry window) feeds any reservation or planning function
# capabilities() calls (_generated_unavailable_prompts,
# _truck_master_candidates, _slideshow_unavailable_signatures,
# _source_dna_cut_ledger, plan_prompt_combinations, plan_source_cuts,
# plan_slideshows, resolve_generation_recipe, _dossier_source_recipe,
# resolve_slideshow_recipe, resolve_material_profile) — the one wall-clock
# read in job routes that gates on elapsed time
# (_source_import_active_deadline_expired) is reachable only from
# GET /v1/jobs/{id}, never from capabilities(). No request header or param
# beyond X-RT-Page-Id/X-Page-Id (folded into page_id) is read either.
# _source_dna_cut_ledger reads the cut times stored on jobs (data covered by
# the job generation in the key), not the clock. The advertised
# supportedConstraints flag is read when each response is built, outside the
# cached entries.
#
# The TTL is a backstop, not the mechanism this relies on for the inputs
# actually in the key above — those make a write, an intent change, a
# registry edit, a contract edit, or a catalog edit for a bound format ALL
# hard, immediate misses. It bounds how long a repeat call with every keyed
# input unchanged reuses one computation: the planning is pure-Python CPU in
# a one-process Lab, and recomputing it every 2 s per page starved the async
# /api/health of the GIL under load.
#
# A page with a sourced binding keeps the short TTL: its source manifests and
# page-library files are read by the planner but are NOT in the key, so a
# long TTL could advertise windows that job creation then refuses.
_capabilities_cache_lock = Lock()
# key -> (expires_at monotonic, entries, zero_plan_recipes)
_capabilities_cache: dict[
    tuple[Any, ...], tuple[float, list[dict[str, Any]], list[dict[str, Any]]],
] = {}
_CAPABILITIES_CACHE_TTL_SECONDS = 30.0
_SOURCED_CAPABILITIES_CACHE_TTL_SECONDS = 2.0
_CAPABILITIES_CACHE_MAX_ENTRIES = 4096

# Engine families from recipes/content-engines.v1.json (B9): which engines
# generate video from prompts, which recut a source library, and which render
# slideshows. Read ONCE at import and loudly: a Lab whose engines file is
# missing or invalid does not start (fail closed, visible in the deploy log)
# rather than running with empty families that refuse every dispatch. A new
# engine on an existing executor kind joins its family on the next Lab start
# (every deploy is one) with no edit here.
_ENGINES_AT_IMPORT, _ = load_content_engines()
_GENERATED_ENGINES = frozenset(e for e, v in _ENGINES_AT_IMPORT.items() if v.family == "generated")
_SOURCED_ENGINES = frozenset(e for e, v in _ENGINES_AT_IMPORT.items() if v.family == "sourced")
_SLIDESHOW_ENGINES = frozenset(e for e, v in _ENGINES_AT_IMPORT.items() if v.family == "slideshow")
_FINISHED_CLIP_FORMATS = frozenset({"outfit-faceless", "flower-morph", "glass-architecture"})
# Formats the Lab makes nothing for on any page. An artist-carousel post is
# finished slide images supplied through the page's vault pool
# (recipes/executors/pool-photo-carousel.v1.json), so its capability is zero
# whether or not the page is on the pool-supplied list.
_POOL_ONLY_FORMATS = frozenset({"artist-carousel"})


def _file_stat_signature(path: Path) -> tuple[str, int, int, int, int]:
    """Collision-safe (ino, mtime_ns, size, ctime_ns) freshness signature
    for one file, keyed by its path — the same four fields T1 uses for the
    job-store signature. -1s if the file does not exist (still a valid,
    stable signature: present -> absent is itself a real change)."""
    try:
        stat = path.stat()
    except OSError:
        return (str(path), -1, -1, -1, -1)
    return (str(path), stat.st_ino, stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns)


def _capabilities_cache_key(
    page_id: str,
    generation: int,
    master_pages_hash: str,
    registry_hash: str | None,
    contracts_signature: tuple[str, int, int, int, int],
    registered_bindings: list[tuple[Any, dict[str, Any]]],
    binding_engines: tuple[str, ...],
    catalog_signature: tuple[tuple[str, int, int, int, int], ...],
) -> tuple[Any, ...]:
    bindings_key = tuple(
        (
            publication.get("recipeId"), publication.get("engine"),
            publication.get("recipeVersion"), publication.get("recipeSpecHash"),
        )
        for _, publication in registered_bindings
    )
    return (
        page_id, generation, master_pages_hash, registry_hash,
        contracts_signature, bindings_key, binding_engines, catalog_signature,
    )


def _capabilities_binding_engines(
    registered_bindings: list[tuple[Any, dict[str, Any]]],
) -> tuple[str, ...]:
    return tuple(sorted({
        str(publication.get("engine"))
        for _, publication in registered_bindings
    }))


def _capabilities_binding_has_slideshow(
    registered_bindings: list[tuple[Any, dict[str, Any]]],
) -> bool:
    return any(
        publication.get("engine") in _SLIDESHOW_ENGINES
        for _, publication in registered_bindings
    )


def _contracts_freshness_signature() -> tuple[str, int, int, int, int]:
    """Collision-safe stat signature for the ONE file load_format_contracts
    reads (services/content_format_contracts.py's CONTRACTS_PATH, or its
    CONTENT_LAB_FORMAT_CONTRACTS env override)."""
    configured = os.environ.get("CONTENT_LAB_FORMAT_CONTRACTS", "").strip()
    path = Path(configured).resolve() if configured else CONTRACTS_PATH
    return _file_stat_signature(path)


def _prompt_catalog_freshness_signature() -> tuple[tuple[str, int, int, int, int], ...]:
    """Collision-safe stat signature for EVERY file load_prompt_catalog can
    read for ANY format_slug: the base catalog, plus (when using the
    default catalog path) the silhouette and boat overlays, the separate
    Christmas catalog and truck-scenic's own catalog. The signature includes
    all of them for any AI-video binding so a catalog change cannot leave
    stale capabilities in the cache.
    """
    configured = os.environ.get("CONTENT_LAB_PROMPT_CATALOG", "").strip()
    # stat() follows links and observes every bundled file on each request.
    # Resolve a custom path only to decide whether it aliases the bundle and
    # therefore also reads the overlays. The default always tracks the bundle.
    if configured:
        base = Path(configured).resolve()
        include_overlays = base == CATALOG_PATH.resolve()
    else:
        base = CATALOG_PATH
        include_overlays = True
    paths = [base]
    if include_overlays:
        paths.append(CATALOG_PATH.with_name("silhouette_stills.v1.json"))
        paths.append(CATALOG_PATH.with_name("boat_minimax.v1.json"))
        paths.append(CATALOG_PATH.with_name("christmas_pov.v1.json"))
        paths.append(CATALOG_PATH.with_name(TRUCK_SCENIC_CATALOG))
    return tuple(_file_stat_signature(path) for path in paths)


def _capabilities_catalog_signature(
    registered_bindings: list[tuple[Any, dict[str, Any]]],
) -> tuple[tuple[str, int, int, int, int], ...]:
    """The prompt-catalog freshness signature, included in the cache key
    only when at least one registered binding is a generated-video engine
    (the only family that reads the prompt catalog) — no such binding, no
    cost, same as the slideshow-only-when-present gate above."""
    if any(
        publication.get("engine") in _GENERATED_ENGINES
        for _, publication in registered_bindings
    ):
        return _prompt_catalog_freshness_signature()
    return ()


def _capabilities_cache_lookup(
    key: tuple[Any, ...],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    with _capabilities_cache_lock:
        hit = _capabilities_cache.get(key)
    if hit is None:
        return None
    expires_at, entries, zero_plan_recipes = hit
    if time.monotonic() > expires_at:
        return None
    return entries, zero_plan_recipes


def _capabilities_cache_store(
    key: tuple[Any, ...], entries: list[dict[str, Any]],
    zero_plan_recipes: list[dict[str, Any]],
    ttl: float = _CAPABILITIES_CACHE_TTL_SECONDS,
) -> None:
    with _capabilities_cache_lock:
        if len(_capabilities_cache) >= _CAPABILITIES_CACHE_MAX_ENTRIES:
            # Simple, bounded eviction: a stale-key pileup across many
            # distinct pages/generations is rare (writes clear their own
            # generation's keys implicitly by changing the key), so a full
            # clear is cheap and keeps this O(1)-to-reason-about rather
            # than needing real LRU bookkeeping on the hot path.
            _capabilities_cache.clear()
        _capabilities_cache[key] = (time.monotonic() + ttl, entries, zero_plan_recipes)


class _CapabilitiesFlight:
    __slots__ = ("done", "result", "error")

    def __init__(self) -> None:
        self.done = Event()
        self.result: tuple[list[dict[str, Any]], list[dict[str, Any]]] | None = None
        self.error: BaseException | None = None


# One in-flight computation per cache key (guarded by _capabilities_cache_lock).
# An entry lives only while its computation runs, so this never outgrows the
# number of distinct keys being computed at once.
_capabilities_flights: dict[tuple[Any, ...], _CapabilitiesFlight] = {}


def _capabilities_single_flight(
    key: tuple[Any, ...],
    compute: Callable[[], tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    *,
    ttl: float | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run ``compute`` once for every caller that asks for ``key`` meanwhile.

    The first caller computes; later callers with the SAME key block (without
    holding the GIL) until it finishes and get its result. A different key
    never waits. With a ``ttl`` (None = never cache) the result enters the
    cache for that long before the flight is released, so a caller that missed the cache just before can
    never start a second computation. A failure is raised to the callers that
    were already waiting on that one computation and is never stored: the
    next request after it computes again.
    """
    with _capabilities_cache_lock:
        flight = _capabilities_flights.get(key)
        leader = flight is None
        if leader:
            hit = _capabilities_cache.get(key) if ttl is not None else None
            if hit is not None and time.monotonic() <= hit[0]:
                return hit[1], hit[2]
            flight = _capabilities_flights[key] = _CapabilitiesFlight()
    if not leader:
        flight.done.wait()
        if flight.error is not None:
            raise flight.error
        return flight.result
    try:
        result = compute()
        if ttl is not None:
            _capabilities_cache_store(key, *result, ttl=ttl)
        flight.result = result
        return result
    except BaseException as error:
        flight.error = error
        raise
    finally:
        with _capabilities_cache_lock:
            _capabilities_flights.pop(key, None)
        flight.done.set()


def _generation_related_jobs_view(
    jobs_snapshot: "_JobsSnapshot", page_jobs_view: dict[str, Any], page_id: str,
) -> dict[str, Any]:
    """The narrowed view capabilities() hands the ai_video (generated)
    reservation helpers: this page's own jobs, unioned with every
    truck_master_recovery job (the only genuinely cross-page reservation
    those helpers need — see the comment above page_jobs_view in
    capabilities()). Factored out (Tides review of PR #185, round 2,
    defect 2) so a test can call the SAME function capabilities() calls,
    instead of rebuilding an equivalent-looking dict inline — a copy that
    would keep passing even if this line's real union were broken."""
    return {
        "jobs": {
            **page_jobs_view["jobs"],
            **jobs_snapshot.by_source_kind.get("truck_master_recovery", {}),
        },
        **_snapshot_archive_index(jobs_snapshot),
    }


def _snapshot_archive_index(jobs_snapshot: "_JobsSnapshot") -> dict[str, Any]:
    """The compacted store's archiveIndex entry, passed on untouched (or no
    entry before any compaction). Every view capabilities() hands a
    reservation helper must carry it: those helpers read the archived
    no-repeat facts from the dict they are given, so a view without it would
    silently forget every archived job, and a view that cleaned a malformed
    index into {} would read unknown history as unused."""
    return compaction.carry_archive_index(jobs_snapshot.data)


def _capabilities_job_views(
    jobs_snapshot: "_JobsSnapshot", page_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(page_jobs_view, dossier_source_dna_view) exactly as capabilities()
    builds them, each carrying the archiveIndex (see
    _snapshot_archive_index); factored out so a test calls the same code."""
    archive_index = _snapshot_archive_index(jobs_snapshot)
    page_jobs = {
        "jobs": jobs_snapshot.by_page.get(page_id, {}),
        **archive_index,
    }
    if _PHOTO_RESERVATIONS_KEY in jobs_snapshot.data:
        page_jobs[_PHOTO_RESERVATIONS_KEY] = jobs_snapshot.data[_PHOTO_RESERVATIONS_KEY]
    return (
        page_jobs,
        {"jobs": jobs_snapshot.by_source_kind.get("dossier_source_dna", {}),
         **archive_index},
    )


TRUCK_RECIPE_ID = "truck-scenic:master"
TRUCK_CROP_MODE = "both"
TRUCK_CROP_COUNT = 5


_PHOTO_RESERVATIONS_KEY = "managedPhotoReservations"
_PHOTO_RESERVATION_SCHEMA = "content-lab.photo-plan-reservation.v1"


def _source_dna_unavailable_slots(
    store: dict[str, Any], source_recipe: Any, recipe_version: str,
) -> set[str]:
    """The used/reserved slot ids of _source_dna_cut_ledger."""
    return _source_dna_cut_ledger(store, source_recipe, recipe_version)[0]


def _source_dna_cut_ledger(
    store: dict[str, Any], source_recipe: Any, recipe_version: str,
) -> tuple[set[str], dict[str, CutUse]]:
    """Derive reservations from durable job truth, never a write-only ledger.

    Queued/running jobs reserve their exact windows across recipe revisions so
    concurrent work cannot cut the same source position. Every queued, running
    or completed cut also reserves its exact time frame
    (``masterSha:startMs:durationMs``) for every recipe revision and library
    version that contains the same master bytes: a new recipe re-treats fresh
    time frames instead of re-cutting the ones already delivered. Failed jobs
    release their windows.

    The second value says when each time frame was last cut (its job's
    completedAt, else createdAt; archived cuts keep it as ``usedAt``), so
    plan_source_cuts can vary each re-cut against the most recent ones and
    spread unused cuts away from recent ones. Eligibility still refuses every
    overlap, regardless of that timestamp. A cut without a time counts as the
    oldest for variety only.
    """
    master_shas = {master.sha256 for master in source_recipe.masters}
    slots: set[str] = set()
    history: dict[str, CutUse] = {}

    def remember(frame: str, use: CutUse) -> None:
        known = history.get(frame)
        if known is None or (use.at, use.order) > (known.at, known.order):
            history[frame] = use

    for job in store.get("jobs", {}).values():
        if (
            not isinstance(job, dict)
            or job.get("sourceKind") != "dossier_source_dna"
            or job.get("status") not in SOURCE_DNA_UNAVAILABLE_STATUSES
        ):
            continue
        same_library_slot = (
            job.get("sourceLibraryId") == source_recipe.source_library_id
            and job.get("sourceLibraryHash") == source_recipe.source_library_hash
            and (
                job.get("status") != "completed"
                or job.get("recipeVersion") == recipe_version
            )
        )
        used_at = cut_use_time(job.get("completedAt") or job.get("createdAt"))
        for order, cut in enumerate(job.get("sourceCuts", [])):
            if not isinstance(cut, dict):
                continue
            slot_id = cut.get("slotId")
            if same_library_slot and isinstance(slot_id, str) and slot_id:
                slots.add(slot_id)
            master_sha = cut.get("masterSha256")
            start_ms, duration_ms = cut.get("startMs"), cut.get("durationMs")
            if (
                master_sha in master_shas
                and type(start_ms) is int and type(duration_ms) is int
            ):
                frame = f"{master_sha}:{start_ms}:{duration_ms}"
                slots.add(frame)
                remember(frame, CutUse(used_at, order))
    # Archived completed source cuts keep their permanent reservations. The
    # exact time frame is reserved forever; the library slot id stays reserved
    # only across the same recipe revision (mirroring the live rule).
    for cut in compaction.read_archive_index(store).get("sourceDnaCuts", []):
        if not isinstance(cut, dict):
            continue
        same_library_slot = (
            cut.get("sourceLibraryId") == source_recipe.source_library_id
            and cut.get("sourceLibraryHash") == source_recipe.source_library_hash
            and cut.get("recipeVersion") == recipe_version
        )
        slot_id = cut.get("slotId")
        if same_library_slot and isinstance(slot_id, str) and slot_id:
            slots.add(slot_id)
        master_sha = cut.get("masterSha256")
        start_ms, duration_ms = cut.get("startMs"), cut.get("durationMs")
        if (
            master_sha in master_shas
            and type(start_ms) is int and type(duration_ms) is int
        ):
            frame = f"{master_sha}:{start_ms}:{duration_ms}"
            slots.add(frame)
            order = cut.get("cutIndex")
            remember(frame, CutUse(
                cut_use_time(cut.get("usedAt")),
                order if type(order) is int else 0,
            ))
    return slots, history


PHOTO_FAILURE_COOLDOWN_SECONDS = 30 * 60


def _photo_jobs_paused(store: dict[str, Any], recipe: Any, page_id: str) -> bool:
    """Infer a temporary page pause from existing terminal photo-job markers.

    Two consecutive failures pause admissions until a later success or thirty
    minutes after the latest failure. No durable breaker state or schema is
    added. Cancelled/active/nonphoto/foreign-page jobs and legacy rows without
    a photo plan list do not count.
    """
    if getattr(recipe, "format_slug", None) not in IMAGE_VIDEO_FORMATS:
        return False
    terminals = []
    for job in store.get("jobs", {}).values():
        if (not isinstance(job, dict)
                or job.get("pageId") != page_id
                or job.get("sourceKind") != "syzygy_slideshow"
                or job.get("status") not in {"failed", "completed"}
                or not isinstance(job.get("slideshowPlan"), list)
                or not any(isinstance(plan, dict) and isinstance(plan.get("photoPlan"), dict)
                           for plan in job.get("slideshowPlan", []))):
            continue
        stamped = compaction.terminal_timestamp(job)
        if stamped is not None:
            terminals.append((stamped.timestamp(), job.get("status")))
    terminals.sort(key=lambda row: row[0], reverse=True)
    paused = (len(terminals) >= 2
              and all(status == "failed" for _, status in terminals[:2])
              and datetime.now(timezone.utc).timestamp() - terminals[0][0]
                  < PHOTO_FAILURE_COOLDOWN_SECONDS)
    if paused:
        log.warning("photo_jobs_paused page=%s cooldown_seconds=%s last_failure=%s",
                    page_id, PHOTO_FAILURE_COOLDOWN_SECONDS, terminals[0][0])
    return paused


def _slideshow_unavailable_signatures(
    store: dict[str, Any], recipe: Any, page_id: str,
) -> set[str]:
    """Reserve every slideshow plan that may already have crossed the API."""
    signatures: set[str] = set()
    photo_recipe = getattr(recipe, "format_slug", None) in IMAGE_VIDEO_FORMATS
    if photo_recipe:
        for record in _photo_reservations(store).values():
            receipt = _photo_reservation_receipt(record)
            if receipt["pageId"] == page_id and receipt["sourceLibraryId"] == recipe.library_id:
                signatures.add(receipt["photoPlan"]["signature"])
    for job in store.get("jobs", {}).values():
        if (
            not isinstance(job, dict)
            or job.get("sourceKind") != "syzygy_slideshow"
            or job.get("pageId") != page_id
            or job.get("sourceLibraryId") != recipe.library_id
        ):
            continue
        for plan in compaction.slideshow_reserved_plans(job):
            signature = plan.get("signature") if isinstance(plan, dict) else None
            if isinstance(signature, str) and re.fullmatch(r"[0-9a-f]{64}", signature):
                signatures.add(signature)
    # Archived slideshow plans keep their permanent reservations.
    for entry in compaction.read_archive_index(store).get("slideshow", []):
        if photo_recipe and (
            not isinstance(entry, dict)
            or not isinstance(entry.get("pageId"), str) or not entry["pageId"]
            or not isinstance(entry.get("sourceLibraryId"), str) or not entry["sourceLibraryId"]
        ):
            raise ValueError("slideshow_archive_scope_invalid")
        if not isinstance(entry, dict):
            continue
        signature = entry.get("signature")
        if photo_recipe and (
            not isinstance(signature, str)
            or not re.fullmatch(r"[0-9a-f]{64}", signature)
        ):
            raise ValueError("slideshow_archive_signature_invalid")
        if entry.get("pageId") == page_id and entry.get("sourceLibraryId") == recipe.library_id:
            if isinstance(signature, str) and re.fullmatch(r"[0-9a-f]{64}", signature):
                signatures.add(signature)
    return signatures


def _photo_reservations(store: dict[str, Any]) -> dict[str, Any]:
    reservations = store.get(_PHOTO_RESERVATIONS_KEY, {})
    if not isinstance(reservations, dict):
        raise HTTPException(status_code=503, detail="photo reservation history unavailable")
    return reservations


def _photo_reservation_receipt(record: Any) -> dict[str, Any]:
    receipt = record.get("receipt") if isinstance(record, dict) else None
    plan = receipt.get("photoPlan") if isinstance(receipt, dict) else None
    signature = plan.get("signature") if isinstance(plan, dict) else None
    if (
        not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{64}", signature)
        or receipt.get("schema") != _PHOTO_RESERVATION_SCHEMA
        or not all(isinstance(receipt.get(key), str) and receipt[key] for key in (
            "reservationId", "pageId", "recipeId", "recipeVersion",
            "recipeSpecHash", "masterPagesHash", "sourceLibraryId", "librarySnapshotHash",
        ))
        or plan.get("pageId") != receipt["pageId"]
        or plan.get("libraryId") != receipt["sourceLibraryId"]
    ):
        raise HTTPException(status_code=503, detail="photo reservation history unavailable")
    try:
        if image_video_plan_signature(plan) != signature:
            raise ValueError("photo reservation signature mismatch")
    except (KeyError, TypeError, ValueError) as error:
        raise HTTPException(status_code=503, detail="photo reservation history unavailable") from error
    return receipt


def _curated_used_windows(
    store: dict[str, Any], recipe: Any, page_id: str,
) -> dict[str, list[tuple[float, float]]] | object | None:
    """Clip seconds already used by this page's reserved slideshow plans.

    None for pages outside CURATED_FRESH_FOOTAGE_PAGES (signature-only, as before).
    A curated plan keeps its exact windows. A plan known only by its media keys
    (archived or generic) marks each whole clip as used. Reserved history that
    cannot be read that way fails closed: UNREADABLE_CURATED_HISTORY, so the
    page is offered nothing (curated_history_unreadable) instead of a cut that
    may repeat footage.
    """
    if page_id not in CURATED_FRESH_FOOTAGE_PAGES:
        return None
    used: dict[str, list[tuple[float, float]]] = {}

    def remember(plan: Any) -> bool:
        spans = curated_history_spans(plan)
        if spans is None:
            return False
        for key, start, end in spans:
            used.setdefault(key, []).append((start, end))
        return True

    try:
        for job in store.get("jobs", {}).values():
            if (
                isinstance(job, dict)
                and job.get("sourceKind") == "syzygy_slideshow"
                and job.get("pageId") == page_id
                and job.get("sourceLibraryId") == recipe.library_id
            ):
                for plan in compaction.slideshow_reserved_plans(job):
                    if not remember(plan):
                        return UNREADABLE_CURATED_HISTORY
        # A missing index means nothing archived yet; anything present that
        # is not a dict (null included) is unreadable.
        archived = compaction.read_archive_index(store).get("slideshow", [])
    except (compaction.ArchiveIndexUnreadable, AttributeError, TypeError, ValueError):
        return UNREADABLE_CURATED_HISTORY
    if not isinstance(archived, list):
        return UNREADABLE_CURATED_HISTORY
    for entry in archived:
        if not isinstance(entry, dict):
            # Its page cannot be told, so it may be this page's footage.
            return UNREADABLE_CURATED_HISTORY
        if (
            entry.get("pageId") == page_id
            and entry.get("sourceLibraryId") == recipe.library_id
            and not remember(entry)
        ):
            return UNREADABLE_CURATED_HISTORY
    return used


def _generic_clean_video_reserved_media(
    store: dict[str, Any], recipe: Any, page_id: str,
) -> tuple[set[str], bool]:
    """Return reserved keys and whether an opaque legacy plan makes reuse uncertain."""
    keys: set[str] = set()
    opaque = False

    def remember(plan: dict[str, Any]) -> None:
        nonlocal opaque
        signature = plan.get("signature")
        if not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{64}", signature):
            return
        media_keys = plan.get("mediaKeys")
        if (
            isinstance(media_keys, list)
            and media_keys
            and all(isinstance(key, str) and key for key in media_keys)
            and len(set(media_keys)) == len(media_keys)
            and signature == hashlib.sha256(json.dumps(
                {"templateSlug": plan.get("templateSlug"), "mediaKeys": media_keys},
                sort_keys=True, separators=(",", ":"),
            ).encode()).hexdigest()
        ):
            keys.update(media_keys)
        else:
            opaque = True

    for job in store.get("jobs", {}).values():
        if (
            isinstance(job, dict)
            and job.get("sourceKind") == "syzygy_slideshow"
            and job.get("pageId") == page_id
            and job.get("sourceLibraryId") == recipe.library_id
        ):
            for plan in compaction.slideshow_reserved_plans(job):
                if isinstance(plan, dict):
                    remember(plan)
    for entry in compaction.read_archive_index(store).get("slideshow", []):
        if (
            isinstance(entry, dict)
            and entry.get("pageId") == page_id
            and entry.get("sourceLibraryId") == recipe.library_id
        ):
            remember(entry)
    return keys, opaque


def _generated_unavailable_prompts(
    store: dict[str, Any], recipe: Any, page_id: str,
) -> tuple[set[str], set[str]]:
    """Reserve approved prompts only while generation is in flight.

    A completed prompt may generate fresh media again; prompt text is not a
    delivered asset. Existing job idempotency and output-byte admission still
    prevent replaying completed work as a new delivery. Active hashes remain
    reserved across recipe revisions, while legacy slot identities are scoped
    to their original catalog family.
    """
    hashes: set[str] = set()
    slot_signatures: set[str] = set()
    for job in store.get("jobs", {}).values():
        if (
            not isinstance(job, dict)
            or job.get("sourceKind") != "generated"
            or job.get("pageId") != page_id
            or job.get("status") not in GENERATION_ACTIVE_STATUSES
        ):
            continue
        for item in job.get("promptPlan", []):
            digest = item.get("promptHash") if isinstance(item, dict) else None
            if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
                hashes.add(digest)
        # Older jobs carried selected slot values on their clips. Preserve
        # those reservations while the job is active without reconstructing
        # or persisting raw prompt text.
        for clip in job.get("clips", []):
            if not isinstance(clip, dict):
                continue
            digest = clip.get("promptHash")
            if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
                hashes.add(digest)
            if (
                job.get("promptCatalogHash") == recipe.prompt_catalog_hash
                and job.get("family") == recipe.family_name
                and job.get("providerModel") == recipe.provider_model
            ):
                slots = clip.get("promptSlots")
                if isinstance(slots, dict) and all(
                    isinstance(key, str) and isinstance(value, str)
                    for key, value in slots.items()
                ):
                    slot_signatures.add(json.dumps(
                        slots, sort_keys=True, separators=(",", ":"),
                    ))
    return hashes, slot_signatures


def _generated_capability_quantity(
    store: dict[str, Any], recipe: Any, page_id: str,
    master_pages: dict[str, Any],
) -> int:
    """Advertise only fresh output the current recipe can reserve now."""
    unavailable_hashes, unavailable_slots = _generated_unavailable_prompts(
        store, recipe, page_id,
    )
    available_calls = len(plan_prompt_combinations(
        recipe,
        f"capability:{page_id}:{recipe.prompt_catalog_hash}:{recipe.family_name}",
        recipe.planned_provider_calls(MAX_CAPABILITY_QUANTITY),
        unavailable_hashes,
        unavailable_slots,
    ))
    fresh_capacity = min(
        MAX_CAPABILITY_QUANTITY,
        available_calls * recipe.clips_per_generation,
    )
    recovery_capacity = 0
    if (
        recipe.recipe_id == TRUCK_RECIPE_ID
        and str(master_pages.get("contentNiche") or "").strip().upper() == "TRUCK"
    ):
        recovery_limit = recipe.planned_provider_calls(MAX_CAPABILITY_QUANTITY)
        recovery_capacity = min(
            MAX_CAPABILITY_QUANTITY,
            len(_truck_master_candidates(
                store, page_id, recovery_limit,
                content_engine="ai_video",
                recipe_id=recipe.recipe_id,
                generation_recipe=recipe,
            )) * recipe.clips_per_generation,
        )
    return max(fresh_capacity, recovery_capacity)


def _truck_master_candidates(
    store: dict[str, Any], page_id: str, limit: int, *,
    content_engine: str, recipe_id: str, generation_recipe: Any,
) -> list[dict[str, Any]]:
    """Return durable, unused, current-authority truck masters for re-cropping.

    A completed recovery reserves its exact masters permanently. Active
    recoveries reserve them against concurrent replenishment. A failed recovery
    releases its masters only when it has no clips that the artifact API can expose.
    A landscape file alone is not enough: the producing job must match the
    selected profile, recipe, prompt catalog, executor and provider
    model. This prevents old-model or old-prompt renders from silently becoming
    new five-crop deliveries after the page's creative authority changes. The
    source files are checked again, byte-for-byte, by the recovery runner.
    Applied-video evidence must bind the producer and match the requested
    grade, speed and crop; caption-only recipe changes still permit reuse.
    """
    # Recovery always re-cuts five sibling crops. A recipe that no longer asks
    # for five crops per render (e.g. Dossier crop_mode "none") must get fresh
    # renders instead.
    if generation_recipe.clips_per_generation != CROP_MODE_CLIPS[TRUCK_CROP_MODE]:
        return []
    reserved: set[str] = set()
    jobs = store.get("jobs", {})
    archive_index = compaction.read_archive_index(store)
    for job in jobs.values():
        if (
            not isinstance(job, dict)
            or job.get("sourceKind") != "truck_master_recovery"
        ):
            continue
        reserved.update(compaction.truck_recovery_reserved_masters(job))
    # Archived completed recoveries reserve their masters permanently.
    for sha256 in archive_index.get("truckRecoveryMasters", []):
        if isinstance(sha256, str) and re.fullmatch(r"[0-9a-f]{64}", sha256):
            reserved.add(sha256)

    candidates: list[dict[str, Any]] = []
    seen = set(reserved)
    profile_pins = {
        "engine": content_engine,
        "formatContractVersion": generation_recipe.format_contract_version,
        "executorVersion": generation_recipe.executor_version,
        "promptCatalogHash": generation_recipe.prompt_catalog_hash,
        "family": generation_recipe.family_name,
        "providerModel": generation_recipe.provider_model,
        "materialSource": generation_recipe.material_source,
        "assetType": generation_recipe.asset_type,
    }
    legacy_archive_pins = {
        key: profile_pins[key]
        for key in (
            "engine", "formatContractVersion", "executorVersion",
            "promptCatalogHash", "providerModel",
        )
    }

    def profile_matches(job: dict[str, Any]) -> bool:
        if job_profile_authority_matches(
            job, generation_recipe.engine_profile_hash, profile_pins,
        ):
            return True
        # Archive indexes written before profile-scoped pins omit family,
        # materialSource, assetType, and engineProfileHash. The retained
        # selected-profile pins still establish the producing authority; an
        # unrelated registry member must not invalidate an otherwise matching
        # paid master. Full legacy jobs use the richer pins above.
        return (
            job.get("engineProfileHash") is None
            and job_profile_authority_matches(
                job, generation_recipe.engine_profile_hash, legacy_archive_pins,
            )
        )

    # Archived completed generated truck renders remain live re-crop candidates
    # (full manifests preserved in the index); include them in the ordered scan.
    ordered_jobs = sorted(
        [job for job in jobs.values() if isinstance(job, dict)]
        + [job for job in archive_index.get("truckCandidateJobs", []) if isinstance(job, dict)],
        key=lambda job: (str(job.get("createdAt") or ""), str(job.get("jobId") or "")),
    )
    for job in ordered_jobs:
        if (
            job.get("pageId") != page_id
            or job.get("sourceKind") != "generated"
            or job.get("status") != "completed"
            or job.get("engine") != content_engine
            or job.get("recipeId") != recipe_id
            or not profile_matches(job)
            or job.get("formatContractVersion") != generation_recipe.format_contract_version
            or job.get("executorVersion") != generation_recipe.executor_version
            or job.get("promptCatalogHash") != generation_recipe.prompt_catalog_hash
            or job.get("family") not in (None, generation_recipe.family_name)
            or job.get("providerModel") != generation_recipe.provider_model
            or job.get("materialSource") not in (None, generation_recipe.material_source)
            or job.get("assetType") not in (None, generation_recipe.asset_type)
            or not isinstance(job.get("artifactRoot"), str)
        ):
            continue
        root = Path(job["artifactRoot"]).resolve()
        for clip in job.get("clips", []):
            if not isinstance(clip, dict) or isinstance(clip.get("delivery"), dict):
                continue
            rel_path = clip.get("path")
            sha256 = clip.get("sha256")
            byte_count = clip.get("bytes")
            source = clip.get("source")
            if (
                not isinstance(rel_path, str)
                or re.search(r"_crop[0-9]+\.mp4$", rel_path)
                or not isinstance(sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", sha256)
                or sha256 in seen
                or not isinstance(byte_count, int)
                or byte_count <= 0
                or not isinstance(source, dict)
                or source.get("pageId") != page_id
                or source.get("recipeId") != recipe_id
                or str(source.get("contentNiche") or "").strip().upper() != "TRUCK"
                or source.get("contentEngine") != content_engine
                or not isinstance(clip.get("sourceTreatment"), dict)
                or not recovery_treatment_matches(
                    clip["sourceTreatment"], job, sha256,
                    generation_recipe.recipe_spec["renderTreatment"],
                )
            ):
                continue
            full = (root / rel_path).resolve()
            if (
                root not in full.parents
                or not full.is_file()
                or full.stat().st_size != byte_count
                or not _is_exact_16x9_video(full)
            ):
                continue
            candidates.append({
                "sourceJobId": job.get("jobId"),
                "artifactRoot": str(root),
                "path": rel_path,
                "sha256": sha256,
                "bytes": byte_count,
                "source": source,
                "sourceTreatment": clip["sourceTreatment"],
            })
            seen.add(sha256)
            if len(candidates) >= limit:
                return candidates
    return candidates


def _is_exact_16x9_video(path: Path) -> bool:
    try:
        completed = subprocess.run(
            [
                "ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "csv=p=0",
                str(path),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
        parts = completed.stdout.strip().split(",")
        if completed.returncode != 0 or len(parts) != 2:
            return False
        width, height = int(parts[0]), int(parts[1])
        return width > height > 0 and abs((width / height) - (16 / 9)) <= 0.05
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _registered_recipe(project: str) -> dict[str, Any] | None:
    for recipe in _registered_recipes():
        if recipe["recipeId"] == project:
            return recipe
    return None


def _dossier_source_recipe(publication: dict[str, Any] | None, refusal_reasons: list[str] | None = None):
    if publication is None:
        return None
    return resolve_source_recipe(
        publication,
        base_recipe_lookup=_registered_recipe,
        refusal_reasons=refusal_reasons,
    )


def _dossier_source_refusal_reasons(publication: dict[str, Any] | None) -> list[str]:
    """The named reasons a publication's source recipe is refused (may be [])."""
    reasons: list[str] = []
    if publication is not None:
        resolve_source_recipe(
            publication, base_recipe_lookup=_registered_recipe, refusal_reasons=reasons,
        )
    return reasons


def _claim_unique_generated_clip(
    job_id: str, manifest: dict[str, Any],
) -> None:
    """Reject reused bytes, active prompt collisions, and within-job repeats."""
    digest = manifest.get("sha256")
    prompt_hash = manifest.get("promptHash")
    generation_index = manifest.get("generationIndex")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise RuntimeError("generated_artifact_identity_invalid")
    if (
        not isinstance(prompt_hash, str)
        or not re.fullmatch(r"[0-9a-f]{64}", prompt_hash)
        or not isinstance(generation_index, int)
        or isinstance(generation_index, bool)
        or generation_index < 0
    ):
        raise RuntimeError("generated_prompt_identity_invalid")
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store.get("jobs", {}).get(job_id)
        if not isinstance(job, dict) or job.get("status") not in GENERATION_ACTIVE_STATUSES:
            raise RuntimeError("generated_job_not_active")
        page_id = job.get("pageId")
        archive_index = compaction.read_archive_index(store)
        if digest in (archive_index.get("usedClipSha256") or {}).get(page_id, []):
            # Delivered bytes never expire: an archived completed job still
            # reserves its exact sha256 against replay as a new delivery.
            raise RuntimeError("duplicate_generated_artifact")
        for other in store.get("jobs", {}).values():
            if (
                not isinstance(other, dict)
                or other.get("pageId") != page_id
                or other.get("status") not in SOURCE_DNA_UNAVAILABLE_STATUSES
            ):
                continue
            for clip in other.get("clips", []):
                if not isinstance(clip, dict):
                    continue
                if clip.get("sha256") == digest:
                    raise RuntimeError("duplicate_generated_artifact")
                if (
                    other.get("jobId") != job_id
                    and other.get("status") in GENERATION_ACTIVE_STATUSES
                    and clip.get("promptHash") == prompt_hash
                ):
                    raise RuntimeError("duplicate_generated_prompt")
                if (
                    other.get("jobId") == job_id
                    and clip.get("promptHash") == prompt_hash
                    and clip.get("generationIndex") != generation_index
                ):
                    raise RuntimeError("duplicate_generated_prompt")
        job.setdefault("clips", []).append(manifest)
        _save_jobs(store)


def _claim_unique_slideshow_clip(
    job_id: str, manifest: dict[str, Any], plan_signature: str,
    expected_attempt: str | None = None, expected_runtime: str | None = None,
) -> None:
    """Atomically admit one fresh render for one reserved slideshow plan."""
    digest = manifest.get("sha256")
    if (
        not isinstance(digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
        or not isinstance(plan_signature, str)
        or not re.fullmatch(r"[0-9a-f]{64}", plan_signature)
    ):
        raise RuntimeError("slideshow_artifact_identity_invalid")
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store.get("jobs", {}).get(job_id)
        if (not isinstance(job, dict) or job.get("status") not in GENERATION_ACTIVE_STATUSES
                or (expected_attempt is not None and
                    (job.get("sourceKind") != "syzygy_slideshow" or not _has_slideshow_runner_claim(job)
                     or job.get("slideshowAttemptId") != expected_attempt or job.get("runtimeId") != expected_runtime))):
            raise RuntimeError("slideshow_job_not_active")
        page_id = job.get("pageId")
        archive_index = compaction.read_archive_index(store)
        if digest in (archive_index.get("usedClipSha256") or {}).get(page_id, []):
            raise RuntimeError("duplicate_slideshow_artifact")
        for entry in archive_index.get("slideshow", []):
            if (
                isinstance(entry, dict)
                and entry.get("pageId") == page_id
                and entry.get("signature") == plan_signature
            ):
                raise RuntimeError("duplicate_slideshow_plan")
        for other in store.get("jobs", {}).values():
            if (
                not isinstance(other, dict)
                or other.get("pageId") != page_id
                or (other.get("status") not in SOURCE_DNA_UNAVAILABLE_STATUSES
                    and not (other.get("sourceKind") == "syzygy_slideshow" and other.get("clips")))
            ):
                continue
            for clip in other.get("clips", []):
                if not isinstance(clip, dict):
                    continue
                source = clip.get("source")
                if clip.get("sha256") == digest:
                    raise RuntimeError("duplicate_slideshow_artifact")
                if (
                    other.get("jobId") != job_id
                    and isinstance(source, dict)
                    and source.get("planSignature") == plan_signature
                ):
                    raise RuntimeError("duplicate_slideshow_plan")
        job.setdefault("clips", []).append(manifest)
        _save_jobs(store)
