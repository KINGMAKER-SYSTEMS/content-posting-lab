"""Control Plane media paths, manifests and source-master cache."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from routers.control_plane_roster import _current_master_pages_intent
from services import clip_similarity
from services import job_store_compaction as compaction
from services.clip_transforms import transforms_from_manifest
from services.control_plane_job_store import _load_jobs, GENERATION_ACTIVE_STATUSES
from services.control_plane_source_imports import terminate_import_process_group
from services.ffmpeg import FrameGeometryUnavailable, probe_display_size
from services.master_pages_contract import exact_intent
from services.owned_import_process import create_import_subprocess
from services.page_frame import resolved_frame, VERTICAL_FRAME
from services.source_dna_registry import source_dna_master_hashes


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


log = logging.getLogger("control_plane")


# Same rule for the originality provenance (gap G39): the Worker's artifact
# source allow-list (contentLabClient.js ARTIFACT_SOURCE_DNA_FIELDS /
# ARTIFACT_SOURCE_DNA_MASTER_FIELDS / ARTIFACT_SOURCE_DNA_CUT_FIELDS) does
# not yet carry `source.master.origin` (o-origin-restore) or `source.recipe`
# (a SIBLING of master/cutWindow, agreed with originality and growth-brain's
# g-worker-allow-origin-1028 Worker train), so both go on the wire only once
# this flag is set. Flag off, receipts keep exactly the base baa2106 key
# sets — cutWindow keeps EXACTLY the Worker's five cut fields in every mode —
# (tests/test_cut_window_recipe.py pins both sides), and slot-source
# regeneration compares master lineage under the same gate.
ADVERTISE_ORIGIN_ENV = "CONTENT_LAB_ADVERTISE_ORIGIN"


def advertise_origin() -> bool:
    """True only when the Worker accepts origin/recipe provenance fields."""
    return _env_flag(ADVERTISE_ORIGIN_ENV)


_source_cache_locks: dict[str, asyncio.Lock] = {}
# Persistent source-master cache (_generation_root()/_source_dna) byte ceiling.
# Every previously-unseen master is os.replace()d in forever; without a budget
# the Railway volume fills monotonically. Two 20 GB masters plus headroom is a
# safe default; operators may lower it to match a smaller volume.
_DEFAULT_SOURCE_DNA_CACHE_BYTES = 50 * 1024 * 1024 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _generation_root_path() -> Path:
    configured = os.environ.get("CONTENT_LAB_GENERATION_ROOT", "").strip()
    if configured:
        root = Path(configured).resolve()
    else:
        from services.roster import ROSTER_PATH
        root = (ROSTER_PATH.parent / "control_plane_generated").resolve()
    return root


def _generation_root() -> Path:
    root = _generation_root_path()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def _job_matches_current_master_pages(job: dict[str, Any]) -> bool:
    """Recheck the job's exact page strategy immediately before media work."""
    page_id = job.get("pageId")
    if not isinstance(page_id, str):
        return False
    intent = exact_intent(
        job.get("masterPages"), job.get("masterPagesHash"),
        expected_page_id=page_id,
    )
    if intent is None:
        return False
    current = _current_master_pages_intent(page_id, intent)
    return current == (intent, job.get("masterPagesHash"))


def _generated_manifest(job_root: Path, path: Path) -> dict[str, Any]:
    root = job_root.resolve()
    full = path.resolve()
    if root not in full.parents or not full.is_file():
        raise RuntimeError("generated artifact escaped its job root")
    size = full.stat().st_size
    if size <= 0:
        raise RuntimeError("generated artifact is empty")
    return {
        "path": str(full.relative_to(root)),
        "name": full.name,
        "sha256": _sha256(full),
        "bytes": size,
    }


def _source_media_origin() -> str:
    value = os.environ.get("CONTENT_LAB_CONTROL_PLANE_ORIGIN", "").strip().rstrip("/")
    parsed = urlparse(value)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError("source_dna_control_plane_origin_unavailable")
    return value


