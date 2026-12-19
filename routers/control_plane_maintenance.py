"""Control Plane job-store compaction and media retention."""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import anyio
from fastapi import APIRouter, Header, HTTPException

from routers.control_plane_recipes import (
    LANE as CONTROL_PLANE_LANE,
    require_control_plane_bearer,
)
from services import (
    archived_media_retention,
    generated_media_retention,
    job_store_compaction as compaction,
)
from services.control_plane_job_media import _generation_root
from services.control_plane_job_store import (
    _jobs_path,
    _load_jobs,
    _read_jobs_snapshot_object,
    _save_jobs,
)
from services.generation_recovery import store_lock as lock_for


router = APIRouter()


log = logging.getLogger("control_plane")


# ── job-store compaction (bounds the growing file, inside the writer lock) ──
# See services/job_store_compaction.py for the pure transform + index rules.
# This side is the IO/scheduling glue: it runs under lock_for(_jobs_path()),
# appends the archive idempotently, then atomic-replaces the compacted store.
# A crash between the archive append and the store commit is safe: the retry
# skips already-archived ids (idempotent archive) and still commits the
# compacted store. A crash during atomic_save leaves old or new store valid.

_COMPACTION_THREAD: threading.Thread | None = None
_COMPACTION_STOP = threading.Event()
# One lock for the alive check, the stop clear, and both thread starts.
# stop_compaction_scheduler takes it too, so a stop cannot land between the
# check and the clear.
_SCHEDULER_LOCK = threading.Lock()
_COMPACTION_INTERVAL_SECONDS = 6 * 60 * 60  # re-check at least every 6 h
_COMPACTION_TMP_RE = re.compile(r"\.(\d+)\.\d+\.tmp$")


def _sweep_stale_compaction_tmps(path: Path) -> int:
    """Reap *.tmp sidecars older than 1 h that aren't the live writer's own."""
    now = time.time()
    try:
        siblings = list(path.parent.glob(f"{path.name}.*.tmp"))
    except OSError:
        return 0
    removed = 0
    for tmp in siblings:
        m = _COMPACTION_TMP_RE.search(tmp.name)
        if not m or int(m.group(1)) == os.getpid():
            continue
        try:
            if now - tmp.stat().st_mtime < 3600:
                continue
            tmp.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def run_compaction_once(
    path: Path,
    now: datetime | None = None,
    *,
    retention_days: int = compaction.DEFAULT_RETENTION_DAYS,
    batch_size: int = compaction.DEFAULT_BATCH_SIZE,
) -> dict[str, Any]:
    """Compact one bounded batch under the writer lock. Returns a summary."""
    expected_path = _jobs_path()
    assert path == expected_path, "compaction path must be the canonical jobs store"
    now = now or datetime.now(timezone.utc)

    def _log_size_state(jobs_after: dict[str, Any]) -> None:
        """House rule: the store states its own state once per pass — every
        pass emits exactly one line, even when the size cannot be read.

        STUCK when the file is still over the size cap after this pass; logged
        at WARNING then, INFO otherwise. When stat() fails the size is UNKNOWN
        and the line is still emitted, at WARNING, so an unreadable store is
        never mistaken for a quiet OK one. ``last compaction`` is this pass's
        instant — the pass that emits the line is the compaction it names.
        """
        try:
            size = path.stat().st_size
        except OSError as error:
            log.warning(
                "ALERT-LABJOBSTORE job-store size UNKNOWN/%.1f cap, jobs %d, "
                "oldest terminal %d d, last compaction %s, state UNKNOWN (stat failed: %s)",
                compaction.SIZE_CAP_BYTES / (1024 * 1024),
                len(jobs_after),
                compaction.oldest_terminal_age_days(jobs_after, now),
                now.astimezone(timezone.utc).isoformat(),
                error,
            )
            return
        stuck = size > compaction.SIZE_CAP_BYTES
        line = compaction.state_line(
            size, compaction.SIZE_CAP_BYTES, len(jobs_after),
            compaction.oldest_terminal_age_days(jobs_after, now),
            now.astimezone(timezone.utc).isoformat(),
            stuck=stuck,
        )
        (log.warning if stuck else log.info)("ALERT-LABJOBSTORE %s", line)
    # Pages whose per-clip source record is unknown get it rebuilt from the
    # whole archived records. The archives are read OUTSIDE the writer lock
    # (a read-only pass over the month files), and only when the index asks
    # for it: the record is missing, or an unknown page was last tried against
    # different archive files. The lock then covers only fold + write.
    archive_scan = None
    try:
        if compaction.rebuild_wanted(
            compaction.read_archive_index(_load_jobs()), compaction.archive_fingerprint(path),
        ):
            archive_scan = compaction.read_archived_jobs(path)
    except compaction.ArchiveIndexUnreadable:
        pass  # the locked pass below raises and alarms on the same store
    with lock_for(path):
        store = _load_jobs()
        before = len(store.get("jobs", {}))
        try:
            if compaction.ARCHIVE_INDEX_KEY not in store:
                archives = [
                    candidate
                    for candidate in path.parent.glob(f"{path.name}.archive-*.jsonl")
                    if candidate.is_file()
                ]
                if archives:
                    raise compaction.ArchiveIndexUnreadable(
                        f"missing_with_archives count={len(archives)}",
                    )
            new_store, archived = compaction.compact_job_store(
                store, now, retention_days=retention_days, batch_size=batch_size,
                archive_scan=archive_scan,
            )
        except compaction.ArchiveIndexUnreadable as error:
            log.error(
                "ALERT-LABJOBSTORE index_unreadable reason=%s",
                error.reason,
            )
            raise
        if not archived:
            # Persist scan-only progress without publishing a synthetic empty
            # archive index or appending an empty archive batch. An EXISTING
            # index that this pass changed (per-clip source record added or
            # rebuilt, or a rebuild attempt remembered) is written now rather
            # than waiting for a pass that archives something.
            if compaction.read_archive_index(store) and (
                compaction.read_archive_index(new_store) != compaction.read_archive_index(store)
            ):
                _save_jobs(new_store)
                _log_size_state(store.get("jobs", {}))
                return {"archived": 0, "jobs_before": before, "jobs_after": before,
                        "index_updated": True, "tmp_swept": _sweep_stale_compaction_tmps(path)}
            cursor_key = compaction.COMPACTION_SCAN_NEXT_KEY
            if (cursor_key in store) != (cursor_key in new_store) or store.get(cursor_key) != new_store.get(cursor_key):
                cursor_only = dict(store)
                if cursor_key in new_store:
                    cursor_only[cursor_key] = new_store[cursor_key]
                else:
                    cursor_only.pop(cursor_key, None)
                _save_jobs(cursor_only)
            _log_size_state(store.get("jobs", {}))
            return {"archived": 0, "jobs_before": before, "jobs_after": before,
                    "tmp_swept": _sweep_stale_compaction_tmps(path)}
        compaction.append_archive_records(path, archived, now)
        _save_jobs(new_store)  # #185 C1: publish the compacted snapshot too
        _log_size_state(new_store.get("jobs", {}))
        return {
            "archived": len(archived),
            "jobs_before": before,
            "jobs_after": len(new_store.get("jobs", {})),
            "tmp_swept": _sweep_stale_compaction_tmps(path),
        }


