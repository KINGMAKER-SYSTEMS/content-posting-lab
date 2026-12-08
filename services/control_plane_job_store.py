"""Durable Control Plane job records, snapshots and runner claims."""

from __future__ import annotations

import asyncio
import contextvars
import functools
import json
import logging
import os
import re
import secrets as _secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Lock
from typing import Any

from fastapi import HTTPException

from services import job_store_compaction as compaction
from services.generation_recovery import runner_lock, store_lock as lock_for
from services.json_store import atomic_save, JsonStoreUnavailable, load_mapping


log = logging.getLogger("control_plane")


JOBS_STORE_NAME = "control_plane_jobs.json"
JOB_ID_PREFIX = "cpl-"
RESPONSE_SCHEMA = "content-lab.response.v1"
MAX_JOB_BODY_BYTES = 16_384
IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,200}$")
JOB_TOKEN_BYTES = 24

# Page and lane headers have bounded identifiers on both read and write routes.
PAGE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
LANE_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

GENERATION_ACTIVE_STATUSES = {"queued", "running"}
SOURCE_DNA_UNAVAILABLE_STATUSES = compaction.SOURCE_DNA_UNAVAILABLE_STATUSES
ASYNC_SOURCE_KINDS = {
    "generated", "dossier_source_dna", "truck_master_recovery",
    "page_source_import", "syzygy_slideshow",
}


_GENERATION_RUNTIME_ID = _secrets.token_hex(16)


def _jobs_path() -> Path:
    # Same data dir as the roster cache (Railway volume in production).
    from services.roster import ROSTER_PATH
    return ROSTER_PATH.parent / JOBS_STORE_NAME


def _empty_jobs() -> dict[str, Any]:
    return {"version": 1, "jobs": {}, "byIdempotency": {}, "served": {}}


def _idempotency_job_id(store: dict[str, Any], key: str) -> Any:
    """Return a live job id, or refuse a key whose job was archived."""
    existing_id = store["byIdempotency"].get(key)
    if existing_id is not None and existing_id not in store["jobs"]:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "idempotency_key_archived",
                "jobId": existing_id,
            },
        )
    return existing_id


# Writer-intent signal (Tides review of PR #185, round 2, defect 3): a
# plain int, read/written without a lock. Under the GIL a simple int
# increment/decrement/comparison cannot tear, and this is advisory only —
# readers use it to voluntarily yield, never to gate correctness. Covers
# _load_jobs (the full json.loads of a growing file) and _save_jobs (the
# full json.dumps + fsync); the short, pure-Python mutation a caller does
# between those two calls is not covered; and it's set from EVERY writer
# call site since capabilities() never calls _load_jobs itself (only
# writers do — enforced by test_capabilities_use_snapshot_not_mutable_
# transaction_load), so this can safely live inside those two functions
# rather than needing every one of the 11 write call sites touched.
_jobs_writer_active_count = 0


def _jobs_writer_enter() -> None:
    global _jobs_writer_active_count
    _jobs_writer_active_count += 1


def _jobs_writer_exit() -> None:
    global _jobs_writer_active_count
    _jobs_writer_active_count -= 1


def _load_jobs() -> dict[str, Any]:
    _jobs_writer_enter()
    try:
        data = load_mapping(_jobs_path(), missing=_empty_jobs)
    finally:
        _jobs_writer_exit()
    if "jobs" not in data:
        raise JsonStoreUnavailable("job store has invalid contents")
    return data


class _JobsDecodeFailed(Exception):
    """The job-history file changed but could not be safely decoded.

    Raised instead of ever answering from a snapshot whose signature no
    longer matches the file on disk (fail closed: under-admitting an empty
    read is safe, silently serving stale/mismatched data is not).
    """


class _PendingJobsDecode:
    """Single-flight ticket: every concurrent reader of the same file
    signature shares the one thread actually doing the decode."""

    __slots__ = ("event", "snapshot", "error")

    def __init__(self) -> None:
        self.event = Event()
        self.snapshot: "_JobsSnapshot | None" = None
        self.error: BaseException | None = None


