"""Bound the growing control_plane_jobs.json store by archiving old terminal jobs.

The plane persists every job forever. The whole file is re-decoded + re-encoded
under one global lock on every write, and (before #185) on every capabilities
poll, so unbounded growth is the root cause of the 499s. #185 fixes the READ
side; this module fixes the FILE side.

Design (see zcode/lab-jobstore-compaction-criteria.md, K1-K8):

* Only terminal jobs (completed/failed/cancelled) older than ``retention_days``
  are archived. ``retention_days`` (30) covers every K1 reader's stated minimum
  window with margin (re-inventoried 2026-12-10, see K1-READERS.md): the Worker
  polls status then downloads artifacts soon after terminal (no long poll), and
  the §42 provider self-report needs >=8 days of attempt rows. The two readers
  with a window longer than 10 days — the TRIAL similarity gate's 30-day
  fingerprint window and the "never the same look twice" most-recent-cut seed —
  now also read their compact facts from ``archiveIndex``
  (``clipFingerprints``, ``latestSourceCut``), so retention 10 is proven safe
  (tests/test_job_store_retention_build2.py passes the boundary and
  full-vs-compact equality at ``retention_days=10``). The default stays 30
  for now: lowering it archives the 19-day-old bound cut that nine
  date-pinned tests in tests/test_page_source_library.py fixture around
  ("not today's bound cut"), and those tests may not be edited from this
  build. Refresh those fixtures' bound-cut dates, set
  ``DEFAULT_RETENTION_DAYS = 10``, and update
  test_retention_default_stays_30 in the same change.
* Archived jobs are appended, one JSON object per line, to an append-only
  ``control_plane_jobs.archive-<YYYYMM>.jsonl`` on the same volume. Complete
  records are never deleted or rewritten; a torn final frame is truncated
  before retrying its full record.
* Every permanent fact a live reader still needs from an archived job is
  folded into a compact durable index stored in the store itself under
  ``archiveIndex`` (version 1). The readers merge that index, so "full store"
  answers equal "compact store + index" answers exactly.
* Compaction runs INSIDE the Lab process under ``lock_for(_jobs_path())`` and
  writes the store through ``atomic_save`` (tmp + fsync + os.replace), so a
  crash leaves either the old or the new store valid. The archive append is
  idempotent: a re-run skips jobIds already present in the archive (the only
  way a duplicate can arise is a crash between the append and the store
  commit, and the retry re-archives the same ids).
* Each run is bounded (batch cap) so it can run incrementally instead of
  holding the writer lock for an unbounded time.

Orthogonality to #185: this module only writes the store via ``atomic_save``.
That ``os.replace`` changes inode/ctime/size, which is exactly the signature
``_read_jobs_snapshot`` keys on, so a post-compaction read re-decodes the
compacted file correctly. No other snapshot state is touched.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from services.clip_similarity import SIMILARITY_WINDOW_DAYS

TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled"})
# Shared with every live no-repeat reader. Because archived jobs are terminal,
# membership in this set is effectively completed-only during index folding.
SOURCE_DNA_UNAVAILABLE_STATUSES = frozenset({"queued", "running", "completed"})
ARCHIVE_INDEX_KEY = "archiveIndex"
ARCHIVE_INDEX_VERSION = 1
# Advisory scan position only; old versions ignore it and may repeat or starve.
COMPACTION_SCAN_NEXT_KEY = "compactionScanNextJobId"
NEXT_INSERT_SEQ_KEY = "nextInsertSeq"
INSERT_SEQ_KEY = "insertSeq"
DEFAULT_RETENTION_DAYS = 30
DEFAULT_BATCH_SIZE = 2000
DEFAULT_SIZE_THRESHOLD_BYTES = 50 * 1024 * 1024
# Size STUCK line (house rule: every queue/store states its own state). After
# each compaction pass the store logs one line naming its size against this
# cap; STUCK when the file is still over cap after the pass.
SIZE_CAP_BYTES = 60 * 1024 * 1024
# §42 (lab-provider-selfreport-criteria.md) needs at least 8 days of per-attempt
# rows. The default retention above comfortably exceeds this; the constant is
# kept here to document the floor the compaction must never drop below.
PROVIDER_ATTEMPT_RETENTION_DAYS = 8

# The truck recipe id whose completed generated clips remain live re-crop
# candidates and therefore need their full manifests preserved in the index
# (not just their dedupe sha256).
TRUCK_RECIPE_ID = "truck-scenic:master"

_SHA256_RE = __import__("re").compile(r"[0-9a-f]{64}")
log = logging.getLogger("job_store_compaction")


class ArchiveIndexUnreadable(RuntimeError):
    """Compaction cannot safely preserve the existing archive authority."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"index_unreadable {reason}")


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _to_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def terminal_timestamp(job: dict[str, Any]) -> datetime | None:
    """The instant a job became terminal (completedAt, else createdAt)."""
    return _parse_iso(job.get("completedAt")) or _parse_iso(job.get("createdAt"))


def allocate_insert_seq(store: dict[str, Any]) -> int:
    """Allocate durable insertion order while the caller holds the job lock."""
    value = store.get(NEXT_INSERT_SEQ_KEY, 1)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ArchiveIndexUnreadable(f"bad_next_insert_seq value={value!r}")
    store[NEXT_INSERT_SEQ_KEY] = value + 1
    return value


def archivable_job_ids(store: dict[str, Any], cutoff: datetime) -> list[str]:
    """Terminal jobs strictly older than ``cutoff``, in insertion order."""
    jobs = store.get("jobs", {})
    out: list[str] = []
    for job_id, job in jobs.items():
        if not isinstance(job, dict) or job.get("status") not in TERMINAL_STATUSES:
            continue
        stamped = terminal_timestamp(job)
        if stamped is None or stamped >= cutoff:
            continue
        out.append(job_id)
    return out


def archive_path_for(store_path: Path, when: datetime) -> Path:
    """Append-only archive file for the month of ``when``, next to the store."""
    return store_path.with_name(f"{store_path.name}.archive-{when:%Y%m}.jsonl")