# (path, jobs-file size, jobs-file mtime_ns, archive fingerprint) the last time
# a small store answered "no rebuild wanted": a quiet pass with the same files
# reads nothing (process memory; a restart asks once more).
_REBUILD_QUIET: tuple[Path, int, int, tuple[tuple[str, tuple[int, ...]], ...]] | None = None


def maybe_compact_jobs(now: datetime | None = None, *, force: bool = False) -> dict[str, Any]:
    """Run compaction when the file exceeds the size bound (or when forced)."""
    global _REBUILD_QUIET
    now = now or datetime.now(timezone.utc)
    path = _jobs_path()
    try:
        stat = path.stat()
    except OSError:
        return {"archived": 0, "jobs_before": 0, "jobs_after": 0, "tmp_swept": 0}
    if not force and stat.st_size < compaction.DEFAULT_SIZE_THRESHOLD_BYTES:
        # A small store still gets its per-clip source record rebuilt (index
        # only, batch_size=0 archives nothing; once per pass, and only while
        # the index asks for it), so legacy pages do not wait for growth. The
        # store is loaded to ask only when the jobs file or an archive file
        # changed since the last "no" (stats only on a quiet pass).
        fingerprint = compaction.archive_fingerprint(path)
        quiet_key = (path, stat.st_size, stat.st_mtime_ns,
                     tuple(sorted((name, tuple(fp)) for name, fp in fingerprint.items())))
        if _REBUILD_QUIET == quiet_key:
            wanted = False
        else:
            try:
                wanted = compaction.rebuild_wanted(
                    compaction.read_archive_index(_load_jobs()), fingerprint,
                )
            except compaction.ArchiveIndexUnreadable:
                # An unreadable index (null included) is never a quiet store:
                # the store stays 503 for job creation, so it must keep
                # alerting on every tick, small or not. run_compaction_once
                # raises and logs ALERT-LABJOBSTORE index_unreadable; nothing
                # is cached, so the next tick asks again.
                return run_compaction_once(path, now, batch_size=0)
            if not wanted:
                _REBUILD_QUIET = quiet_key
        if wanted:
            return run_compaction_once(path, now, batch_size=0)
        # Keep the tmp sidecars tidy even when the store is small.
        return {"archived": 0, "jobs_before": 0, "jobs_after": 0,
                "tmp_swept": _sweep_stale_compaction_tmps(path)}
    return run_compaction_once(path, now)