class _JobsSnapshot:
    """One immutable, fully-decoded view of the job-history file.

    ``by_page`` and ``by_source_kind`` are jobId->job sub-dicts pointing at
    the SAME job objects held in ``data["jobs"]`` (no copies) so a caller
    that needs "every job for this page" or "every job of this sourceKind"
    touches only that slice instead of the whole store.
    """

    __slots__ = ("signature", "generation", "data", "by_page", "by_source_kind")

    def __init__(
        self,
        signature: tuple[int, int, int, int],
        generation: int,
        data: dict[str, Any],
        by_page: dict[str, dict[str, Any]],
        by_source_kind: dict[str, dict[str, Any]],
    ) -> None:
        self.signature = signature
        self.generation = generation
        self.data = data
        self.by_page = by_page
        self.by_source_kind = by_source_kind


# _jobs_snapshot_lock guards ONLY the swap of the _jobs_snapshot reference
# (an in-memory pointer assignment) — never a decode and never disk IO. A
# reader can therefore never block behind another thread's file read for
# longer than that swap (C4).
_jobs_snapshot_lock = Lock()
_jobs_snapshot: "_JobsSnapshot | None" = None

# Monotonic, process-local, drawn once per *observed* file version — at
# write-publish time, or the moment a reader first notices a new on-disk
# signature (never at decode completion). That ordering is what makes the
# CAS publish below correct: a decode that started against an older file
# version can never stomp a newer snapshot, no matter how long it takes to
# finish, because the newer snapshot already drew a larger generation number
# before that slow decode's result comes back (T2).
_jobs_generation_lock = Lock()
_jobs_generation_counter = 0

# Coalesces concurrent decodes of the same file signature into one (C4).
# Entries are removed the instant their decode finishes, so this dict never
# grows past "distinct file versions currently mid-decode" (C7).
_jobs_decode_dispatch_lock = Lock()
_jobs_decode_pending: dict[tuple[int, int, int, int], _PendingJobsDecode] = {}
# Bridge atomic replacement -> direct snapshot publication. Otherwise readers
# can decode the entire new file while its writer is still publishing the very
# same in-memory data. Guarded by the dispatch lock, never held across IO.
_jobs_publish_pending: dict[Path, Event] = {}


def _jobs_signature(stat: os.stat_result) -> tuple[int, int, int, int]:
    # (inode, mtime, size, ctime): the CACHE-KEY signature, compared against
    # a fresh path.stat() on every single request — no TTL, no "every N
    # seconds" staleness window (T1). ctime is kept (base compared it too)
    # so an in-place rewrite that preserves both size and mtime (`cp -p`,
    # `touch -r`, a restore tool) is still caught — ctime moves on any
    # inode metadata change, including a content rewrite that leaves mtime
    # alone. Do NOT reuse this for the mid-read consistency check inside
    # _decode_jobs_snapshot — see _jobs_read_consistency_signature.
    return (stat.st_ino, stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns)


def _jobs_read_consistency_signature(stat: os.stat_result) -> tuple[int, int, int]:
    # Deliberately excludes ctime. This is fstat'd on the SAME open file
    # descriptor before and after json.load(), to catch "the bytes I am
    # reading changed under me mid-read" — not "is my cached snapshot still
    # current" (that's _jobs_signature, above). An external atomic_save
    # unlinks whatever was previously at this path as part of its
    # os.replace; if we already hold that old inode open via this fd, the
    # unlink alone bumps ITS ctime (nlink dropping to 0 is an inode
    # metadata change) even though our fd's mtime/size/content are
    # completely untouched and what we already read remains fully valid.
    # Including ctime here produced exactly that false positive — a
    # perfectly good decode raising _JobsDecodeFailed — under any external
    # replace that lands mid-read.
    return (stat.st_ino, stat.st_mtime_ns, stat.st_size)


def _next_jobs_generation() -> int:
    global _jobs_generation_counter
    with _jobs_generation_lock:
        _jobs_generation_counter += 1
        return _jobs_generation_counter