def oldest_terminal_age_days(jobs: Any, now: datetime) -> int:
    """Age in whole days of the oldest terminal job still in the live store.

    Non-terminal jobs, malformed rows and rows without a readable timestamp
    are not terminal jobs and do not count. An empty store reads as 0.
    """
    if isinstance(jobs, dict):
        jobs = jobs.values()
    oldest: float | None = None
    for job in jobs:
        if not isinstance(job, dict) or job.get("status") not in TERMINAL_STATUSES:
            continue
        stamped = terminal_timestamp(job)
        if stamped is None:
            continue
        age = max(0.0, (now - stamped).total_seconds())
        if oldest is None or age > oldest:
            oldest = age
    return int(oldest // 86400) if oldest is not None else 0


def state_line(
    size_bytes: int,
    cap_bytes: int,
    jobs_count: int,
    oldest_age_days: int,
    last_compaction_iso: str,
    *,
    stuck: bool,
) -> str:
    """The one line a compaction pass logs about the store's own state."""
    state = "STUCK" if stuck else "OK"
    return (
        f"job-store {size_bytes / (1024 * 1024):.1f}/{cap_bytes / (1024 * 1024):.1f} cap, "
        f"jobs {jobs_count}, oldest terminal {oldest_age_days} d, "
        f"last compaction {last_compaction_iso}, state {state}"
    )


def read_archive_index(store: Any) -> dict[str, Any]:
    """The one reader of a store's archive index (tests/test_archive_index_single_reader.py
    fails if any other code reads the key). A missing key means nothing has been
    archived yet: {}. A dict is the index. Anything else, null included, is
    unreadable and raises, exactly as compact_job_store refuses the same store:
    unknown archive history is never read as "nothing used"."""
    if ARCHIVE_INDEX_KEY not in store:
        return {}
    index = store[ARCHIVE_INDEX_KEY]
    if not isinstance(index, dict):
        raise ArchiveIndexUnreadable(f"not_a_dict type={type(index).__name__}")
    return index


def carry_archive_index(store: Any) -> dict[str, Any]:
    """{ARCHIVE_INDEX_KEY: raw value} for a narrowed view of ``store``, or {}
    when the key is missing. The value is passed on untouched so the view's
    reader (read_archive_index) refuses exactly what the full store's would."""
    return {ARCHIVE_INDEX_KEY: store[ARCHIVE_INDEX_KEY]} if ARCHIVE_INDEX_KEY in store else {}


# The seed sections' coverage stamp. Only a rebuild that read every archive
# file (or a brand-new index) writes it; an index without the current stamp
# (latestSourceCut / clipFingerprints written by an earlier build, possibly
# from a partial batch) is rebuilt once from the archives before it is trusted.
SEED_COVERAGE_KEY = "seedCoverage"
SEED_COVERAGE_VERSION = 3


def empty_index() -> dict[str, Any]:
    return {
        SEED_COVERAGE_KEY: {"version": SEED_COVERAGE_VERSION},
        "version": ARCHIVE_INDEX_VERSION,
        "sourceIdentities": {},       # pageId -> sorted list of canonical identities
        "sourceDnaCuts": [],          # completed dossier_source_dna cut projections
        "slideshow": [],              # {pageId, sourceLibraryId, signature, mediaKeys}
        "truckRecoveryMasters": [],   # sha256 of recovered masters (permanent)
        "truckCandidateJobs": [],     # completed generated truck clips (re-crop)
        "usedClipSha256": {},         # pageId -> sorted list of clip sha256
        # pageId -> [{sha256, jobId, masterSha256, cutRows, keys}] for
        # source-job clips (keys: the master's identities as [kind, value]
        # pairs), or None when the page's clips were archived before this
        # record existed (unknown history; services/page_source_library.py
        # reads it)
        "sourceDnaClips": {},
        # pageId -> archive fingerprint (name -> [size, mtime_ns]) at the last
        # rebuild attempt that left the page unknown; retried on a change only
        "sourceDnaClipsTried": {},
        "providerHealth": {},         # key_id -> carried-forward streak/last-* state
        # pageId -> {jobId, completedAt, insertSeq, clipSpeed, clipCrop, clipTransforms}
        # of the newest archived completed source cut: the "never the same
        # look twice" seed (services/control_plane_job_media.py reads it)
        "latestSourceCut": {},
        # pageId -> [{clipId, completedAt, fingerprint}] for archived
        # completed clips that carry a TRIAL similarity fingerprint
        # (services/clip_similarity.py reads them through its 30-day window)
        "clipFingerprints": {},
    }


def _canonical_identity(value: Any) -> str | None:
    from services.control_plane_sources import canonical_source_identity
    return canonical_source_identity(value)


def _clip_sha256s(job: dict[str, Any]) -> list[str]:
    out: list[str] = []
    clips = job.get("clips", [])
    if not isinstance(clips, list):
        raise ValueError("completed_clips_not_a_list")
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        digest = clip.get("sha256")
        if isinstance(digest, str) and _SHA256_RE.fullmatch(digest):
            out.append(digest)
    return out


def _source_clip_rows(job: dict[str, Any]) -> list[tuple[str | None, str | None, int, list[list[str]]]]:
    """(clip digest or None, its master sha, cut rows of this job on that
    master, the master's identities as sorted [kind, value] pairs) per clip.
    The identities (footage keys, bytes, storage address) keep the footage
    named after the job itself leaves the live store; a clip that cannot name
    its master has none."""
    from services.page_source_library import descriptor_identities  # the library owns the key space

    source_cuts = job.get("sourceCuts", [])
    rows_by_master: dict[str, int] = {}
    if isinstance(source_cuts, list):
        for cut in source_cuts:
            sha = cut.get("masterSha256") if isinstance(cut, dict) else None
            if isinstance(sha, str):
                rows_by_master[sha] = rows_by_master.get(sha, 0) + 1
    out: list[tuple[str | None, str | None, int, list[list[str]]]] = []
    for clip in job.get("clips", []):
        if not isinstance(clip, dict):
            continue
        digest = clip.get("sha256")
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            # A clip that cannot name its bytes is still recorded (digest
            # None), so the page's archived history reads as unknown rather
            # than as if the clip had never been posted.
            digest = None
        source = clip.get("source")
        master = source.get("master") if isinstance(source, dict) else None
        sha = master.get("sha256") if isinstance(master, dict) else None
        master_sha = sha if isinstance(sha, str) and sha else None
        keys = sorted(list(pair) for pair in descriptor_identities(master)) if isinstance(master, dict) else []
        out.append((digest, master_sha, rows_by_master.get(master_sha, 0) if master_sha else 0, keys))
    return out


@dataclass
class ArchiveScan:
    """Whole job records read from the month archives, with what was read.

    ``files`` is the archives' fingerprint (name -> [size, mtime_ns]) at the
    read; a page that could not be rebuilt remembers it, so the archives are
    read again only once a file changed or a new one appeared. ``bad_lines``
    counts lines skipped as undecodable or incomplete.
    """

    records: list[dict[str, Any]] = field(default_factory=list)
    bad_lines: int = 0
    files: dict[str, list[int]] = field(default_factory=dict)

    def __iter__(self):
        return iter(self.records)


def _archive_files(store_path: Path) -> list[Path]:
    return sorted(
        candidate for candidate in store_path.parent.glob(f"{store_path.name}.archive-*.jsonl")
        if candidate.is_file()
    )


def archive_fingerprint(store_path: Path) -> dict[str, list[int]]:
    """name -> [size, mtime_ns] of every month archive (a stat, no read)."""
    out: dict[str, list[int]] = {}
    for archive in _archive_files(store_path):
        try:
            stat = archive.stat()
        except OSError:
            continue
        out[archive.name] = [stat.st_size, stat.st_mtime_ns]
    return out


def read_archived_jobs(store_path: Path) -> ArchiveScan:
    """Every whole job record in the store's month archives.

    Lines are read as bytes and decoded one at a time: archives are written
    with ``ensure_ascii=False`` and only the current month's tail is repaired,
    so a cut-off multi-byte character in an older file is one skipped (and
    counted) line, never a failed pass.
    """
    scan = ArchiveScan(files=archive_fingerprint(store_path))
    for archive in _archive_files(store_path):
        try:
            with archive.open("rb") as handle:
                for raw in handle:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        record = json.loads(raw.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        scan.bad_lines += 1
                        continue
                    if isinstance(record, dict):
                        scan.records.append(record)
                    else:
                        scan.bad_lines += 1
        except OSError:
            continue
    return scan


def seed_coverage_current(index: dict[str, Any]) -> bool:
    stamp = index.get(SEED_COVERAGE_KEY)
    return isinstance(stamp, dict) and stamp.get("version") == SEED_COVERAGE_VERSION


def rebuild_wanted(index: dict[str, Any], fingerprint: dict[str, list[int]]) -> bool:
    """True when a compaction pass would read the archives: the index lacks a
    section's coverage entirely (latestSourceCut / clipFingerprints from before
    this index carried them — unknown history that must be backfilled from the
    archive records), the per-clip source record is missing, or an unknown page
    was last tried against different archive files (changed, or new) than
    ``fingerprint``."""
    if not index:
        return False
    if "latestSourceCut" not in index or "clipFingerprints" not in index:
        return True
    if not seed_coverage_current(index):
        return True
    if index.get(SEED_UNKNOWN_PAGES_KEY) and index.get(SEED_BACKFILL_TRIED_KEY) != fingerprint:
        # Pages left unknown by an unreadable archived record: try again once
        # the archive files changed (a repaired or new file), not every pass.
        return True
    clips_by_page = index.get("sourceDnaClips")
    if not isinstance(clips_by_page, dict):
        return True
    tried = index.get("sourceDnaClipsTried") or {}
    return any(
        entry is None and tried.get(pid) != fingerprint
        for pid, entry in clips_by_page.items()
    )


def derive_source_dna_clips(
    index: dict[str, Any], jobs: Iterable[dict[str, Any]], page_ids: Iterable[str],
) -> dict[str, list[dict[str, Any]] | None]:
    """Per-clip source evidence for ``page_ids`` rebuilt from whole job records.

    A page's entry is a list only when every clip digest the index holds for
    it (``usedClipSha256``) is found again on a job record that the extractor
    reads whole; then the list is exactly what archiving those records would
    have written. Otherwise the page stays None (unknown): a record missing,
    unreadable or malformed means footage whose spans cannot be attributed.
    """
    wanted = set(page_ids)
    found: dict[str, set[str]] = {pid: set() for pid in wanted}
    rows: dict[str, list[dict[str, Any]]] = {pid: [] for pid in wanted}
    broken: set[str] = set()
    for job in jobs:
        if not isinstance(job, dict):
            continue
        pid = job.get("pageId")
        if pid not in wanted:
            continue
        try:
            entries = extract_index_entries(job)
        except ValueError:
            broken.add(pid)
            continue
        for (_, digest) in entries["usedClipSha256"]:
            found[pid].add(digest)
        rows[pid].extend(row for (_, row) in entries["sourceDnaClips"])
    out: dict[str, list[dict[str, Any]] | None] = {}
    known = index.get("usedClipSha256") or {}
    for pid in wanted:
        digests = known.get(pid)
        if pid in broken or not isinstance(digests, list) or not set(digests) <= found[pid]:
            out[pid] = None
        else:
            out[pid] = rows[pid]
    return out


def rebuild_source_dna_clips(
    store: dict[str, Any], page_id: str, archived_jobs: Iterable[dict[str, Any]],
) -> list[dict[str, Any]] | None:
    """One-shot: replace a page's unknown (None) per-clip record from whole job
    records (the month archives, plus the live store in case the job is still
    there). Mutates the store's index and returns the new entry, None when the
    page still cannot be attributed. Never turns unknown into empty."""
    index = read_archive_index(store)
    if not index:
        return None
    clips_by_page = index.setdefault("sourceDnaClips", {})
    records = [*archived_jobs, *store.get("jobs", {}).values()]
    entry = derive_source_dna_clips(index, records, [page_id])[page_id]
    if entry is not None:
        clips_by_page[page_id] = entry
        (index.get("sourceDnaClipsTried") or {}).pop(page_id, None)
    else:
        clips_by_page.setdefault(page_id, None)
    return entry


def truck_recovery_reserved_masters(job: dict[str, Any]) -> list[str]:
    """Keep every master whose recovery is active or may have exposed clips."""
    if job.get("sourceKind") != "truck_master_recovery":
        return []
    clips = job.get("clips")
    if job.get("status") not in SOURCE_DNA_UNAVAILABLE_STATUSES and not clips:
        return []
    masters = job.get("recoveryMasters")
    if not isinstance(masters, list) or not masters:
        if clips:
            raise ValueError("truck_partial_master_invalid")
        return []
    digests = []
    for master in masters:
        digest = master.get("sha256") if isinstance(master, dict) else None
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            if clips:
                raise ValueError("truck_partial_master_invalid")
            continue
        digests.append(digest)
    if clips:
        if not isinstance(clips, list):
            raise ValueError("truck_partial_clip_invalid")
        for clip in clips:
            digest = clip.get("sha256") if isinstance(clip, dict) else None
            if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
                raise ValueError("truck_partial_clip_invalid")
    return digests


def slideshow_reserved_plans(job: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep active plans and plans whose clips may already have been served."""
    if job.get("sourceKind") != "syzygy_slideshow":
        return []
    plans = job.get("slideshowPlan")
    clips = job.get("clips")
    if not clips:
        return plans if job.get("status") in SOURCE_DNA_UNAVAILABLE_STATUSES and isinstance(plans, list) else []
    if not isinstance(clips, list) or not isinstance(plans, list) or not plans:
        raise ValueError("slideshow_partial_reservation_invalid")
    valid = {p.get("signature"): p for p in plans if isinstance(p, dict)
             and isinstance(p.get("signature"), str) and _SHA256_RE.fullmatch(p["signature"])}
    if len(valid) != len(plans):
        raise ValueError("slideshow_partial_reservation_invalid")
    signatures = []
    ambiguous = False
    for clip in clips:
        source = clip.get("source") if isinstance(clip, dict) else None
        sig = source.get("planSignature") if isinstance(source, dict) else None
        digest = clip.get("sha256") if isinstance(clip, dict) else None
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise ValueError("slideshow_partial_digest_invalid")
        if not isinstance(sig, str) or sig not in valid:
            ambiguous = True
        else:
            signatures.append(sig)
    if ambiguous or job.get("status") in SOURCE_DNA_UNAVAILABLE_STATUSES:
        # Unknown legacy evidence cannot prove any plan safe to release.
        return list(valid.values())
    return [valid[sig] for sig in dict.fromkeys(signatures)]


def extract_index_entries(job: dict[str, Any]) -> dict[str, Any]:
    """The compact permanent facts one archived job contributes to the index."""
    entries: dict[str, Any] = {
        "sourceIdentities": [],       # (pageId, identity)
        "sourceDnaCuts": [],
        "slideshow": [],
        "truckRecoveryMasters": [],
        "truckCandidateJobs": [],
        "usedClipSha256": [],         # (pageId, sha256)
        "sourceDnaClips": [],         # (pageId, {sha256, jobId, masterSha256, cutRows, keys})
        "providerAttempts": [],       # (key_id, engine, row)
        "latestSourceCut": [],        # (pageId, newest-cut entry)
        "clipFingerprints": [],       # (pageId, {clipId, completedAt, fingerprint})
    }
    page_id = job.get("pageId")
    kind = job.get("sourceKind")

    if kind == "page_source_import" and job.get("status") == "completed":
        identity = _canonical_identity(job.get("sourceUrl"))
        if identity is not None and isinstance(page_id, str):
            entries["sourceIdentities"].append((page_id, identity))

    if kind == "dossier_source_dna" and job.get("status") == "completed":
        # usedAt/cutIndex let the cut planner vary re-cuts against the most
        # recent ones and prefer the least recently cut footage. Entries
        # archived before they existed simply count as the oldest.
        used_at = job.get("completedAt") or job.get("createdAt")
        source_cuts = job.get("sourceCuts", [])
        if not isinstance(source_cuts, list):
            raise ValueError("completed_source_cuts_not_a_list")
        for cut_index, cut in enumerate(source_cuts):
            if not isinstance(cut, dict):
                continue
            entries["sourceDnaCuts"].append({
                "pageId": page_id,
                "jobId": job.get("jobId"),
                "sourceLibraryId": job.get("sourceLibraryId"),
                "sourceLibraryHash": job.get("sourceLibraryHash"),
                "recipeVersion": job.get("recipeVersion"),
                "slotId": cut.get("slotId"),
                "masterSha256": cut.get("masterSha256"),
                "startMs": cut.get("startMs"),
                "durationMs": cut.get("durationMs"),
                "usedAt": used_at if isinstance(used_at, str) else None,
                "cutIndex": cut_index,
            })

    if kind == "syzygy_slideshow" and (job.get("status") == "completed" or job.get("clips")):
        for plan in slideshow_reserved_plans(job):
            signature = plan.get("signature") if isinstance(plan, dict) else None
            if isinstance(signature, str) and _SHA256_RE.fullmatch(signature):
                entries["slideshow"].append({
                    "pageId": page_id,
                    "sourceLibraryId": job.get("sourceLibraryId"),
                    "signature": signature,
                    "templateSlug": plan.get("templateSlug"),
                    "mediaKeys": plan.get("mediaKeys"),
                })

    if kind == "truck_master_recovery" and (job.get("status") == "completed" or job.get("clips")):
        entries["truckRecoveryMasters"].extend(truck_recovery_reserved_masters(job))

    # Preserve completed bytes and slideshow or truck-recovery bytes already
    # exposed by the artifact endpoint, even when the runner later fails.
    if (job.get("status") in SOURCE_DNA_UNAVAILABLE_STATUSES
            or (kind in {"syzygy_slideshow", "truck_master_recovery"} and job.get("clips"))):
        if kind == "syzygy_slideshow" and job.get("clips"):
            slideshow_reserved_plans(job)  # refuse opaque malformed plans before archiving
        if kind == "truck_master_recovery" and job.get("clips"):
            truck_recovery_reserved_masters(job)
        digests = _clip_sha256s(job)
        for digest in digests:
            entries["usedClipSha256"].append((page_id, digest))
        if kind == "dossier_source_dna":
            # Each source clip remembers how many cut rows ITS job carried for
            # ITS master, so a page's library pass can tell a clip whose spans
            # are lost from one whose rows were archived, clip by clip (never
            # by totals, never by another master's rows, and never counting
            # clips of other job kinds). A clip that cannot name its master
            # has no rows. The master's identities ride along so the footage
            # the clip came from stays named once this job is archived.
            for digest, master_sha, cut_rows, keys in _source_clip_rows(job):
                entries["sourceDnaClips"].append((page_id, {
                    "sha256": digest, "jobId": job.get("jobId"),
                    "masterSha256": master_sha, "cutRows": cut_rows, "keys": keys,
                }))

    # The "never the same look twice" seed (services/control_plane_job_media.py
    # reads the page's most recent delivered source cut): the newest archived
    # completed source cut keeps the exact fields its readers use, so the seed
    # survives the job leaving the live store.
    if kind == "dossier_source_dna" and job.get("status") == "completed" and job.get("clips"):
        last_clip = job["clips"][-1]
        if not job.get("completedAt"):
            # The seed is ranked by completedAt; a completed cut without one
            # cannot be placed, so the record is unreadable, never dropped.
            raise ValueError("completed source cut has no completedAt")
        # The live reader takes the newest job's last clip whatever it is, and a
        # last clip that is not a dict gives "no look". The archived entry keeps
        # that: same rank, look fields None, so archiving never brings back an
        # older cut's look in its place.
        last_look = last_clip if isinstance(last_clip, dict) else {}
        entries["latestSourceCut"].append((page_id, {
            "jobId": job.get("jobId"),
            # Ranked by cut_is_newer like the live scan: completedAt, then
            # first-inserted (createdAt) on a tie.
            "completedAt": job["completedAt"],
            "insertSeq": job.get(INSERT_SEQ_KEY),
            "clipSpeed": last_look.get("clipSpeed"),
            "clipCrop": last_look.get("clipCrop"),
            "clipTransforms": last_look.get("clipTransforms"),
        }))

    # TRIAL similarity fingerprints (services/clip_similarity.py): every
    # completed clip that carries one keeps it with its completedAt, so the
    # reader's 30-day window spans the archive boundary unchanged. The reader
    # applies the same window to these entries as it does to live jobs.
    if job.get("status") == "completed" and isinstance(page_id, str) and isinstance(job.get("clips"), list):
        for clip_index, clip in enumerate(job["clips"]):
            value = (clip.get("similarity") or {}).get("fingerprint") if isinstance(clip, dict) else None
            if isinstance(value, list) and value:
                if not job.get("completedAt"):
                    # The similarity window is read from completedAt; without
                    # it the fingerprint cannot be placed: unreadable record.
                    raise ValueError("completed clip fingerprint has no completedAt")
                entries["clipFingerprints"].append((page_id, {
                    "clipId": f"{job.get('jobId')}/{clip_index}",
                    "completedAt": job.get("completedAt") or "",
                    "fingerprint": value,
                }))

    # Completed generated truck renders remain live re-crop candidates; keep the
    # full clip manifest the reader needs. Non-truck renders keep only dedupe.
    if (
        kind == "generated"
        and job.get("status") == "completed"
        and job.get("recipeId") == TRUCK_RECIPE_ID
        and isinstance(job.get("artifactRoot"), str)
    ):
        clips = []
        for clip in job.get("clips", []):
            if not isinstance(clip, dict) or isinstance(clip.get("delivery"), dict):
                continue
            clips.append({
                "path": clip.get("path"),
                "sha256": clip.get("sha256"),
                "bytes": clip.get("bytes"),
                "source": clip.get("source"),
                "sourceTreatment": clip.get("sourceTreatment"),
            })
        if clips:
            entries["truckCandidateJobs"].append({
                "jobId": job.get("jobId"),
                "pageId": page_id,
                "sourceKind": "generated",
                "status": "completed",
                "engine": job.get("engine"),
                "recipeId": job.get("recipeId"),
                "engineRegistryHash": job.get("engineRegistryHash"),
                "engineProfileHash": job.get("engineProfileHash"),
                "formatContractVersion": job.get("formatContractVersion"),
                "executorVersion": job.get("executorVersion"),
                "promptCatalogHash": job.get("promptCatalogHash"),
                "family": job.get("family"),
                "providerModel": job.get("providerModel"),
                "materialSource": job.get("materialSource"),
                "assetType": job.get("assetType"),
                "artifactRoot": job.get("artifactRoot"),
                "createdAt": job.get("createdAt"),
                "recipeSpecHash": job.get("recipeSpecHash"),
                "clips": clips,
            })

    # Provider self-report attempt rows (first attempts + E005 retries + 402s).
    attempts = job.get("generationAttempts")
    if isinstance(attempts, dict):
        key_id = _key_id_for_engine(job.get("engine"))
        engine = job.get("engine")
        for call_key, rows in attempts.items():
            if not isinstance(rows, list):
                continue
            for row in rows:
                if isinstance(row, dict):
                    entries["providerAttempts"].append((key_id, engine, call_key, row))

    return entries


def _key_id_for_engine(engine: Any) -> str | None:
    if not isinstance(engine, str):
        return None
    try:
        from providers import PROVIDERS
    except Exception:
        return None
    return PROVIDERS.get(engine, {}).get("key_id")


def cut_is_newer(candidate: tuple[Any, Any, Any], current: tuple[Any, Any, Any]) -> bool:
    """ONE order for "the page's most recent delivered source cut", shared by
    the live scan (services/control_plane_job_media.py), the archived entry
    and the folder. Each side is (completedAt, insertSeq, jobId).

    The later completedAt wins. On an exact completedAt tie the cut that was
    INSERTED FIRST wins, which is the answer the store has always given (its
    scan kept the first job in dict order on a tie). ``insertSeq`` is allocated
    under the jobs lock and survives archiving. A final tie breaks by jobId."""
    c_done, c_seq, c_id = candidate
    k_done, k_seq, k_id = current
    if c_done != k_done:
        return str(c_done or "") > str(k_done or "")
    if not isinstance(c_seq, int) or not isinstance(k_seq, int):
        raise ArchiveIndexUnreadable("latest_source_cut_missing_insertSeq")
    if c_seq != k_seq:
        return c_seq < k_seq
    return str(c_id or "") < str(k_id or "")


def _cut_rank(entry: dict[str, Any]) -> tuple[Any, Any, Any]:
    return (entry.get("completedAt"), entry.get(INSERT_SEQ_KEY), entry.get("jobId"))


def _fold_latest_source_cuts(index: dict[str, Any], records: list[tuple[str, dict[str, Any]]]) -> None:
    # A missing section is UNKNOWN coverage (an index from before this record).
    # Folding one batch must not create it: that would make every older,
    # never-read archived job look like "known: nothing there". Only the
    # backfill, which read the whole archive, creates the section.
    cuts_by_page = index.get("latestSourceCut")
    if not isinstance(cuts_by_page, dict):
        return
    for (pid, entry) in records:
        if not isinstance(pid, str):
            continue
        current = cuts_by_page.get(pid)
        if isinstance(current, dict) and current.get("jobId") == entry.get("jobId"):
            continue  # idempotent retry of the same archive frame
        # The same order the reader applies (cut_is_newer), so folding order
        # cannot change the seed.
        if current is None or cut_is_newer(_cut_rank(entry), _cut_rank(current)):
            cuts_by_page[pid] = entry


def _fold_clip_fingerprints(index: dict[str, Any], records: list[tuple[str, dict[str, Any]]]) -> None:
    fingerprints_by_page = index.get("clipFingerprints")
    if not isinstance(fingerprints_by_page, dict):
        return  # missing = unknown coverage; see _fold_latest_source_cuts
    for (pid, entry) in records:
        if not isinstance(pid, str):
            continue
        rows = fingerprints_by_page.setdefault(pid, [])
        # The same job archived twice (a crash between the archive append and
        # the store save) must not count its clips twice.
        if any(isinstance(row, dict) and row.get("clipId") == entry.get("clipId") for row in rows):
            continue
        rows.append(entry)


SEED_UNKNOWN_PAGES_KEY = "seedUnknownPages"
SEED_BACKFILL_TRIED_KEY = "seedBackfillTried"


def page_seed(index: dict[str, Any], key: str, page_id: Any) -> Any:
    """One page's archived seed from a section (latestSourceCut,
    clipFingerprints), or None when nothing of that page was archived. A page
    whose archived history could not be fully read during the backfill is
    UNKNOWN for both sections: ArchiveIndexUnreadable, so that page's jobs fail
    closed while every other page keeps working."""
    section = index_section(index, key)
    unknown = index.get(SEED_UNKNOWN_PAGES_KEY) or []
    if not isinstance(unknown, list):
        raise ArchiveIndexUnreadable(f"seed_unknown_pages_not_a_list type={type(unknown).__name__}")
    if page_id in unknown:
        raise ArchiveIndexUnreadable(f"page_seed_unknown key={key} page={page_id}")
    if not seed_coverage_current(index):
        # Written before the coverage stamp: possibly a partial batch.
        raise ArchiveIndexUnreadable(f"page_seed_coverage_stale key={key}")
    if page_id not in section:
        return None  # nothing of this page archived: known-empty
    value = section[page_id]
    want = dict if key == "latestSourceCut" else list
    if not isinstance(value, want):
        # An explicit None (or any other shape) is corruption, never "no seed".
        raise ArchiveIndexUnreadable(
            f"page_seed_bad_shape key={key} page={page_id} type={type(value).__name__}")
    return value


def index_section(index: dict[str, Any], key: str) -> dict[str, Any]:
    """A per-page section of the archive index a reader needs (latestSourceCut,
    clipFingerprints). An index without the key was written before that
    coverage existed: UNKNOWN archive history, never "nothing archived" —
    ArchiveIndexUnreadable, so callers fail closed. An absent archiveIndex at
    all (read_archive_index -> {}) is genuinely nothing-archived and never
    reaches this helper."""
    section = index.get(key)
    if section is None:
        raise ArchiveIndexUnreadable(f"index_section_missing key={key}")
    if not isinstance(section, dict):
        raise ArchiveIndexUnreadable(
            f"index_section_not_a_dict key={key} type={type(section).__name__}")
    return section


def fold_into_index(index: dict[str, Any], job: dict[str, Any], *, entries: dict[str, Any] | None = None) -> None:
    """Fold one archived job's compact facts into ``index`` (mutates it)."""
    e = entries if entries is not None else extract_index_entries(job)
    page_id = job.get("pageId")

    for (pid, identity) in e["sourceIdentities"]:
        index["sourceIdentities"].setdefault(pid, [])
        if identity not in index["sourceIdentities"][pid]:
            index["sourceIdentities"][pid].append(identity)

    index["sourceDnaCuts"].extend(e["sourceDnaCuts"])
    index["slideshow"].extend(e["slideshow"])
    index["truckRecoveryMasters"].extend(e["truckRecoveryMasters"])
    index["truckCandidateJobs"].extend(e["truckCandidateJobs"])

    for (pid, digest) in e["usedClipSha256"]:
        if not isinstance(pid, str):
            continue
        index["usedClipSha256"].setdefault(pid, [])
        if digest not in index["usedClipSha256"][pid]:
            index["usedClipSha256"][pid].append(digest)

    clips_by_page = index.setdefault("sourceDnaClips", {})
    for (pid, row) in e["sourceDnaClips"]:
        if not isinstance(pid, str):
            continue
        if pid in clips_by_page and clips_by_page[pid] is None:
            continue  # history archived before this record stays unknown
        clips_by_page.setdefault(pid, []).append(row)

    for (key_id, engine, call_key, row) in e["providerAttempts"]:
        if key_id is None:
            continue
        fold_provider_attempt(index, key_id, engine, call_key, row)

    _fold_latest_source_cuts(index, e["latestSourceCut"])
    _fold_clip_fingerprints(index, e["clipFingerprints"])


# ── provider self-report carry-forward (per §42 + its Tides rulings) ─────
# The unit is a prediction-CREATE attempt, ordered by its recorded timestamp
# (ties: a stable (call_key, row index) id). Success = a prediction was
# created (outcome "succeeded"). A credit failure = class "insufficient_credit"
# (a 402). Non-credit failures neither increment nor reset the streak. Every
# E005 retry is its own attempt. Pending rows never reached the provider.
# The time-dependent fields (paid_calls_today / paid_calls_7d_by_engine) are
# always derived from the live retained attempts (>=30d >> the 7d window) and
# are NOT carried here; only the streak/last-* state that can span the archive
# boundary is carried forward.

_EXECUTED_OUTCOMES = frozenset({"succeeded", "refused", "failed"})


def _provider_state() -> dict[str, Any]:
    return {
        "last_success_at": None,
        "last_failure_class": None,
        "last_failure_at": None,
        "consecutive_credit_failures": 0,
        "credit_streak_started_at": None,
        "last_attempt_at": None,
    }


def _attempt_rows_sorted(records: Iterable[tuple]) -> list[tuple]:
    """Sort (key_id, engine, call_key, row) records into stable time order."""
    rows = []
    for (key_id, engine, call_key, row) in records:
        at = row.get("at")
        if not isinstance(at, str):
            continue
        if row.get("outcome") not in _EXECUTED_OUTCOMES:
            continue
        rows.append((at, call_key, key_id, engine, row))
    rows.sort(key=lambda item: (item[0], str(item[1])))
    return rows


def fold_provider_attempt(
    index: dict[str, Any],
    key_id: str,
    engine: Any,
    call_key: Any,
    row: dict[str, Any],
) -> None:
    state = index["providerHealth"].setdefault(key_id, _provider_state())
    _apply_attempt(state, row)


def _apply_attempt(state: dict[str, Any], row: dict[str, Any]) -> None:
    outcome = row.get("outcome")
    at = row.get("at")
    if outcome not in _EXECUTED_OUTCOMES or not isinstance(at, str):
        return
    state["last_attempt_at"] = _max_iso(state["last_attempt_at"], at)
    if outcome == "succeeded":
        state["last_success_at"] = _max_iso(state["last_success_at"], at)
        state["consecutive_credit_failures"] = 0
        state["credit_streak_started_at"] = None
        return
    klass = row.get("class")
    if klass == "insufficient_credit":
        state["last_failure_class"] = "insufficient_credit"
        state["last_failure_at"] = _max_iso(state["last_failure_at"], at)
        if state["consecutive_credit_failures"] == 0:
            state["credit_streak_started_at"] = at
        state["consecutive_credit_failures"] += 1
    elif isinstance(klass, str) and klass:
        # Non-credit failure: record last failure, leave the streak alone.
        state["last_failure_class"] = klass
        state["last_failure_at"] = _max_iso(state["last_failure_at"], at)


def _max_iso(a: Any, b: str) -> str:
    if a is None:
        return b
    return b if b > a else a


def provider_health_from_records(
    records: Iterable[tuple],
) -> dict[str, dict[str, Any]]:
    """Derive per-key_id provider-health state from scratch (pure)."""
    index = {"providerHealth": {}}
    for (_at, _call_key, key_id, engine, row) in _attempt_rows_sorted(records):
        fold_provider_attempt(index, key_id, engine, _call_key, row)
    return index["providerHealth"]


def provider_health_merge(
    carried: dict[str, dict[str, Any]],
    records: Iterable[tuple],
) -> dict[str, dict[str, Any]]:
    """Continue a carried-forward aggregate over fresh (live) attempt rows."""
    merged = {key: dict(state) for key, state in carried.items()}
    index = {"providerHealth": merged}
    for (_at, _call_key, key_id, engine, row) in _attempt_rows_sorted(records):
        if key_id is None:
            continue
        fold_provider_attempt(index, key_id, engine, _call_key, row)
    return merged


def provider_records_from_jobs(jobs: Iterable[dict[str, Any]]) -> list[tuple]:
    records: list[tuple] = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        attempts = job.get("generationAttempts")
        if not isinstance(attempts, dict):
            continue
        key_id = _key_id_for_engine(job.get("engine"))
        for call_key, rows in attempts.items():
            if not isinstance(rows, list):
                continue
            for row in rows:
                if isinstance(row, dict):
                    records.append((key_id, job.get("engine"), call_key, row))
    return records


# ── the compaction transform (pure; no IO) ───────────────────────────────

def compact_job_store(
    store: dict[str, Any],
    now: datetime,
    *,
    retention_days: int = DEFAULT_RETENTION_DAYS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    archive_scan: ArchiveScan | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return (new_store, archived_jobs). Pure; the caller persists both.

    ``archive_scan`` (whole records from the month archives, see
    read_archived_jobs) lets this pass rebuild the per-clip source record of
    pages whose entry is unknown (None): an index written before that record
    existed, or a page an earlier pass could not attribute. A page still
    unknown after the attempt remembers the scan's file fingerprint and is
    tried again only against changed or new archive files.

    ``new_store`` shares no mutable containers with ``store``: it is a shallow
    copy with fresh ``jobs`` / ``byIdempotency`` / ``archiveIndex``. Archived
    jobs are the original dicts moved out of ``jobs``.
    """
    cutoff = now - timedelta(days=retention_days)
    candidates = archivable_job_ids(store, cutoff)
    cursor = store.get(COMPACTION_SCAN_NEXT_KEY)
    start = candidates.index(cursor) if isinstance(cursor, str) and cursor in candidates else 0
    # Preserve the first pass's insertion order. Each pass examines at most one
    # batch, then starts at its next untouched eligible row on the next pass.
    archived_ids = candidates[start:start + batch_size] if batch_size > 0 else []

    jobs = {job_id: (dict(job) if isinstance(job, dict) else job)
            for job_id, job in store.get("jobs", {}).items()}
    by_idem = dict(store.get("byIdempotency", {}))
    # One-time legacy migration uses durable order only: archive line order,
    # then persisted live mapping order. It never guesses from a wall clock.
    next_seq = store.get(NEXT_INSERT_SEQ_KEY, 1)
    if not isinstance(next_seq, int) or isinstance(next_seq, bool) or next_seq < 1:
        raise ArchiveIndexUnreadable(f"bad_next_insert_seq value={next_seq!r}")
    if archive_scan is not None:
        for ordinal, record in enumerate(archive_scan.records, 1):
            if not isinstance(record, dict):
                continue
            # Old append-only frames cannot be rewritten. Their stable line
            # order is their migration sequence on every full archive scan.
            if not isinstance(record.get(INSERT_SEQ_KEY), int):
                record[INSERT_SEQ_KEY] = ordinal
            next_seq = max(next_seq, record[INSERT_SEQ_KEY] + 1)
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        if not isinstance(job.get(INSERT_SEQ_KEY), int):
            job[INSERT_SEQ_KEY] = next_seq
            next_seq += 1
        else:
            next_seq = max(next_seq, job[INSERT_SEQ_KEY] + 1)
    current_index = read_archive_index(store)
    if ARCHIVE_INDEX_KEY not in store:
        index = empty_index()
    else:
        if current_index.get("version") != ARCHIVE_INDEX_VERSION:
            # A future version is a migration, never an empty-index reset.
            raise ArchiveIndexUnreadable(
                f"version={current_index.get('version')!r}",
            )
        index = json.loads(json.dumps(current_index))
        if "sourceDnaClips" not in index:
            # Pages with clips archived before the per-clip source record
            # existed start as unknown history (None), never an empty list.
            index["sourceDnaClips"] = {
                pid: None for pid in (index.get("usedClipSha256") or {})
            }
        for pid, entry in index["sourceDnaClips"].items():
            # A row written before the master's keys were kept names no
            # footage: the page goes back to unknown and is rebuilt from the
            # whole archived records, like the record itself was.
            if isinstance(entry, list) and any(
                not isinstance(row, dict) or "keys" not in row for row in entry
            ):
                index["sourceDnaClips"][pid] = None
        # An index written before latestSourceCut / clipFingerprints existed is
        # UNKNOWN coverage for those seeds, never empty (readers refuse a
        # missing section). Backfill both from the whole archived records —
        # same extract/fold functions, same (completedAt, jobId) order, and
        # the shared 30-day prune below bounds clipFingerprints — then save
        # (the pass's index-changed check publishes it). Without the scan in
        # hand the sections stay missing, so the refusal keeps protecting the
        # seeds until a pass that actually read the archives fills them. An
        # empty scan (no archive files) leaves both keys present and empty:
        # known-empty, not unknown.
        #
        # A record that cannot be read makes ITS page unknown for both seeds
        # (seedUnknownPages; page_seed refuses that page), never a silent gap:
        # it may have held the page's newest cut or fingerprints. A record
        # without a string pageId contributes to no page's seed, so it changes
        # nothing. Unknown pages are retried when the archive files change.
        missing_sections = [
            key for key in ("latestSourceCut", "clipFingerprints") if key not in index
        ]
        retry_unknown = bool(index.get(SEED_UNKNOWN_PAGES_KEY)) and (
            archive_scan is not None and index.get(SEED_BACKFILL_TRIED_KEY) != archive_scan.files)
        stale_coverage = not seed_coverage_current(index)
        if (missing_sections or stale_coverage or retry_unknown) and archive_scan is not None:
            rebuilt: dict[str, Any] = {"latestSourceCut": {}, "clipFingerprints": {}}
            unknown_pages: set[str] = set()
            for record in archive_scan.records:
                try:
                    entries = extract_index_entries(record)
                except ValueError as error:
                    page = record.get("pageId") if isinstance(record, dict) else None
                    if isinstance(page, str):
                        unknown_pages.add(page)
                    log.warning(
                        "ALERT-LABJOBSTORE compaction backfill could not read archived job %s (page %s now "
                        "UNKNOWN for look and similarity seeds; its dossier jobs fail until repaired): %s",
                        record.get("jobId") if isinstance(record, dict) else None, page, error)
                    continue
                _fold_latest_source_cuts(rebuilt, entries["latestSourceCut"])
                _fold_clip_fingerprints(rebuilt, entries["clipFingerprints"])
            # The archive files hold every archived job, including any this
            # index folded since it was written, so the rebuild replaces both.
            index["latestSourceCut"] = rebuilt["latestSourceCut"]
            index["clipFingerprints"] = rebuilt["clipFingerprints"]
            index[SEED_COVERAGE_KEY] = {"version": SEED_COVERAGE_VERSION}
            if unknown_pages:
                index[SEED_UNKNOWN_PAGES_KEY] = sorted(unknown_pages)
                index[SEED_BACKFILL_TRIED_KEY] = json.loads(json.dumps(archive_scan.files))
            else:
                index.pop(SEED_UNKNOWN_PAGES_KEY, None)
                index.pop(SEED_BACKFILL_TRIED_KEY, None)
        tried = index.setdefault("sourceDnaClipsTried", {})
        if archive_scan is not None:
            retry = [
                pid for pid, entry in index["sourceDnaClips"].items()
                if entry is None and tried.get(pid) != archive_scan.files
            ]
            # Rebuild from the whole archived records; a page stays None when
            # any of its archived clips has no readable record, and remembers
            # which archive files it was tried against.
            for pid, entry in derive_source_dna_clips(index, archive_scan.records, retry).items():
                if entry is None:
                    tried[pid] = json.loads(json.dumps(archive_scan.files))
                else:
                    index["sourceDnaClips"][pid] = entry
                    tried.pop(pid, None)

    archived: list[dict[str, Any]] = []
    for job_id in archived_ids:
        job = jobs[job_id]
        try:
            entries = extract_index_entries(job)
        except ValueError as error:
            # Keep opaque records intact; they must not starve valid peers in
            # this bounded batch or publish partial reservation evidence.
            log.warning("ALERT-LABJOBSTORE compaction retained malformed job %s: %s", job_id, error)
            continue
        fold_into_index(index, job, entries=entries)
        archived.append(job)
        del jobs[job_id]

    # Fingerprints only matter inside the similarity reader's window: entries
    # older than it can never change that reader's answer again (its own
    # cutoff filters them out), so they are dropped here instead of growing
    # the index forever. Entries at or newer than the window stay, so a job
    # archived young keeps contributing until its window passes.
    prune_cutoff = (now - timedelta(days=SIMILARITY_WINDOW_DAYS)).isoformat()
    fingerprints_by_page = index.get("clipFingerprints")
    if isinstance(fingerprints_by_page, dict):
        for pid in list(fingerprints_by_page):
            rows = fingerprints_by_page[pid]
            bad = not isinstance(rows, list) or any(
                not isinstance(row, dict) or not isinstance(row.get("completedAt"), str)
                or not row.get("completedAt") for row in rows)
            if bad:
                # Corrupt rows are evidence, never silently pruned: the page
                # goes UNKNOWN (page_seed refuses it, its jobs fail closed) and
                # the next pass that reads the archives rebuilds it.
                unknown = index.get(SEED_UNKNOWN_PAGES_KEY)
                unknown = list(unknown) if isinstance(unknown, list) else []
                if pid not in unknown:
                    unknown.append(pid)
                    log.warning("ALERT-LABJOBSTORE archive index clipFingerprints for page %s is malformed; "
                                "page now UNKNOWN for look and similarity seeds until rebuilt", pid)
                index[SEED_UNKNOWN_PAGES_KEY] = sorted(unknown)
                index.pop(SEED_BACKFILL_TRIED_KEY, None)  # retry on the next pass that reads the archives
                continue
            kept = [row for row in rows if row["completedAt"] >= prune_cutoff]
            if kept:
                fingerprints_by_page[pid] = kept
            else:
                fingerprints_by_page.pop(pid)

    # Normalize lists for deterministic on-disk shape.
    for page in index["sourceIdentities"]:
        index["sourceIdentities"][page] = sorted(set(index["sourceIdentities"][page]))
    index["truckRecoveryMasters"] = sorted(set(index["truckRecoveryMasters"]))
    for page in index["usedClipSha256"]:
        index["usedClipSha256"][page] = sorted(set(index["usedClipSha256"][page]))

    new_store = {
        **{key: value for key, value in store.items() if key not in {"jobs", "byIdempotency", ARCHIVE_INDEX_KEY}},
        "jobs": jobs,
        "byIdempotency": by_idem,
        ARCHIVE_INDEX_KEY: index,
    }
    new_store[NEXT_INSERT_SEQ_KEY] = next_seq
    # The cursor never grants archive authority. Its target is an eligible row
    # not examined this pass; after the tail, wrap to the first retained row.
    if batch_size > 0:
        end = start + len(archived_ids)
        if end < len(candidates):
            new_store[COMPACTION_SCAN_NEXT_KEY] = candidates[end]
        else:
            retained = next((job_id for job_id in candidates if job_id in jobs), None)
            if retained is None:
                new_store.pop(COMPACTION_SCAN_NEXT_KEY, None)
            else:
                new_store[COMPACTION_SCAN_NEXT_KEY] = retained
    return new_store, archived


def archive_lines_for(records: list[dict[str, Any]]) -> str:
    return "".join(
        json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
        for record in records
    )


def existing_archive_job_ids(path: Path) -> set[str]:
    """Job ids in the complete-line archive view prepared by the appender."""
    if not path.exists():
        return set()
    ids: set[str] = set()
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict) and isinstance(record.get("jobId"), str):
                    ids.add(record["jobId"])
    except OSError:
        return set()
    return ids


def _repair_partial_archive_tail(path: Path) -> int:
    """Truncate an incomplete final JSONL frame and return removed bytes."""
    if not path.exists():
        return 0
    with open(path, "r+b") as handle:
        handle.seek(0, os.SEEK_END)
        end = handle.tell()
        if end == 0:
            return 0
        handle.seek(end - 1)
        if handle.read(1) == b"\n":
            return 0

        cursor = end
        last_newline = -1
        while cursor:
            block_size = min(64 * 1024, cursor)
            cursor -= block_size
            handle.seek(cursor)
            block = handle.read(block_size)
            offset = block.rfind(b"\n")
            if offset >= 0:
                last_newline = cursor + offset
                break
        repaired_size = last_newline + 1
        removed = end - repaired_size
        handle.truncate(repaired_size)
        handle.flush()
        os.fsync(handle.fileno())
    log.warning("repaired partial archive tail bytes=%d path=%s", removed, path)
    return removed


def _fsync_directory(path: Path) -> None:
    directory_fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def append_archive_records(
    store_path: Path,
    records: list[dict[str, Any]],
    when: datetime,
) -> int:
    """Idempotently append archived jobs to the month archive. Returns count.

    Idempotent: records whose ``jobId`` is already in the archive are skipped.
    The append is fsynced so a crash cannot leave the records half-durable.
    """
    if not records:
        return 0
    archive = archive_path_for(store_path, when)
    archive.parent.mkdir(parents=True, exist_ok=True)
    created = not archive.exists()
    _repair_partial_archive_tail(archive)
    known = existing_archive_job_ids(archive)
    to_write = [record for record in records if record.get("jobId") not in known]
    if not to_write:
        return 0
    payload = archive_lines_for(to_write)
    with open(archive, "a", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    if created:
        _fsync_directory(archive.parent)
    return len(to_write)