def _compaction_loop() -> None:
    # First pass is forced so an interrupted prior compaction self-heals even
    # when the file is already under the threshold. Later passes fire on size,
    # or run index-only while the per-clip source record asks for a rebuild
    # (maybe_compact_jobs); a quiet small store, same jobs file and same
    # archive files as the last "no", is not even loaded.
    first = True
    while True:
        try:
            if first:
                maybe_compact_jobs(force=True)
                first = False
            else:
                maybe_compact_jobs()
        except Exception:  # compaction must never take the process down
            log.exception("job-store compaction pass failed")
        if _COMPACTION_STOP.wait(_COMPACTION_INTERVAL_SECONDS):
            break


# ── generated-media retention (frees the volume; job records are untouched) ──
_MEDIA_RETENTION_THREAD: threading.Thread | None = None
# Pressure is re-read every minute; a pass runs when its pressure's interval is up.
_MEDIA_RETENTION_TICK_SECONDS = 60
# Every pressure waits 10 min: a near-full volume must not run a 60 s pass cycle
# whose probes hammer the control plane's D1 (2026-11-04 probe storm).
_MEDIA_RETENTION_INTERVAL_SECONDS = {"normal": 10 * 60, "tight": 10 * 60, "floor": 10 * 60}
_MEDIA_RETENTION = generated_media_retention.GeneratedMediaRetention()


def _generated_volume_pressure() -> str:
    from services.post_render_jobs import render_claim_floor_bytes, volume_pressure
    try:
        usage = shutil.disk_usage(_generation_root())
    except OSError:
        log.error("generated media retention: volume usage unavailable; keeping normal windows")
        return "normal"
    return volume_pressure(usage.free, usage.total, render_claim_floor_bytes())


def run_generated_media_retention_once(now: datetime | None = None, *, pressure: str | None = None) -> dict[str, int]:
    """One bounded pass over the current read-only job snapshot."""
    return _MEDIA_RETENTION.sweep(
        _read_jobs_snapshot_object().data, _generation_root(), now or datetime.now(timezone.utc),
        pressure=pressure or _generated_volume_pressure(),
    )


_MEDIA_RETENTION_ENV = "CONTENT_LAB_MEDIA_RETENTION"


def _media_retention_paused() -> bool:
    """Operator kill switch: CONTENT_LAB_MEDIA_RETENTION=off pauses every pass.

    Each pass probes the Control Plane once per unconfirmed clip, and each probe
    is a production D1 read. When D1 is overloaded the operator sets this to
    "off" (case and spaces ignored) so the Lab adds no reads at all; nothing is
    deleted while paused. Any other value, or no value, runs normally.
    """
    return os.environ.get(_MEDIA_RETENTION_ENV, "").strip().lower() == "off"


_ARCHIVED_MEDIA_RETENTION = archived_media_retention.ArchivedMediaRetention()
_ARCHIVED_MEDIA_RETENTION_ENV = "CONTENT_LAB_ARCHIVED_MEDIA_RETENTION"


def run_archived_media_retention_once(*, dry_run: bool = False) -> dict[str, int]:
    """One bounded pass over the files of jobs compaction moved out of the store.

    Those jobs answer 404 on every download route, so their files can never be
    fetched again. CONTENT_LAB_ARCHIVED_MEDIA_RETENTION=off skips the pass, and
    so does the main CONTENT_LAB_MEDIA_RETENTION=off switch. "dry-run" logs what
    a pass would free and deletes nothing.
    """
    mode = os.environ.get(_ARCHIVED_MEDIA_RETENTION_ENV, "").strip().lower()
    if mode == "off":
        return {}
    dry_run = dry_run or mode == "dry-run"
    store_path = _jobs_path()
    if not any(store_path.parent.glob(f"{store_path.name}.archive-*.jsonl")):
        return {}
    return _ARCHIVED_MEDIA_RETENTION.sweep(
        _read_jobs_snapshot_object().data, _generation_root(), store_path, dry_run=dry_run,
    )


