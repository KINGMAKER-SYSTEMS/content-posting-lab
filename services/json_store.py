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
import math
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

try:
    import orjson
except ImportError:  # the wheel missing must never stop saves or reads: stdlib only
    orjson = None

def _has_non_finite_float(data: Any) -> bool:
    """True when the stdlib encoder must write ``data``: a NaN or +-Infinity
    anywhere (including inside dict/list/tuple subclasses, which orjson also
    writes), or a container reached twice. Reached twice covers a cycle
    (``x = []; x.append(x)``), which must raise the stdlib's
    ValueError("Circular reference") as before instead of looping here; a
    plain shared sub-object takes the stdlib line too, which writes the same
    bytes. Iterative, ~0.3 s on the 114 MB job store."""
    stack = [data]
    seen: set[int] = set()
    isfinite = math.isfinite
    while stack:
        item = stack.pop()
        if isinstance(item, (dict, list, tuple)):
            key = id(item)
            if key in seen:
                return True
            seen.add(key)
            stack.extend(item.values() if isinstance(item, dict) else item)
        elif isinstance(item, float) and not isfinite(item):
            return True
    return False


class _NonFiniteFromDefault(TypeError):
    """A ``default`` result held NaN/Infinity: take the stdlib line."""


def _checked_default(default: Callable[[Any], Any]) -> Callable[[Any], Any]:
    # orjson encodes what ``default`` returns without the pre-scan having seen
    # it; a non-finite float there must not become null either.
    def wrapped(value: Any) -> Any:
        out = default(value)
        if _has_non_finite_float(out):
            raise _NonFiniteFromDefault("non-finite float from default")
        return out
    return wrapped


def _encode(data: Any, default: Callable[[Any], Any] | None) -> bytes:
    """The bytes atomic_save writes: compact UTF-8 JSON, unicode raw, insertion
    order. orjson encodes ~10x faster (114 MB job store: 0.59 s -> 0.06 s);
    the stdlib encoder is used whenever orjson would write something else:
    - a NaN/Infinity anywhere (orjson writes null; stdlib writes NaN/Infinity,
      which the readers tell apart from None), checked before encoding;
    - anything orjson refuses (non-str keys, ints beyond 64 bits, dict
      subclasses): TypeError;
    - orjson not installed.
    The PASSTHROUGH options send datetime/dataclass to ``default`` exactly like
    the stdlib encoder. Every value reads back the same either way. The bytes
    are the stdlib's except that orjson spells float exponents shorter
    (1e-07 -> 1e-7, 1e+300 -> 1e300): same number, different text."""
    if orjson is not None and not _has_non_finite_float(data):
        try:
            return orjson.dumps(
                data,
                default=_checked_default(default) if default is not None else None,
                option=orjson.OPT_PASSTHROUGH_DATETIME | orjson.OPT_PASSTHROUGH_DATACLASS,
            )
        except TypeError:
            pass
    return json.dumps(data, ensure_ascii=False, default=default, separators=(",", ":")).encode("utf-8")


# Matches the tmp sidecars atomic_save creates: ``<name>.<pid>.<tid>.tmp``.
# Used to find orphans left by a crash between fsync and os.replace.
_TMP_RE = re.compile(r"\.(\d+)\.(\d+)\.tmp$")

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


# Sidecars this process left behind for a thread that has exited are only
# reaped once they are this old: a tid can be reused by a new thread, whose own
# fresh sidecar must never be unlinked out from under its os.replace.
OWN_DEAD_TID_MIN_AGE_SECONDS = 3600.0


def _tid_alive_in_this_process(tid: int) -> bool:
    """True when ``tid`` may still be a live writer thread of this process.

    ``atomic_save`` names its sidecar with ``threading.get_ident()``, so a live
    Python thread with that ident means the writer can still rename it. A
    kernel task id under /proc/self/task counts too, in case a sidecar was
    named by native id. Where /proc is missing a tid that matches no live
    Python thread is a finished thread's ident.
    """
    try:
        if any(thread.ident == tid for thread in threading.enumerate()):
            return True
    except Exception:  # pragma: no cover - defensive: never reap on doubt
        return True
    tasks = Path("/proc/self/task")
    try:
        if not tasks.is_dir():
            return False
        return (tasks / str(tid)).exists()
    except OSError:
        return True


def sweep_orphan_tmps(
    p: Path,
    *,
    own_dead_tid_min_age_seconds: float = OWN_DEAD_TID_MIN_AGE_SECONDS,
) -> int:
    """Remove ``<name>.<pid>.<tid>.tmp`` sidecars whose writer cannot be running.

    A sidecar is reaped only when:
      * its pid is dead (``_pid_alive`` false), so no writer can still rename
        it — an in-flight sidecar of a live other process is never unlinked;
      * or its pid is this process and its tid is no longer a live task here,
        and the sidecar is older than ``own_dead_tid_min_age_seconds``.

    A restarted container process is PID 1 again, so "pid == os.getpid()" alone
    would keep yesterday's sidecars forever; the tid tells our own live writers
    apart from the previous run's leftovers. Best-effort: errors are swallowed.
    """
    now = time.time()
    removed = 0
    try:
        siblings = list(p.parent.glob(f"{p.name}.*.tmp"))
    except OSError:
        return 0
    for tmp in siblings:
        m = _TMP_RE.search(tmp.name)
        if not m:
            continue
        pid, tid = int(m.group(1)), int(m.group(2))
        if pid == os.getpid():
            if _tid_alive_in_this_process(tid):
                continue
            try:
                if now - tmp.stat().st_mtime < own_dead_tid_min_age_seconds:
                    continue
            except OSError:
                continue
        elif _pid_alive(pid):
            continue
        try:
            tmp.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def _sweep_orphan_tmps(p: Path) -> None:
    """Remove tmp sidecars of ``p`` whose owning writer is gone.

    A crash between fsync and ``os.replace`` orphans a ``<name>.<pid>.<tid>.tmp``.
    atomic_load never reads it (it reads ``path``), so it's not a correctness bug,
    but on the long-lived Railway volume the orphans accumulate and waste space.
    ``sweep_orphan_tmps`` only reaps tmps whose writer cannot still be running,
    so an in-flight concurrent writer's tmp is never touched.
    """
    sweep_orphan_tmps(p)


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
            payload = _encode(data, default)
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
