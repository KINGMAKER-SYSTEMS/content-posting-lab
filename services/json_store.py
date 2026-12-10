"""
Shared atomic JSON load/save.

The lab's data layers (telegram_config.json, page_roster.json,
content_requests.json, upload_jobs.json) all persisted JSON the same way:
read with a try/except that falls back to an empty value on missing/corrupt
files, and write via a tmp file + rename so a reader never sees a partial.
That pattern was copy-pasted four times. It lives here once.

The atomic write (tmp + flush + fsync + os.replace) is the proven one: a raw
open('w')+dump left the upload-job queue truncated/wiped if the process
crashed mid-write (a P0). Do not weaken it.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

import orjson

# Matches the tmp sidecars atomic_save creates: ``<name>.<pid>.<tid>.tmp``.
# Used to find orphans left by a crash between fsync and os.replace.
_TMP_RE = re.compile(r"\.(\d+)\.\d+\.tmp$")

# Per-path reentrant locks so a load-modify-save transaction can be serialized.
# atomic_save only atomizes the write; it does NOT stop two concurrent
# read-modify-write callers from clobbering each other (TOCTOU). The setters in
# services/telegram.py run as sync calls from async routers (FastAPI's sync
# threadpool, the bot thread, asyncio.to_thread), so the racing callers share a
# process — a threading lock is enough. Reentrant so a transaction that calls
# another transaction on the same file doesn't self-deadlock.
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


class JsonStoreUnavailable(RuntimeError):
    """An existing durable store cannot safely be read or mutated."""


def load_mapping(path: Path | str, *, missing: Callable[[], dict]) -> dict:
    """Read durable state, initializing only genuinely missing first-use files.

    Existing invalid/unreadable bytes must never become an empty mutation base.
    ``atomic_load`` retains its best-effort contract for caches and sidecars.
    """
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        if not p.is_symlink():
            return missing()
        raise JsonStoreUnavailable(f"{p.name} is unavailable") from exc
    except (OSError, ValueError) as exc:
        raise JsonStoreUnavailable(f"{p.name} is unavailable") from exc
    if not isinstance(data, dict):
        raise JsonStoreUnavailable(f"{p.name} has invalid contents")
    return data


def lock_for(path: Path | str) -> threading.RLock:
    """Return the process-wide reentrant lock guarding mutations to ``path``."""
    key = str(Path(path))
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = _LOCKS[key] = threading.RLock()
        return lock


def _pid_alive(pid: int) -> bool:
    """True if a process with ``pid`` currently exists (POSIX ``kill(pid, 0)``)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Exists but owned by another user — treat as alive (don't reap it).
        return True
    except OSError:
        return True
    return True


def _sweep_orphan_tmps(p: Path) -> None:
    """Remove tmp sidecars of ``p`` whose owning process is no longer alive.

    A crash between fsync and ``os.replace`` orphans a ``<name>.<pid>.<tid>.tmp``.
    atomic_load never reads it (it reads ``path``), so it's not a correctness bug,
    but on the long-lived Railway volume the orphans accumulate and waste space.
    We only reap tmps whose pid is dead, so an in-flight concurrent writer's tmp
    is never touched. Best-effort: any error here is swallowed.
    """
    try:
        siblings = list(p.parent.glob(f"{p.name}.*.tmp"))
    except OSError:
        return
    for tmp in siblings:
        m = _TMP_RE.search(tmp.name)
        if not m:
            continue
        pid = int(m.group(1))
        if pid == os.getpid() or _pid_alive(pid):
            continue
        try:
            tmp.unlink()
        except OSError:
            pass


def atomic_load(path: Path | str, *, default: Any = None) -> Any:
    """Load JSON from ``path``. Returns ``default`` if the file is missing or corrupt."""
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, ValueError):
        return default


def atomic_save(
    path: Path | str,
    data: Any,
    *,
    default: Callable[[Any], Any] | None = None,
    capture_stat: bool = False,
) -> os.stat_result | None:
    """Atomically write ``data`` as JSON to ``path`` (tmp file, fsync, then rename).

    ``default`` is the json.dump fallback serializer (e.g. ``str`` for datetimes).

    The tmp file gets a unique per-writer suffix (pid+thread) so two concurrent
    ``atomic_save`` calls on the same path don't share one tmp and clobber/race
    each other's bytes — without it the second caller's ``os.replace`` could hit
    a half-written or already-renamed-away tmp. On any failure (serialize, fsync,
    replace) the tmp is removed so it never leaks or poisons a later save; the
    pre-existing ``path`` is left untouched because the write went to tmp first.

    With ``capture_stat``, verify the renamed file against the serialized
    bytes and return its metadata. A different writer can replace the path
    or rewrite the file before the caller resumes. An unavailable or changed
    file leaves the write committed and returns no metadata.
    """
    p = Path(path)
    tmp = p.with_suffix(f"{p.suffix}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w+b") as f:
            # One-shot encoding instead of millions of Python writes while the
            # growing generation ledger holds the API. orjson writes the same
            # compact UTF-8 JSON ~10x faster (114 MB job store: 0.59 s -> 0.06 s,
            # byte-identical on the live file). The PASSTHROUGH options send
            # datetime/dataclass to ``default`` exactly like the stdlib encoder.
            # Anything orjson refuses (non-str keys, ints beyond 64 bits, dict
            # subclasses) raises TypeError and takes the unchanged stdlib line.
            # Known gap: orjson writes a non-finite float as null where stdlib
            # writes NaN/Infinity; no store holds one (checked 2026-12-10).
            try:
                payload = orjson.dumps(
                    data,
                    default=default,
                    option=orjson.OPT_PASSTHROUGH_DATETIME | orjson.OPT_PASSTHROUGH_DATACLASS,
                )
            except TypeError:
                payload = json.dumps(data, ensure_ascii=False, default=default,
                                     separators=(",", ":")).encode("utf-8")
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
            if capture_stat:
                # Minimize work between rename and snapshot publication.
                _sweep_orphan_tmps(p)
                os.replace(tmp, p)
                try:
                    before = os.fstat(f.fileno())
                    f.seek(0)
                    if f.read(len(payload) + 1) != payload:
                        return None
                    after = os.fstat(f.fileno())
                    if (before.st_ctime_ns, before.st_mtime_ns, before.st_size) == (
                        after.st_ctime_ns, after.st_mtime_ns, after.st_size
                    ):
                        return after
                except OSError:
                    pass
                return None
        os.replace(tmp, p)
        _sweep_orphan_tmps(p)
    except Exception:
        # ponytail: best-effort cleanup; a crash between fsync and replace can
        # still orphan a tmp, but a stale tmp never breaks atomic_load (it reads
        # `path`, not the tmp) and the unique suffix keeps it out of the way.
        # Catch Exception (not BaseException) so SystemExit/KeyboardInterrupt
        # propagate cleanly during shutdown — a stale tmp is harmless either way.
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return None