def _build_jobs_indices(
    data: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Per-page and per-sourceKind jobId->job indices, built in one pass.

    Built once per snapshot (on decode, or on a write's direct publish) —
    never per capabilities request (C3).
    """
    by_page: dict[str, dict[str, Any]] = {}
    by_source_kind: dict[str, dict[str, Any]] = {}
    for job_id, job in data.get("jobs", {}).items():
        if not isinstance(job, dict):
            continue
        page_id = job.get("pageId")
        if isinstance(page_id, str) and page_id:
            by_page.setdefault(page_id, {})[job_id] = job
        source_kind = job.get("sourceKind")
        if isinstance(source_kind, str) and source_kind:
            by_source_kind.setdefault(source_kind, {})[job_id] = job
    return by_page, by_source_kind


def _publish_jobs_snapshot(snapshot: "_JobsSnapshot") -> "_JobsSnapshot":
    """Install ``snapshot`` only if it is not older than the one live now
    (compare-and-swap on ``generation``, T2). Returns whichever snapshot is
    live after the attempt, so a stale caller still gets a consistent read.
    """
    global _jobs_snapshot
    with _jobs_snapshot_lock:
        current = _jobs_snapshot
        if current is None or snapshot.generation > current.generation:
            _jobs_snapshot = snapshot
            return snapshot
        return current


def _save_jobs(store: dict[str, Any]) -> None:
    """Persist ``store`` and publish it straight to the read cache (C1).

    Every writer already holds ``lock_for(_jobs_path())`` and already owns
    the exact dict that is about to become durable truth — decoding it back
    off disk just to answer the next capabilities read would be pure waste.
    Build the snapshot + index directly from this in-memory dict instead.
    `_load_jobs` (a fresh decode) remains what every writer calls to start
    its own read-modify-write transaction; only the published READ cache is
    short-circuited here. Mutations stay the source of truth (C6) — this
    function does not change what gets written, only what gets cached after.
    """
    path = _jobs_path()
    published = Event()
    with _jobs_decode_dispatch_lock:
        _jobs_publish_pending[path] = published
    _jobs_writer_enter()
    try:
        by_page, by_source_kind = _build_jobs_indices(store)
        committed = atomic_save(path, store, capture_stat=True)
        if committed is None:
            return
        signature = _jobs_signature(committed)
        generation = _next_jobs_generation()
        try:
            if _jobs_signature(path.stat()) != signature:
                return
        except OSError:
            # Publish is best-effort: the next reader's own stat()+decode
            # will resync regardless.
            return
        _publish_jobs_snapshot(_JobsSnapshot(signature, generation, store, by_page, by_source_kind))
    finally:
        _jobs_writer_exit()
        with _jobs_decode_dispatch_lock:
            _jobs_publish_pending.pop(path, None)
        published.set()


def _decode_jobs_snapshot(generation: int) -> "_JobsSnapshot":
    """Decode the file off the fast path. Never called under
    ``_jobs_snapshot_lock`` (C4) — only the final CAS publish takes that
    lock, and only for the reference swap itself.
    """
    path = _jobs_path()
    try:
        with path.open("r", encoding="utf-8") as handle:
            before_stat = os.fstat(handle.fileno())
            before = _jobs_read_consistency_signature(before_stat)
            data = json.load(handle)
            fd_stat = os.fstat(handle.fileno())
            after = _jobs_read_consistency_signature(fd_stat)
    except FileNotFoundError:
        # Vanished between our stat() and open(): legitimately empty, not a
        # decode failure.
        return _JobsSnapshot((0, 0, 0, 0), generation, _empty_jobs(), {}, {})
    except (OSError, ValueError) as error:
        raise _JobsDecodeFailed(str(error)) from error
    # A same-(ino,mtime,size) in-place rewrite (`cp -p`, `touch -r`, a
    # restore tool that preserves mtime) passes the check above but still
    # touches this inode's ctime — UNLESS it was replaced out from under us
    # (os.replace unlinks the old name; nlink drops to 0 on our still-open
    # fd, and THAT alone moves ctime too, which is fine and already
    # tolerated: the bytes we read are one complete, valid old version).
    # Reject only when the inode is STILL linked and ctime moved: that
    # combination means someone rewrote the content in place while we were
    # reading it, and letting it through would publish stale bytes keyed to
    # exactly the signature the file now reports (T1; a Tides review of PR
    # #185, round 2, caught this — serving stale content persistently after
    # the file settled).
    in_place_rewrite = (
        fd_stat.st_nlink > 0 and fd_stat.st_ctime_ns != before_stat.st_ctime_ns
    )
    if (
        before != after
        or in_place_rewrite
        or not isinstance(data, dict)
        or "jobs" not in data
    ):
        raise _JobsDecodeFailed("job-history file changed mid-read or is malformed")
    # The full (ctime-including) signature is what gets published/compared
    # as this snapshot's cache key — computed from the same final fstat,
    # just with the extra T1 discriminator the read-consistency check must
    # not use (see _jobs_read_consistency_signature).
    signature = _jobs_signature(fd_stat)
    by_page, by_source_kind = _build_jobs_indices(data)
    return _JobsSnapshot(signature, generation, data, by_page, by_source_kind)


def _read_jobs_snapshot_object() -> "_JobsSnapshot":
    """Read-only capability input; mutations always use fresh _load_jobs().

    Every call does a cheap ``stat()`` — no TTL. If the signature matches
    what is already published, return it with no lock and no decode. If not,
    a single reader decodes (outside any lock) while the rest wait on that
    one in-flight decode (C4); the result is published only if it is not
    older than whatever is live by the time it finishes (C2/T2). A decode
    failure never poisons the cache and never resolves to an answer keyed by
    a signature that does not match the file (T3) — it raises instead, and
    the caller (capabilities()) turns that into a 503.
    """
    if _jobs_writer_active_count > 0:
        # Writer priority (Tides review of PR #185, round 2, defect 3):
        # a bare GIL yield, not a real wait — this thread stays runnable,
        # it just gives a currently-mid-flight writer's own json
        # encode/decode a fairer shot at the interpreter instead of losing
        # every reacquisition race to however many reader threads are
        # spinning through this exact call under a zero-gap burst. Cheap
        # (no lock, no syscall beyond what sleep(0) already is) and never
        # affects correctness — a stale read here is impossible either way,
        # the signature check right below still runs every time.
        time.sleep(0.002)
    path = _jobs_path()
    try:
        stat_result = path.stat()
    except FileNotFoundError:
        # Not published to _jobs_snapshot (there is nothing to key it by),
        # but the generation must still be freshly drawn, not a fixed
        # sentinel: capabilities()'s own response cache keys on this
        # generation too, and two distinct callers observing "no file yet"
        # are two distinct observations, not the same one. A fixed 0 here
        # made every "file doesn't exist yet" answer, on any page, collide
        # in that cache — found via cross-test pollution in the full suite
        # after the capabilities()-level cache was added (Tides review of
        # PR #185, round 2).
        return _JobsSnapshot((0, 0, 0, 0), _next_jobs_generation(), _empty_jobs(), {}, {})
    except OSError as error:
        raise _JobsDecodeFailed(str(error)) from error

    signature = _jobs_signature(stat_result)
    current = _jobs_snapshot
    if current is not None and current.signature == signature:
        return current

    with _jobs_decode_dispatch_lock:
        publication = _jobs_publish_pending.get(path)
    if publication is not None:
        # Only cache misses wait; reads of the still-current file stay fast.
        # Do not acquire the mutation lock or serve the previous snapshot:
        # after publication (even a failed write), recheck durable truth.
        if not publication.wait(timeout=5):
            raise _JobsDecodeFailed("timed out waiting for job snapshot publication")
        try:
            signature = _jobs_signature(path.stat())
        except FileNotFoundError:
            return _JobsSnapshot((0, 0, 0, 0), _next_jobs_generation(), _empty_jobs(), {}, {})
        except OSError as error:
            raise _JobsDecodeFailed(str(error)) from error

    with _jobs_decode_dispatch_lock:
        current = _jobs_snapshot
        if current is not None and current.signature == signature:
            return current
        pending = _jobs_decode_pending.get(signature)
        if pending is None:
            pending = _jobs_decode_pending[signature] = _PendingJobsDecode()
            is_leader = True
        else:
            is_leader = False

    if not is_leader:
        # Bounded wait: the leader's own try/finally below already
        # guarantees the event fires for every normal exception. This
        # timeout is a defensive backstop only, against something outside
        # ordinary Python exception handling (a forcibly killed thread, a
        # process-level crash) — fail closed with a 503-mapped error rather
        # than pin this server thread on `.wait()` forever.
        if not pending.event.wait(timeout=5):
            raise _JobsDecodeFailed(
                f"timed out waiting for an in-flight decode of {signature}",
            )
        if pending.error is not None:
            raise pending.error
        return pending.snapshot

    try:
        # Drawn inside the try (Tides review of PR #185, round 2, INFO
        # note): _next_jobs_generation() cannot practically raise (a Lock
        # plus an int increment), but if it ever did, this keeps the same
        # try/finally guarantee — the ticket is still released — rather
        # than leaving one line of the leader's critical section outside
        # the safety net the rest of this block relies on.
        generation = _next_jobs_generation()
        snapshot = _decode_jobs_snapshot(generation)
        published = _publish_jobs_snapshot(snapshot)
    except _JobsDecodeFailed as error:
        pending.error = error
        raise
    except BaseException as error:
        # Any other failure (MemoryError on a huge store, a bug in
        # _build_jobs_indices, ...) must still release every follower
        # waiting on this ticket — T3's "never leave a reader blocked
        # behind a decode" applies to a decode that fails unexpectedly, not
        # only to a clean _JobsDecodeFailed. Normalize it to the same
        # fail-closed 503 contract rather than let an exotic exception type
        # escape uncaught by capabilities().
        wrapped = _JobsDecodeFailed(f"unexpected decode failure: {error!r}")
        pending.error = wrapped
        raise wrapped from error
    else:
        pending.snapshot = published
        return published
    finally:
        # Always — success, _JobsDecodeFailed, or anything else — clear the
        # ticket and wake every follower. A leaked ticket here is exactly
        # the regression this fixes: every later reader of this signature
        # would otherwise block on pending.event.wait() forever (base's
        # `with`-locked design released on any exception; this must too).
        with _jobs_decode_dispatch_lock:
            _jobs_decode_pending.pop(signature, None)
        pending.event.set()


def _read_jobs_snapshot() -> dict[str, Any]:
    """Back-compat accessor: the decoded store only, no index. Prefer
    ``_read_jobs_snapshot_object()`` when the per-page/per-sourceKind index
    is needed too (capabilities() does)."""
    return _read_jobs_snapshot_object().data


_FAILURE_TERMINAL_STATUSES = frozenset({"failed", "error", "cancelled"})
_UNRECORDED_FAILURE_REASON = "lab_failure_reason_unrecorded"
_WRITER_FAILURE_REASON = "generation_failed_without_message"


# ECMAScript String.prototype.trim whitespace, matching the Worker validator.
# Python's default strip differs for FEFF and several C0 control characters.
_WORKER_TRIM_CHARS = (
    "\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000\ufeff"
)


def _terminal_failure_reason(error: Any, *, fallback: str) -> str:
    """Produce a nonblank reason bounded in the Worker's UTF-16 units."""
    reason = error if isinstance(error, str) else "" if error is None else str(error)
    reason = reason.strip(_WORKER_TRIM_CHARS)
    kept = []
    units = 0
    for char in reason:
        code = ord(char)
        # Avoid emitting an invalid Unicode scalar if a stored JSON value
        # contains an unpaired surrogate.
        if 0xD800 <= code <= 0xDFFF:
            char = "\ufffd"
            code = 0xFFFD
        width = 2 if code > 0xFFFF else 1
        if units + width > 300:
            break
        kept.append(char)
        units += width
    return "".join(kept).strip(_WORKER_TRIM_CHARS) or fallback


def _exception_failure_reason(error: BaseException) -> str:
    """Name a message-less executor exception without leaving an empty error."""
    return _terminal_failure_reason(
        str(error), fallback=f"{_WRITER_FAILURE_REASON}:{type(error).__name__}",
    )


def _update_job(job_id: str, **fields: Any) -> dict[str, Any] | None:
    """Merge ``fields`` onto the job and publish straight to the read cache.

    `_save_jobs` publishes this exact call's dict/list values by reference,
    not a decoded copy (that is the whole point of C1 — no re-decode after
    our own write). A caller that keeps mutating a list/dict it just passed
    in `fields` (e.g. appending to it across loop iterations) would silently
    mutate the published snapshot too. Pass a copy (`list(x)`, `dict(x)`) of
    anything you intend to keep changing after this call returns.
    """
    # Every failure transition flows through this helper. Keep durable state
    # valid even when a caller supplied None, whitespace, or str(exc) for an
    # exception class with no message.
    if fields.get("status") in _FAILURE_TERMINAL_STATUSES:
        fields["error"] = _terminal_failure_reason(
            fields.get("error"), fallback=_WRITER_FAILURE_REASON,
        )
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store["jobs"].get(job_id)
        if job is None:
            return None
        job.update(fields)
        _save_jobs(store)
        return dict(job)


def _update_source_job(job_id: str, **fields: Any) -> dict[str, Any] | None:
    """A late source worker may never revive a terminal job's windows."""
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store["jobs"].get(job_id)
        if (not isinstance(job, dict) or job.get("sourceKind") != "dossier_source_dna"
                or job.get("status") not in GENERATION_ACTIVE_STATUSES):
            return None
        job.update(fields)
        _save_jobs(store)
        return dict(job)


def _has_truck_recovery_claim(job: dict[str, Any]) -> bool:
    return (type(job.get("truckRecoveryClaimVersion")) is int
            and job["truckRecoveryClaimVersion"] == 1
            and isinstance(job.get("truckRecoveryAttemptId"), str)
            and bool(job["truckRecoveryAttemptId"]))


def _update_truck_recovery_job(job_id: str, attempt_id: str, runtime_id: str, **fields: Any) -> dict[str, Any] | None:
    if fields.get("status") in _FAILURE_TERMINAL_STATUSES:
        fields["error"] = _terminal_failure_reason(fields.get("error"), fallback=_WRITER_FAILURE_REASON)
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store.get("jobs", {}).get(job_id)
        if (not isinstance(job, dict) or job.get("sourceKind") != "truck_master_recovery"
                or not _has_truck_recovery_claim(job)
                or job.get("truckRecoveryAttemptId") != attempt_id
                or job.get("runtimeId") != runtime_id
                or job.get("status") not in GENERATION_ACTIVE_STATUSES):
            return None
        job.update(fields)
        _save_jobs(store)
        return dict(job)


def _has_slideshow_runner_claim(job: dict[str, Any]) -> bool:
    return (type(job.get("slideshowClaimVersion")) is int
            and job["slideshowClaimVersion"] == 1
            and isinstance(job.get("slideshowAttemptId"), str)
            and bool(job["slideshowAttemptId"]))


def _update_slideshow_job(job_id: str, attempt_id: str, runtime_id: str, **fields: Any) -> dict[str, Any] | None:
    if fields.get("status") in _FAILURE_TERMINAL_STATUSES:
        fields["error"] = _terminal_failure_reason(fields.get("error"), fallback=_WRITER_FAILURE_REASON)
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store.get("jobs", {}).get(job_id)
        if (not isinstance(job, dict) or job.get("sourceKind") != "syzygy_slideshow"
                or not _has_slideshow_runner_claim(job)
                or job.get("slideshowAttemptId") != attempt_id
                or job.get("runtimeId") != runtime_id
                or job.get("status") not in GENERATION_ACTIVE_STATUSES):
            return None
        job.update(fields)
        _save_jobs(store)
        return dict(job)


def _has_source_runner_claim(job: dict[str, Any]) -> bool:
    version = job.get("sourceClaimVersion")
    return type(version) is int and version == 1


def _update_source_import_attempt(job_id: str, attempt_id: str | None, **fields: Any) -> dict[str, Any] | None:
    """A prior import attempt cannot write over a retry or a terminal result."""
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store["jobs"].get(job_id)
        if (not isinstance(job, dict) or job.get("sourceKind") != "page_source_import"
                or job.get("sourceImportAttemptId") != attempt_id
                or job.get("status") not in GENERATION_ACTIVE_STATUSES):
            return None
        job.update(fields)
        _save_jobs(store)
        return dict(job)


async def _settle_source_import_update(job_id: str, attempt_id: str | None, **fields: Any) -> dict[str, Any] | None:
    """Keep the import claim until its actual persistence thread settles."""
    import contextvars
    import functools

    context = contextvars.copy_context()
    call = functools.partial(context.run, _update_source_import_attempt, job_id, attempt_id, **fields)
    worker = asyncio.get_running_loop().run_in_executor(None, call)
    cancelled = False
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancelled = True
    try:
        result = worker.result()
    finally:
        if cancelled:
            raise asyncio.CancelledError
    return result


def _has_source_import_claim(job: dict[str, Any]) -> bool:
    version = job.get("sourceImportClaimVersion")
    attempt = job.get("sourceImportAttemptId")
    return type(version) is int and version == 1 and isinstance(attempt, str) and bool(re.fullmatch(r"[0-9a-f]{32}", attempt))


def _checkpointed_generation(job: dict[str, Any]) -> bool:
    return job.get("sourceKind") == "generated" and job.get("generationCheckpointVersion") == 1


def _needs_generation_resume(job: dict[str, Any]) -> bool:
    return (_checkpointed_generation(job) and job.get("status") in GENERATION_ACTIVE_STATUSES
            and (job.get("runtimeId") != _GENERATION_RUNTIME_ID or job.get("resumePending") is True))


def _save_prediction_checkpoint(job_id: str, key: int | str, record: dict) -> None:
    # Attempt 0 of call i keeps the original key "i"; a moderation retry uses
    # its own "i:k" key, so it never resumes or overwrites the refused prediction.
    with lock_for(_jobs_path()):
        store = _load_jobs()
        job = store["jobs"][job_id]
        if job.get("status") not in GENERATION_ACTIVE_STATUSES:
            raise RuntimeError("generation_checkpoint_job_not_active")
        job.setdefault("providerCheckpoints", {})[str(key)] = record
        _save_jobs(store)


async def _settle_source_call(operation, *args, **kwargs):
    """Drain a source-owned thread before any job/page claim can unwind."""
    context = contextvars.copy_context()
    call = functools.partial(context.run, operation, *args, **kwargs)
    worker = asyncio.get_running_loop().run_in_executor(None, call)
    cancellation = None
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError as error:
            cancellation = cancellation or error
        except BaseException:
            # Retrieve the settled error below, preserving an earlier cancel.
            break
    try:
        result = worker.result()
    finally:
        if cancellation is not None:
            raise cancellation
    return result


async def _settle_source_update(job_id: str, **fields: Any) -> dict[str, Any] | None:
    """Persist only while the source job is active, retaining the claim."""
    return await _settle_source_call(_update_source_job, job_id, **fields)


_SETUP_RETRY_DELAY_SECONDS = 1.0


def _job_row_is_active(job_id: str) -> bool:
    with lock_for(_jobs_path()):
        job = _load_jobs()["jobs"].get(job_id)
    return isinstance(job, dict) and job.get("status") in GENERATION_ACTIVE_STATUSES


async def _job_still_active(job_id: str) -> bool:
    try:
        return await asyncio.to_thread(_job_row_is_active, job_id)
    except Exception:
        return False


async def _guarded_job_runner(runner, job_id: str, setup_error: str) -> None:
    """Terminalize a runner whose setup raised before its own try block.

    The generation/source runners validate and persist their terminal states
    inside their own try/except once past setup, but their setup (recipe
    resolution, mkdir, option parsing, manifest decode) runs before that try.
    An exception there would otherwise escape the task, its done-callback
    would drop the only live task reference, and the durable row would stay
    queued/running with the current runtime id — which same-runtime expiry
    (job_status) cannot reclaim. Consume it here so the job always reaches a
    terminal state instead of becoming a permanent ghost.
    """
    try:
        try:
            await runner(job_id)
        except HTTPException as error:
            # A "job not found" from the runner's own lookups is not a verdict
            # on the job: the lookups run before any cut starts, so when the
            # row is still there and still active, one more attempt is safe.
            if not (error.status_code == 404 and error.detail == "job not found"
                    and await _job_still_active(job_id)):
                raise
            log.warning("%s runner lost its job lookup for %s; retrying once",
                        setup_error, job_id)
            await asyncio.sleep(_SETUP_RETRY_DELAY_SECONDS)
            await runner(job_id)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        log.exception("%s runner failed outside its guarded body", setup_error)
        failure = {
            "status": "failed", "error": f"{setup_error}:{str(error)[:300]}",
            "completedAt": datetime.now(timezone.utc).isoformat(),
        }
        if setup_error == "source_setup_failed":
            # Setup raised after the runner claim was released. Another live
            # runner may have acquired it in the meantime; never fail its job.
            with runner_lock(_jobs_path(), job_id) as acquired:
                if acquired:
                    await _settle_source_update(job_id, **failure)
        else:
            await asyncio.to_thread(_update_job, job_id, **failure)


def _get_job_or_404(job_id: str) -> dict[str, Any]:
    if not re.match(rf"^{JOB_ID_PREFIX}[0-9a-f]{{16}}$", job_id or ""):
        raise HTTPException(status_code=404, detail="job not found")
    job = _load_jobs()["jobs"].get(job_id)
    if job is None:
        # The read above takes no lock. Before declaring a job lost (which
        # fails a running refill as ``source_setup_failed:404: job not
        # found``), read once more behind the writers' lock so a read that
        # raced a store write cannot report a job that is really there.
        with lock_for(_jobs_path()):
            job = _load_jobs()["jobs"].get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


async def _get_job_or_404_async(job_id: str) -> dict[str, Any]:
    """`_get_job_or_404` with the store decode off the event loop."""
    return await asyncio.to_thread(_get_job_or_404, job_id)


def _get_job_snapshot_or_404(job_id: str) -> dict[str, Any]:
    """Read-only job row served from the shared decoded-snapshot cache.

    The caller must not mutate the returned row. An unchanged store file costs
    one stat(); a changed one is decoded once for all concurrent readers.
    """
    if not re.match(rf"^{JOB_ID_PREFIX}[0-9a-f]{{16}}$", job_id or ""):
        raise HTTPException(status_code=404, detail="job not found")
    try:
        job = _read_jobs_snapshot_object().data["jobs"].get(job_id)
    except _JobsDecodeFailed as error:
        raise HTTPException(
            status_code=503, detail="job store temporarily unavailable",
        ) from error
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return job


# Defense-in-depth mirror of the plane's assertNoFreeFormPrompt: no field
# anywhere in the job body may look like prompt text. Recipe authoring
# stays in the Lab; the plane picks recipes, never words.
PROMPT_FIELD_RE = re.compile(r"(prompt|instruction|message)", re.IGNORECASE)


def _reject_prompt_fields(value: Any, path: str = "job") -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if PROMPT_FIELD_RE.search(str(key)):
                raise HTTPException(
                    status_code=400,
                    detail=f"free-form prompt fields are not accepted ({path}.{key})",
                )
            _reject_prompt_fields(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _reject_prompt_fields(item, f"{path}[{index}]")