def _source_artifact_origin() -> str:
    value = os.environ.get("CONTENT_LAB_PUBLIC_ORIGIN", "").strip()
    try:
        parsed = urlparse(value)
        hostname = parsed.hostname
        parsed.port  # Validate a supplied port even though it is not otherwise used.
    except ValueError as error:
        raise RuntimeError("source_import_public_origin_unavailable") from error
    if (
        parsed.scheme != "https"
        or not hostname
        or any(char.isspace() for char in value)
        or parsed.netloc.endswith(":")
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError("source_import_public_origin_unavailable")
    return value.rstrip("/")


def _source_dna_cache_budget() -> int:
    """Byte ceiling for ``_source_dna/``. Env override, clamped to positive."""
    raw = os.environ.get("CONTENT_LAB_SOURCE_DNA_CACHE_BYTES", "").strip()
    if raw:
        try:
            budget = int(raw)
        except ValueError:
            budget = _DEFAULT_SOURCE_DNA_CACHE_BYTES
        if budget > 0:
            return budget
    return _DEFAULT_SOURCE_DNA_CACHE_BYTES


def _source_dna_active_master_hashes() -> set[str]:
    """Masters still referenced by queued/running source jobs (may yet be cut).

    A master with no active job and no local manifest is obsolete: it can only
    be re-created by re-downloading, so it is the eviction candidate set.
    """
    hashes: set[str] = set()
    try:
        store = _load_jobs()
    except Exception:
        return hashes
    for job in store.get("jobs", {}).values():
        if not isinstance(job, dict):
            continue
        if job.get("sourceKind") != "dossier_source_dna":
            continue
        if job.get("status") not in GENERATION_ACTIVE_STATUSES:
            continue
        for cut in job.get("sourceCuts") or []:
            if isinstance(cut, dict) and isinstance(cut.get("masterSha256"), str):
                hashes.add(cut["masterSha256"])
    return hashes


def _evict_source_dna_cache(
    cache_root: Path,
    pinned: set[str],
    *,
    reserve_bytes: int = 0,
) -> None:
    """Atomically evict oldest unreferenced masters until the cache fits budget.

    Reference-aware: files whose name (a SHA256) is pinned are never removed.
    Deletion is oldest-first by mtime so a just-installed master (which is also
    pinned by its active job) is doubly safe. Best-effort per file: one locked
    or unreadable entry must not stop the rest of the sweep.
    """
    budget = _source_dna_cache_budget()
    entries: list[tuple[int, int, Path]] = []
    for path in cache_root.glob("*.mp4"):
        try:
            stat = path.stat()
        except OSError:
            continue
        if path.is_file():
            entries.append((stat.st_mtime_ns, stat.st_size, path))
    entries.sort()
    total = sum(size for _mtime, size, _path in entries)
    for _mtime, size, path in entries:
        if total + reserve_bytes <= budget:
            break
        if path.name[:-4] in pinned:
            continue
        try:
            path.unlink()
        except FileNotFoundError:
            total -= size
        except OSError:
            continue
        else:
            total -= size


async def _cached_source_master(page_id: str, master: Any, job_id: str) -> Path:
    cache_root = (_generation_root() / "_source_dna").resolve()
    cache_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = cache_root / f"{master.sha256}.mp4"
    lock = _source_cache_locks.setdefault(master.sha256, asyncio.Lock())
    async with lock:
        def _pins_and_cache_hit() -> tuple[set[str], bool]:
            # Decodes the whole job store and stats the cache: off the loop.
            pins = (_source_dna_active_master_hashes()
                    | source_dna_master_hashes() | {master.sha256})
            hit = target.is_file() and target.stat().st_size == master.bytes
            return pins, hit

        pinned, size_matches = await asyncio.to_thread(_pins_and_cache_hit)
        if (
            size_matches
            and await asyncio.to_thread(_sha256, target) == master.sha256
        ):
            await asyncio.to_thread(_evict_source_dna_cache, cache_root, pinned)
            return target
        await asyncio.to_thread(
            _evict_source_dna_cache, cache_root, pinned, reserve_bytes=master.bytes,
        )
        partial = cache_root / f".{master.sha256}.{job_id}.part"
        partial.unlink(missing_ok=True)
        url = (
            f"{_source_media_origin()}/api/control-plane/v1/pages/"
            f"{quote(page_id, safe='')}/dossier-ingredient-media/source/{master.sha256}"
        )
        digest = hashlib.sha256()
        byte_count = 0
        try:
            timeout = httpx.Timeout(connect=10, read=120, write=30, pool=10)
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
                async with client.stream("GET", url) as response:
                    if response.status_code != 200:
                        raise RuntimeError("source_dna_master_unavailable")
                    content_length = response.headers.get("content-length")
                    if content_length is not None and content_length != str(master.bytes):
                        raise RuntimeError("source_dna_master_size_mismatch")
                    with partial.open("xb") as handle:
                        async for chunk in response.aiter_bytes(1024 * 1024):
                            byte_count += len(chunk)
                            if byte_count > master.bytes:
                                raise RuntimeError("source_dna_master_size_mismatch")
                            digest.update(chunk)
                            handle.write(chunk)
                        handle.flush()
                        os.fsync(handle.fileno())
            if byte_count != master.bytes or digest.hexdigest() != master.sha256:
                raise RuntimeError("source_dna_master_hash_mismatch")
            os.replace(partial, target)
            _evict_source_dna_cache(cache_root, pinned)
            return target
        finally:
            partial.unlink(missing_ok=True)


async def _thumbnail_manifest(job_root: Path, video: Path, index: int) -> dict[str, Any]:
    thumbnail_root = job_root / "thumbnails"
    thumbnail_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = thumbnail_root / f"{index:04d}.jpg"
    deadline = asyncio.get_running_loop().time() + 30
    process = await create_import_subprocess(
        "ffmpeg", "-y", "-loglevel", "error", "-ss", "0.25", "-i", str(video),
        "-frames:v", "1", "-vf", "scale=360:-2", str(target),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        _, stderr = await asyncio.wait_for(process.communicate(), timeout=max(0, deadline - asyncio.get_running_loop().time()))
    except (asyncio.CancelledError, TimeoutError):
        await terminate_import_process_group(process)
        raise
    if process.returncode != 0 or not target.is_file() or target.stat().st_size <= 0:
        raise RuntimeError(f"thumbnail_generation_failed:{stderr.decode(errors='replace')[-120:]}")
    return _generated_manifest(job_root, target)


def _source_provenance(job: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    master = job["masterPages"]
    return {
        **base,
        "pageId": job["pageId"],
        "masterPagesHash": job["masterPagesHash"],
        "contentNiche": master["contentNiche"],
        "contentEngine": master["contentEngine"],
        "vaultUrl": master["vaultUrl"],
    }


async def _page_frame_cut_kwargs(render_treatment: dict[str, Any], source: Path) -> dict[str, Any]:
    """Band-aware cut arguments for a framed page; none at all for a 9:16 page.

    The frame and frameFit come from the locked recipe's render treatment.
    fit contains the source window, so it needs the display size the cut's
    filters will see; fill uses ffmpeg's own scale arithmetic and needs no
    probe. When ffprobe cannot prove that size the clip is cut fill (logged),
    never a failed job. A 9:16 page passes nothing, so its cut call is exactly
    today's.
    """
    frame, fit = resolved_frame(render_treatment)
    if frame == VERTICAL_FRAME or "frameFit" not in render_treatment:
        return {}
    if fit == "fit":
        try:
            return {"page_frame": frame, "frame_fit": fit, "source_size": await probe_display_size(source)}
        except FrameGeometryUnavailable as error:
            log.warning("page frame %s: cutting %s fill, its display size is unavailable (%s)",
                        frame, Path(source).name, error.reason)
    return {"page_frame": frame, "frame_fit": "fill"}


async def _video_geometry(path: Path) -> tuple[int, int]:
    process = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "csv=p=0",
        str(path), stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    stdout, _ = await process.communicate()
    parts = stdout.decode().strip().split(",")
    if process.returncode != 0 or len(parts) != 2:
        raise RuntimeError("truck_master_geometry_unavailable")
    width, height = int(parts[0]), int(parts[1])
    if width <= height or abs((width / height) - (16 / 9)) > 0.05:
        raise RuntimeError("truck_master_not_16x9")
    return width, height


async def _video_geometry_for_delivery(path: Path) -> tuple[int, int]:
    process = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "csv=p=0",
        str(path), stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    stdout, _ = await process.communicate()
    parts = stdout.decode().strip().split(",")
    if process.returncode != 0 or len(parts) != 2:
        raise RuntimeError("truck_crop_geometry_unavailable")
    width, height = int(parts[0]), int(parts[1])
    if width <= 0 or height <= 0 or abs((width / height) - (9 / 16)) > 0.003:
        raise RuntimeError("truck_crop_not_9x16")
    return width, height


def _latest_page_cut(page_id: str, job_id: str, jobs: dict | None = None,
                     archived_cut: dict | None = None) -> dict | None:
    """This page's most recent delivered source cut (its manifest), or None.

    Live candidates and the archived seed compete under the SAME total order
    (services/job_store_compaction.py cut_is_newer): the later completedAt
    wins and, on a tie, the cut inserted first (smallest durable insertSeq), which is
    the answer this scan always gave from dict order, now the same whichever
    of the tied cuts was archived.

    ``archived_cut`` is the page's compact index entry for cuts already
    archived out of the store (``archiveIndex["latestSourceCut"][page_id]``,
    folded by services/job_store_compaction.py with the same order). It
    carries the exact fields this function's readers use. An entry that is
    not a dict is archive corruption, not "no seed":
    ArchiveIndexUnreadable (the caller terminalizes the job, fail closed).
    """
    latest = None
    latest_rank: tuple[Any, Any, Any] | None = None
    for other_id, other in (jobs if jobs is not None else _load_jobs()["jobs"]).items():
        if (other_id == job_id or other.get("pageId") != page_id or other.get("status") != "completed"
                or other.get("sourceKind") != "dossier_source_dna" or not other.get("clips")):
            continue
        rank = (other.get("completedAt"), other.get(compaction.INSERT_SEQ_KEY), other_id)
        if latest is None or compaction.cut_is_newer(rank, latest_rank):
            latest, latest_rank = other, rank
    if archived_cut is not None:
        if not isinstance(archived_cut, dict):
            raise compaction.ArchiveIndexUnreadable(
                f"latest_source_cut_not_a_dict type={type(archived_cut).__name__}")
        for field in ("completedAt", "jobId"):
            if not isinstance(archived_cut.get(field), str) or not archived_cut[field]:
                # An entry that cannot be ranked (an empty dict included) is
                # corruption: refuse, never answer "no look".
                raise compaction.ArchiveIndexUnreadable(f"latest_source_cut_missing_{field}")
        if latest is None or compaction.cut_is_newer(
                (archived_cut["completedAt"], archived_cut.get(compaction.INSERT_SEQ_KEY), archived_cut["jobId"]),
                latest_rank):
            return {"clipSpeed": archived_cut.get("clipSpeed"),
                    "clipCrop": archived_cut.get("clipCrop"),
                    "clipTransforms": archived_cut.get("clipTransforms")}
    return latest["clips"][-1] if latest else None


def _latest_page_cut_look(page_id: str, job_id: str, jobs: dict | None = None,
                          archived_cut: dict | None = None) -> tuple[float, dict[str, float]] | None:
    """The speed and crop of this page's most recent delivered source cut."""
    clip = _latest_page_cut(page_id, job_id, jobs, archived_cut)
    try:
        return (float(clip["clipSpeed"]), {name: float(clip["clipCrop"][name]) for name in ("zoom", "focusX", "focusY")})
    except (TypeError, KeyError, ValueError):
        return None


async def _similarity_trial(job, destination, duration_s, transforms, recent, siblings) -> dict:
    """Fingerprint one varied cut and log how close it is to the page's recent cuts.

    TRIAL mode (services/clip_similarity.py): the record rides on the manifest
    and the log; a failure is recorded, never raised, so it cannot stop a cut.
    """
    try:
        candidate = await asyncio.to_thread(clip_similarity.fingerprint, destination, duration_s)
        record = clip_similarity.judge(candidate, recent + [entry for entry in siblings if entry[1]])
    except Exception as error:  # noqa: BLE001 - trial instrumentation must never fail a cut
        return {"mode": clip_similarity.MODE, "error": type(error).__name__}
    log.info("similarity_trial page=%s job=%s transforms=%s nearest=%.4f nearest_clip=%s would_recut=%s",
             job["pageId"], job["jobId"], json.dumps(transforms.manifest(), sort_keys=True),
             record["nearestDistance"], record["nearestClip"], record["wouldRecut"])
    return record


def _latest_page_cut_transforms(page_id: str, job_id: str, jobs: dict | None = None,
                                archived_cut: dict | None = None):
    """The transforms of this page's most recent delivered source cut."""
    clip = _latest_page_cut(page_id, job_id, jobs, archived_cut)
    return transforms_from_manifest(clip.get("clipTransforms")) if clip else None


# Layer-B-only cuts whose delivered-duration probe could not read the file are
# delivered after a warning (content_lab.layer_b_probe_unreadable); this counts
# them so the gap-timed rollout can watch for a systematic probe failure. That
# fallback is bounded, though: it was open-ended, so a systematically broken
# ffprobe would have shipped every Layer-B cut unverified forever. The rolling
# window below (monotonic clock, process-local, single event loop so no lock,
# like the counter) trips once max unreadable probes sit inside it, and from
# there Layer-B-only unreadable cuts fail exactly like the strict path until
# the window drains below the max.
_layer_b_probe_unreadable_count = 0
_LAYER_B_PROBE_UNREADABLE_MAX_ENV = "LAYER_B_PROBE_UNREADABLE_MAX"
_LAYER_B_PROBE_UNREADABLE_MAX_DEFAULT = 5
_LAYER_B_PROBE_WINDOW_SECONDS = 60 * 60.0
_layer_b_probe_unreadable_times: deque[float] = deque()
_layer_b_probe_unreadable_tripped = False


def _layer_b_probe_unreadable_max() -> int:
    """Unreadable-probe budget per window. Env override, int >= 1, else default."""
    raw = os.environ.get(_LAYER_B_PROBE_UNREADABLE_MAX_ENV, "").strip()
    if raw:
        try:
            maximum = int(raw)
        except ValueError:
            return _LAYER_B_PROBE_UNREADABLE_MAX_DEFAULT
        if maximum >= 1:
            return maximum
    return _LAYER_B_PROBE_UNREADABLE_MAX_DEFAULT


def _layer_b_probe_unreadable(page_id: str, job_id: str) -> None:
    """Warn-and-deliver one unreadable Layer-B probe, or trip and raise.

    The window holds the monotonic timestamps of the latest unreadable probes,
    delivered or tripped alike: they all say the probe could not read a file.
    Under the max this keeps the warn-and-deliver fallback (and the rollout
    counter); at the max it logs ONE error and raises
    source_output_duration_unsupported so the job fails exactly like the
    strict path, until the window drains below the max.
    """
    global _layer_b_probe_unreadable_count, _layer_b_probe_unreadable_tripped
    now = time.monotonic()
    horizon = now - _LAYER_B_PROBE_WINDOW_SECONDS
    times = _layer_b_probe_unreadable_times
    while times and times[0] <= horizon:
        times.popleft()
    if len(times) < _layer_b_probe_unreadable_max():
        _layer_b_probe_unreadable_tripped = False
    times.append(now)
    if len(times) < _layer_b_probe_unreadable_max():
        log.warning("content_lab.layer_b_probe_unreadable page=%s job=%s",
                    page_id, job_id)
        _layer_b_probe_unreadable_count += 1
        return
    if not _layer_b_probe_unreadable_tripped:
        _layer_b_probe_unreadable_tripped = True
        log.error("content_lab.layer_b_probe_unreadable_tripped page=%s job=%s count=%s",
                  page_id, job_id, len(times))
    raise RuntimeError("source_output_duration_unsupported")