def _media_retention_tick(last_run: float, now: float) -> float:
    """Run one pass if the current pressure's interval has elapsed; return the last-run time."""
    if _media_retention_paused():
        return last_run
    pressure = _generated_volume_pressure()
    if now - last_run < _MEDIA_RETENTION_INTERVAL_SECONDS[pressure]:
        return last_run
    run_generated_media_retention_once(pressure=pressure)
    try:
        run_archived_media_retention_once()
    except Exception:  # an archived-media failure must not stop the confirmed-clip pass
        log.exception("archived media retention pass failed")
    return now


def _media_retention_loop() -> None:
    # Start the clock at boot instead of -inf: the first pass waits one full
    # interval, so a deploy or restart no longer fires a burst of probes
    # (one D1 read each) the moment the process comes up.
    last_run = time.monotonic()
    while True:
        try:
            last_run = _media_retention_tick(last_run, time.monotonic())
        except Exception:  # retention must never take the process down
            log.exception("generated media retention pass failed")
        if _COMPACTION_STOP.wait(_MEDIA_RETENTION_TICK_SECONDS):
            break


def start_compaction_scheduler() -> None:
    global _COMPACTION_THREAD, _MEDIA_RETENTION_THREAD
    with _SCHEDULER_LOCK:
        compaction_alive = _COMPACTION_THREAD is not None and _COMPACTION_THREAD.is_alive()
        retention_alive = _MEDIA_RETENTION_THREAD is not None and _MEDIA_RETENTION_THREAD.is_alive()
        # A thread that was asked to exit is still in its tick. Clearing the
        # event now would let it keep running beside any thread started here.
        if _COMPACTION_STOP.is_set() and (compaction_alive or retention_alive):
            return
        if compaction_alive and retention_alive:
            return
        _COMPACTION_STOP.clear()
        if not compaction_alive:
            _COMPACTION_THREAD = threading.Thread(
                target=_compaction_loop, name="content-lab-job-compaction", daemon=True,
            )
            _COMPACTION_THREAD.start()
        if not retention_alive:
            _MEDIA_RETENTION_THREAD = threading.Thread(
                target=_media_retention_loop, name="content-lab-media-retention", daemon=True,
            )
            _MEDIA_RETENTION_THREAD.start()


def stop_compaction_scheduler() -> None:
    with _SCHEDULER_LOCK:
        _COMPACTION_STOP.set()


def _dead_retention_threads() -> list[str]:
    """Names of the compaction / media-retention threads that are not alive right now."""
    dead: list[str] = []
    if _COMPACTION_THREAD is None or not _COMPACTION_THREAD.is_alive():
        dead.append("compaction")
    if _MEDIA_RETENTION_THREAD is None or not _MEDIA_RETENTION_THREAD.is_alive():
        dead.append("media_retention")
    return dead


@router.post("/v1/media-retention/remedy")
async def run_media_retention_remedy(
    x_rt_lane: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Revive a dead retention thread and run one forced floor pass (watcher remedy).

    This is the Lab side of the closed loop the control-plane ``lab-volume-watch``
    job drives when the volume is at or above 80% and not dropping: the watcher
    pages only after this automatic step (and its Railway-restart fallback) have
    both failed. It revives any dead compaction / media-retention thread and then
    runs exactly one bounded pass of the same sweep the scheduler already runs at
    floor pressure, so it never deletes anything the sweep would not delete on its
    own. It is idempotent: a repeat call re-plans from the same job snapshot and
    finds nothing new. Fail closed behind the machine bearer.

    The operator kill switch is honored here too: with
    ``CONTENT_LAB_MEDIA_RETENTION=off`` the forced floor pass is skipped, because
    each pass probes the Control Plane once per unconfirmed clip and deletes
    files, which is exactly what the switch pauses. Dead threads are still
    revived — the revived loop re-checks the switch on every tick — and the
    response carries ``paused: true`` with no ``summary``, so the watcher can
    tell a deliberately paused Lab from a remedy that ran and freed nothing.
    """
    require_control_plane_bearer(authorization)
    if x_rt_lane != CONTROL_PLANE_LANE:
        raise HTTPException(status_code=400, detail="X-RT-Lane must be content-bucket-control-plane")
    revived = _dead_retention_threads()
    start_compaction_scheduler()
    if _media_retention_paused():
        return {
            "schema": "content-lab.media-retention-remedy.v1",
            "paused": True,
            "revivedThreads": revived,
        }
    summary = await anyio.to_thread.run_sync(
        lambda: run_generated_media_retention_once(pressure="floor"),
    )
    return {
        "schema": "content-lab.media-retention-remedy.v1",
        "paused": False,
        "revivedThreads": revived,
        "summary": summary,
    }
