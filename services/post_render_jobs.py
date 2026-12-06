"""Durable pre-lease render jobs. No phone, schedule mutation, or caller-selected URL."""
from __future__ import annotations

import base64
import binascii
import contextlib
import fcntl
import hashlib
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Callable, Literal
from urllib.parse import quote, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from services.post_render import (
    PageCrop, EDITABLE_CROP_PAGES, GOOD_BOY_CLIENT_ID, good_boy_crop_enabled, RenderTools, _run, _file_hash,
    Hash, Identity, MAX_SOURCE_BYTES, MAX_FINAL_BYTES, MAX_OVERLAY_BYTES, MAX_QA_BYTES,
    PostRenderError, PostRenderRequest, RenderedPost, VaultPoolOrigin, render_post, sha256, source_visual_matches, _caption_delivery,
    BURNED_REFUSED_MARKER, BURNED_REFUSED_SCHEMA, IN_APP_FALLBACK_CLEAN_ONLY_CODES,
    _unique_object, _reject_nonfinite, source_duration_repair_enabled,
)

from services.post_render_timed import (
    DURATION_TOLERANCE_MS, TimedPostRenderRequest, render_timed_post, _resolve_timing,
)

from services import slot_source_regeneration as slot_source
from services.pool_supplied_pages import is_pool_supplied


def render_prepared_post(source, output, request, **kwargs):
    if isinstance(request, TimedPostRenderRequest):
        return render_timed_post(source, output, request, **kwargs)
    return render_post(source, output, request, **kwargs)


def _no_duplicate_keys(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key")
    return dict(pairs)


def _burned_refused_code(output: Path) -> str | None:
    """The caption-content refusal render_post recorded for an in-app clean-only output, or None
    when no marker exists. A marker beside a burned attempt, malformed (including duplicate keys),
    1 KiB or larger, or naming any other code is refused (burned_fallback_invalid): only the exact
    clean-only shape is accepted."""
    marker = output / BURNED_REFUSED_MARKER
    if not marker.exists():
        return None
    try:
        raw = marker.read_bytes()
        if len(raw) >= 1024 or (output / "burned").exists():
            raise ValueError("marker beside a burned attempt or not under 1 KiB")
        doc = json.loads(raw, object_pairs_hook=_no_duplicate_keys)
        if (not isinstance(doc, dict) or set(doc) != {"schema", "code"} or doc["schema"] != BURNED_REFUSED_SCHEMA
                or doc["code"] not in IN_APP_FALLBACK_CLEAN_ONLY_CODES):
            raise ValueError("marker shape")
        return doc["code"]
    except (OSError, ValueError, TypeError, RecursionError) as error:
        raise RenderJobError("burned_fallback_invalid") from error

log = logging.getLogger("content_lab.post_render_jobs")

JOB_SCHEMA = "content-lab.post-render-job.v1"
OUTPUT_AUTHORITY_SCHEMA = "content-lab.post-render-output-authority.v1"
MAX_ATTEMPTS = 3
RETRY_CODES = {"source_unavailable", "source_timeout", "process_timeout", "process_unavailable",
               slot_source.RENDER_TIMEOUT_CODE}
DEFAULT_WORKER_COUNT = 2
MIN_WORKER_COUNT = 1
MAX_WORKER_COUNT = 4
# Retirement (lab #9): an acknowledged, succeeded render may have its media
# removed after this safety window; its jobs/idempotency rows stay as compact
# tombstones so hashes and idempotency remain authoritative. The free-space
# floor stops the worker from claiming new renders when the volume is tight.
DEFAULT_RETIRE_AFTER_MS = 24 * 60 * 60 * 1000
DEFAULT_MIN_FREE_BYTES = 1 * 1024 * 1024 * 1024
# One attempt holds the fetched source and render_post's verified copy at once.
# At peak it also holds the bounded overlay, a JSON copy with base64 expansion,
# two finals and two QA frames for in-app slots, and bounded metadata. Encoding
# retries unlink the first final before writing the second, so only one final is
# counted. This is a disk reservation, not an estimate of typical output size.
MAX_RENDER_METADATA_BYTES = 1 * 1024 * 1024
MAX_CAPTION_RENDER_JSON_BYTES = 4 * ((MAX_OVERLAY_BYTES + 2) // 3) + MAX_RENDER_METADATA_BYTES
PEAK_RENDER_WORKSPACE_BYTES = (
    2 * MAX_SOURCE_BYTES
    + MAX_OVERLAY_BYTES
    + MAX_CAPTION_RENDER_JSON_BYTES
    + 2 * (MAX_FINAL_BYTES + 1)
    + 2 * (MAX_QA_BYTES + 1)
    + MAX_RENDER_METADATA_BYTES
)
# Failed/interrupted attempt bytes are diagnostic only; bound them separately
# from the permanent request/output authority in jobs and idempotency.
FAILED_MEDIA_RETENTION_MS = 24 * 60 * 60 * 1000
# attempts and provenance_updates are auxiliary audit history. The jobs row
# (including request, receipt/final/QA hashes and counters) and every
# idempotency row are no-repeat authority and are never deleted by this GC.
AUXILIARY_HISTORY_RETENTION_MS = 30 * 24 * 60 * 60 * 1000
# Delivered-media age-out. Ordinary renders can retire when their window has
# passed and Control Plane confirms their exact primary final is admitted.
# Dual jobs require their own acknowledgement: another caption may share the
# same clean bytes, so primary presence cannot prove this pair was admitted.
# Unacknowledged pairs retain both variants and are rechecked later.
#
# The sweep acts on volume pressure by itself instead of waiting for a person:
#   normal  free >= 25% of the volume        delivered window 72 h, every 5 min
#   tight   free <  25% of the volume        delivered window 24 h, every minute
#   floor   free below the render claim floor: emergency pass, safest first --
#           failed/interrupted attempt media of any age, then confirmed
#           delivered media whose slot is 2 h past -- before a claim is refused.
TIGHT_FREE_FRACTION = 0.25
DELIVERED_RETIRE_AFTER_MS = {"normal": 72 * 60 * 60 * 1000, "tight": 24 * 60 * 60 * 1000,
                             "floor": 2 * 60 * 60 * 1000}
AGE_OUT_INTERVAL_MS = {"normal": 5 * 60 * 1000, "tight": 60 * 1000, "floor": 60 * 1000}
AGE_OUT_RECHECK_MS = {"normal": 6 * 60 * 60 * 1000, "tight": 60 * 60 * 1000, "floor": 15 * 60 * 1000}
AGE_OUT_BATCH = 120
AGE_OUT_TIME_BUDGET_MS = 60 * 1000


def _paired_duration_matches(clean_ms, burned_ms, clean_frames, burned_frames) -> bool:
    def positive_finite(value):
        return (type(value) in (int, float) and value > 0
                and (type(value) is int or math.isfinite(value)))

    if not positive_finite(clean_ms) or not positive_finite(burned_ms):
        return False
    if clean_ms == burned_ms:
        return True
    # Separate encodes of the same decoded frames can round their container
    # duration to adjacent milliseconds. This is not a general timing tolerance.
    return (abs(clean_ms - burned_ms) == 1
            and positive_finite(clean_frames) and positive_finite(burned_frames)
            and clean_frames == burned_frames)


def render_claim_floor_bytes(worker_count: int | None = None) -> int:
    """Free bytes below which no new render is claimed."""
    return _min_free_bytes() + PEAK_RENDER_WORKSPACE_BYTES * (worker_count or _worker_count())


def volume_pressure(free: int, total: int, floor: int) -> str:
    if free < floor:
        return "floor"
    if free < total * TIGHT_FREE_FRACTION:
        return "tight"
    return "normal"


def _retire_after_ms() -> int:
    raw = os.getenv("CONTENT_LAB_POST_RENDER_RETIRE_AFTER_MS", "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value > 0:
            return value
    return DEFAULT_RETIRE_AFTER_MS


def _min_free_bytes() -> int:
    raw = os.getenv("CONTENT_LAB_POST_RENDER_MIN_FREE_BYTES", "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value > 0:
            return value
    return DEFAULT_MIN_FREE_BYTES


def _worker_count() -> int:
    """Concurrent render workers. Default 2, clamped 1..4; invalid falls back to 2."""
    raw = os.getenv("CONTENT_LAB_POST_RENDER_WORKERS", "").strip()
    if not raw:
        return DEFAULT_WORKER_COUNT
    try:
        value = int(raw)
    except ValueError:
        log.warning("invalid CONTENT_LAB_POST_RENDER_WORKERS=%r, falling back to %d", raw, DEFAULT_WORKER_COUNT)
        return DEFAULT_WORKER_COUNT
    if not MIN_WORKER_COUNT <= value <= MAX_WORKER_COUNT:
        log.warning("CONTENT_LAB_POST_RENDER_WORKERS=%d out of range [%d,%d], falling back to %d",
                    value, MIN_WORKER_COUNT, MAX_WORKER_COUNT, DEFAULT_WORKER_COUNT)
        return DEFAULT_WORKER_COUNT
    return value


def _planned_at_ms(slot_payload_json: str) -> int | None:
    """Extract the slot's planned posting time (ms epoch) from the payload, if present.

    The slot payload is `cp_schedule_slots.payload_json` as the Worker sends it (see
    docs/post-render-setup.md). Its top-level `planned_at` is an ISO 8601 string with
    a trailing `Z`, e.g. "2026-09-25T18:20:00.000Z" — that is the real field and is
    parsed into epoch ms. `planned_at_ms` (a plain integer) is accepted as a fallback
    when `planned_at` is absent or unparseable. Anything malformed returns None, in
    which case claim order falls back to created_at_ms for that job.
    """
    try:
        slot = json.loads(slot_payload_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(slot, dict):
        return None
    planned_at = slot.get("planned_at")
    if isinstance(planned_at, str):
        try:
            parsed = datetime.fromisoformat(planned_at.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            try:
                value = round(parsed.timestamp() * 1000)
            except (OverflowError, OSError, ValueError):
                value = None
            if value is not None and value >= 0:
                return value
    value = slot.get("planned_at_ms")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _tree_bytes(path: Path) -> int:
    total = 0
    for directory, _subdirs, names in os.walk(path):
        for name in names:
            try:
                total += os.lstat(os.path.join(directory, name)).st_size
            except OSError:
                pass
    return total


class RenderJobError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class SourceProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_: Literal["posting-source-treatment/v1"] = Field(alias="schema")
    source_sha256: Hash
    source_visual_treatment_sha256: Hash
    provenance_id: Identity


class RenderJobSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_: Literal[JOB_SCHEMA] = Field(alias="schema")
    request: Annotated[PostRenderRequest | TimedPostRenderRequest, Field(discriminator="schema_")]
    slot_payload_json: str = Field(min_length=2, max_length=256 * 1024)
    source_provenance: SourceProvenance | None = None
    # Optional and absent for every submission that carries a receipt. Older
    # Workers never send it; the hand list below stays as the second path for
    # them. Serialized only when present (see submission_json) so the stored
    # request_hash of every pre-existing job is byte-identical.
    source_origin: VaultPoolOrigin | None = None

    @model_validator(mode="after")
    def bind_slot_and_provenance(self):
        request = self.request
        origin = self.source_origin
        if origin is not None:
            # A clip with a producer receipt is not a pool clip, and the
            # attestation is bound to the exact bytes the fetcher will hash:
            # the same content-addressed key the Worker's source door serves.
            if self.source_provenance is not None:
                raise ValueError("source_origin contradicts source_provenance")
            if origin.source_sha256 != request.source_sha256 or origin.r2_key != f"videos/{request.source_sha256}.mp4":
                raise ValueError("source_origin does not match the immutable render request")
        if sha256(self.slot_payload_json.encode()) != request.slot_payload_sha256:
            raise ValueError("exact slot payload hash mismatch")
        slot = json.loads(self.slot_payload_json)
        if not isinstance(slot, dict) or any(not isinstance(slot.get(field), dict) for field in ("device_hint", "asset", "caption")):
            raise ValueError("invalid immutable slot payload")
        required = (slot.get("slot_id") == request.slot_id and slot.get("page_id") == request.page_id
                    and slot.get("handle") == request.account
                    and slot.get("device_hint", {}).get("device_serial") == request.device_serial
                    and slot.get("asset", {}).get("sha256") == request.source_sha256
                    and slot.get("caption", {}).get("text") == request.caption)
        if not required:
            raise ValueError("render request does not match immutable slot")
        expected_crop = request.crop.model_dump() if request.crop is not None else None
        if slot.get("crop") != expected_crop:
            raise ValueError("crop does not match immutable slot")
        # The request marker alone is not authority to omit a caption. Bind it
        # to the exact hashed slot's lyric source and already-empty text.
        lyric_source = slot["caption"].get("source") == "lyric"
        if (request.source_text_mode == "lyric") != lyric_source:
            raise ValueError("lyric source marker does not match immutable slot")
        if lyric_source and slot["caption"].get("text") != "":
            raise ValueError("lyric source must not contain caption text")
        if "program_id" in slot and slot["program_id"] != request.program_id:
            raise ValueError("slot program mismatch")
        # Structural equality only. Cross-language treatment hashing uses original request bytes.
        supplied = json.loads(request.render_treatment_json)
        if json.dumps(slot.get("render_treatment"), sort_keys=True, allow_nan=False) != json.dumps(supplied, sort_keys=True, allow_nan=False):
            raise ValueError("slot treatment does not match render request")
        if isinstance(request, TimedPostRenderRequest):
            _resolve_timing(request)
            if not isinstance(slot.get("sound"), dict) or slot["sound"].get("music_id") != request.sound_id:
                raise ValueError("timed request does not match the immutable official slot sound")
        provenance = self.source_provenance
        if provenance is not None and (provenance.source_sha256 != request.source_sha256
                or provenance.source_visual_treatment_sha256 != request.source_visual_treatment_sha256):
            raise ValueError("regeneration_required: missing or different source treatment provenance")
        return self


def submission_json(submission: RenderJobSubmission) -> str:
    """The immutable, hashed submission bytes.

    ``source_origin`` is written only when present: a submission without it
    serializes exactly as it did before the field existed, so every stored
    request_hash still matches its replayed key instead of raising
    idempotency_conflict across the deploy that added the field.
    """
    exclude = {"source_origin"} if submission.source_origin is None else None
    return submission.model_dump_json(by_alias=True, exclude=exclude)


def pool_supplied_submission(submission: RenderJobSubmission) -> bool:
    """May this receipt-less source render as a finished vault-pool clip?

    Two authorities, either is enough: the Worker's per-asset attestation
    (``source_origin``, bound to the request's sha and content-addressed key),
    or the page being on the committed pool-supplied list (older Workers).
    A submission that carries a receipt is never a pool clip.
    """
    return submission.source_provenance is None and (
        submission.source_origin is not None or is_pool_supplied(submission.request.page_id))


@dataclass(frozen=True, repr=False)
class SourceSettings:
    origin: str
    client_id: str
    client_secret: str

    def __post_init__(self):
        url = urlsplit(self.origin)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.path not in {"", "/"} or url.query or url.fragment
                or not self.client_id or not self.client_secret):
            raise RenderJobError("source_service_not_configured")

    @classmethod
    def from_environment(cls):
        # Prepared source grants use the machine ingress. Page-vault reads keep
        # their separate CONTENT_LAB_CONTROL_PLANE_ORIGIN browser ingress.
        return cls(os.getenv("CONTENT_LAB_POST_RENDER_SOURCE_ORIGIN", "").rstrip("/"),
                   os.getenv("CONTROL_PLANE_SERVICE_ID", ""), os.getenv("CONTROL_PLANE_SERVICE_SECRET", ""))


def confirm_admitted_final(final_sha256: str, final_byte_length: int, *,
                           transport: httpx.BaseTransport | None = None) -> bool | None:
    """Ask the Control Plane whether this exact final is admitted to R2.

    True only for a 206 whose Content-Range total equals the final's length.
    False for a definite 404 (no ready post artifact holds this final).
    None when unconfigured or the answer is anything else, so callers keep media.
    """
    origin = os.getenv("CONTENT_LAB_CONTROL_PLANE_ORIGIN", "").strip().rstrip("/")
    client_id = os.getenv("CONTROL_PLANE_SERVICE_ID", "")
    client_secret = os.getenv("CONTROL_PLANE_SERVICE_SECRET", "")
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path not in {"", "/"} or url.query or url.fragment or not client_id or not client_secret):
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", final_sha256 or "") or not isinstance(final_byte_length, int):
        return None
    headers = {"CF-Access-Client-Id": client_id, "CF-Access-Client-Secret": client_secret,
               "Range": "bytes=0-0", "Accept-Encoding": "identity"}
    try:
        with httpx.Client(transport=transport, trust_env=False, follow_redirects=False,
                          timeout=httpx.Timeout(10, connect=5), headers=headers) as client:
            response = client.get(f"{origin}/prepared-video/{final_sha256}.mp4")
    except httpx.HTTPError:
        return None
    if response.status_code == 404:
        return False
    if response.status_code != 206:
        return None
    total = response.headers.get("content-range", "").rpartition("/")[2]
    return total.isdigit() and int(total) == final_byte_length


def fetch_source(request: PostRenderRequest, destination: Path, settings: SourceSettings,
                 *, transport: httpx.BaseTransport | None = None) -> None:
    """Fetch only the grant derived from slot identity at a configured service origin."""
    url = (settings.origin.rstrip("/") + "/api/control-plane/v1/service/posting/v1/artifacts/"
           + quote(request.slot_id, safe="") + "/source")
    headers = {"CF-Access-Client-Id": settings.client_id, "CF-Access-Client-Secret": settings.client_secret,
               "Accept": "video/mp4", "Accept-Encoding": "identity"}
    deadline = time.monotonic() + 120
    try:
        with httpx.Client(transport=transport, trust_env=False, follow_redirects=False,
                          timeout=httpx.Timeout(10, connect=5), headers=headers) as client:
            with client.stream("GET", url, params={"slot_payload_sha256": request.slot_payload_sha256}) as response:
                if response.status_code in {403, 404}:
                    raise RenderJobError("source_authorization_rejected")
                if response.status_code != 200:
                    raise RenderJobError("source_unavailable" if response.status_code >= 500 else "source_response_rejected")
                declared = response.headers.get("content-length", "")
                if (not declared.isdigit() or not 0 < int(declared) <= MAX_SOURCE_BYTES
                        or response.headers.get("x-source-sha256") != request.source_sha256
                        or response.headers.get("content-type", "").split(";", 1)[0] != "video/mp4"
                        or response.headers.get("content-encoding", "identity") != "identity"):
                    raise RenderJobError("source_response_binding_mismatch")
                digest, total = hashlib.sha256(), 0
                with destination.open("xb") as file:
                    for chunk in response.iter_raw(64 * 1024):
                        if time.monotonic() > deadline:
                            raise RenderJobError("source_timeout")
                        total += len(chunk)
                        if total > int(declared) or total > MAX_SOURCE_BYTES:
                            raise RenderJobError("source_size_mismatch")
                        digest.update(chunk)
                        file.write(chunk)
                    file.flush()
                    os.fsync(file.fileno())
                if total != int(declared) or digest.hexdigest() != request.source_sha256:
                    raise RenderJobError("source_sha256_mismatch")
    except httpx.TimeoutException as error:
        destination.unlink(missing_ok=True)
        raise RenderJobError("source_timeout") from error
    except httpx.HTTPError as error:
        destination.unlink(missing_ok=True)
        raise RenderJobError("source_unavailable") from error
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def _locked(path: Path):
    file = path.open("a+b")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return ProcessLock(file)
    except BlockingIOError:
        file.close()
        return None


class ProcessLock:
    def __init__(self, file):
        self.file = file

    def __enter__(self):
        return self

    def __exit__(self, *_error):
        try:
            # Explicit unlock releases ownership even if a fork inherited the open description.
            fcntl.flock(self.file, fcntl.LOCK_UN)
        finally:
            self.file.close()


class PostRenderJobs:
    """SQLite owns job truth; OS locks fence live writers and clear when a process dies."""
    def __init__(self, root: Path, *, fetcher: Callable | None = None, renderer: Callable = render_prepared_post,
                 clock_ms: Callable[[], int] = lambda: time.time_ns() // 1_000_000,
                 confirm_final: Callable[[str, int], bool | None] = confirm_admitted_final,
                 source_regenerator: Callable | None = None,
                 source_loop=None):
        if not root.is_absolute():
            raise RenderJobError("job_root_must_be_absolute")
        self.root, self.renderer, self.clock_ms = root, renderer, clock_ms
        self.confirm_final = confirm_final
        # The source-repair lane renders the original registered master, never
        # the already treated prepared source, so it is a separate renderer.
        self.source_regenerator = source_regenerator or slot_source.regenerate
        self.source_loop = source_loop
        self._age_out_lock = threading.Lock()
        self._next_age_out_ms = 0
        self._last_age_out_ms = -AGE_OUT_INTERVAL_MS["floor"]
        self._age_out_thread: threading.Thread | None = None
        self.worker_count = _worker_count()
        self.fetcher = fetcher or (lambda request, path: fetch_source(request, path, SourceSettings.from_environment()))
        for directory in (root, root / "locks", root / "attempts"):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._stop = threading.Event()
        self._threads = []
        with self._db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;
                CREATE TABLE IF NOT EXISTS crop_image_orders (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT UNIQUE NOT NULL);
                CREATE TABLE IF NOT EXISTS crop_targets (page_id TEXT PRIMARY KEY, crop_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, slot_id TEXT NOT NULL, slot_hash TEXT NOT NULL,
                    request_hash TEXT NOT NULL, submission_json TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('queued','running','succeeded','failed','regeneration_needed')),
                    attempt_id TEXT, attempts INTEGER NOT NULL DEFAULT 0,
                    available_at_ms INTEGER NOT NULL, created_at_ms INTEGER NOT NULL,
                    updated_at_ms INTEGER NOT NULL, error_code TEXT, receipt_sha256 TEXT,
                    planned_at_ms INTEGER,
                    acknowledged_at_ms INTEGER,
                    retired_at_ms INTEGER,
                    final_sha256 TEXT,
                    qa_frame_sha256 TEXT,
                    final_byte_length INTEGER,
                    output_authority_json TEXT,
                    age_out_checked_at_ms INTEGER,
                    UNIQUE(slot_id,slot_hash));
                CREATE TABLE IF NOT EXISTS crop_backfill_receipts (
                    job_id TEXT PRIMARY KEY NOT NULL REFERENCES jobs(id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS idempotency (
                    key TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id), request_hash TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS provenance_updates (
                    id INTEGER PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
                    old_submission_json TEXT NOT NULL, new_request_hash TEXT NOT NULL, updated_at_ms INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts (
                    id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
                    state TEXT NOT NULL, started_at_ms INTEGER NOT NULL, ended_at_ms INTEGER, error_code TEXT);
            """)
            # Idempotent migration for databases created before planned_at_ms
            # (or the retirement columns) existed.
            columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)").fetchall()}
            integer_columns = (
                "planned_at_ms", "acknowledged_at_ms", "retired_at_ms",
                "final_byte_length", "age_out_checked_at_ms",
            )
            text_columns = ("final_sha256", "qa_frame_sha256", "output_authority_json", "crop_json", "crop_page_id")
            for name in integer_columns:
                if name not in columns:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {name} INTEGER")
            for name in text_columns:
                if name not in columns:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {name} TEXT")
            if "crop_backfill_done" in columns:
                db.execute("""
                    INSERT OR IGNORE INTO crop_backfill_receipts (job_id)
                    SELECT id FROM jobs WHERE crop_backfill_done=1
                """)
            for row in db.execute("""
                SELECT j.id, j.submission_json FROM jobs AS j
                WHERE NOT EXISTS (SELECT 1 FROM crop_backfill_receipts AS r WHERE r.job_id=j.id)
            """):
                try:
                    saved = json.loads(row["submission_json"])["request"]
                    if not isinstance(saved, dict):
                        raise ValueError("request is not an object")
                    page_id = saved.get("page_id")
                    if not isinstance(page_id, str):
                        raise ValueError("page_id is not a string")
                    crop = saved.get("crop")
                    if crop is not None:
                        crop = PageCrop.model_validate(crop)
                        if page_id not in EDITABLE_CROP_PAGES:
                            raise ValueError("crop page is not editable")
                    if page_id in EDITABLE_CROP_PAGES:
                        db.execute("UPDATE jobs SET crop_page_id=? WHERE id=?", (page_id, row["id"]))
                    if crop is not None:
                        db.execute("UPDATE jobs SET crop_json=? WHERE id=?",
                                   (json.dumps(crop.model_dump(), sort_keys=True), row["id"]))
                except (ValueError, KeyError, TypeError, RecursionError):
                    log.warning("post render crop backfill skipped invalid row job=%s", row["id"])
                # Record the scan separately so unrelated job rows stay intact.
                # The receipt commits with any crop data written above.
                db.execute("INSERT INTO crop_backfill_receipts (job_id) VALUES (?)", (row["id"],))
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS jobs_final_sha256_authority "
                "ON jobs(final_sha256) WHERE final_sha256 IS NOT NULL"
            )
            # readmit_pool_jobs() runs on every run_one tick; parked rows come off
            # this index instead of a table scan.
            db.execute(
                "CREATE INDEX IF NOT EXISTS jobs_parked_provenance "
                "ON jobs(state, error_code, planned_at_ms) WHERE state='regeneration_needed'"
            )
            # One-time backfill, safe to run on every init: only NULL rows in states that
            # still matter for claim order are touched, so already-backfilled or terminal
            # rows are never revisited. Without this, jobs already queued/running at
            # deploy would sort after every newly enqueued job with a real planned_at.
            for row in db.execute("""
                SELECT id, submission_json FROM jobs
                WHERE planned_at_ms IS NULL AND state IN ('queued','running','failed','regeneration_needed')
            """).fetchall():
                try:
                    planned = _planned_at_ms(RenderJobSubmission.model_validate_json(row["submission_json"]).slot_payload_json)
                except Exception:
                    continue
                if planned is not None:
                    db.execute("UPDATE jobs SET planned_at_ms=? WHERE id=?", (planned, row["id"]))

        # Rebuild on every service start, including after a rollback to older code.
        # The old runtime must be stopped before starting this version on this DB.
        with self._db() as db:
            if self._needs_identity_backfill(db):
                db.execute("BEGIN IMMEDIATE")
                self._backfill_output_identities(db)

    @staticmethod
    def _identity_key(identity: str) -> str:
        # Slash is outside the public idempotency-key alphabet. These permanent
        # internal reservations cannot collide with a client's request key.
        return "/output-identity/v1/" + identity

    @staticmethod
    def _ordinary_history(submission_json: str) -> bool:
        """Recognize burned history without applying today's submission schema.

        Both saved treatment copies must agree on the treatment body, carry no
        in-app delivery opt-in in either copy, and the request copy must match
        its saved hash.
        Unreadable or conflicting history remains uncertain, never ordinary.
        This classification grants no artifact or request validity.
        """
        try:
            saved = json.loads(submission_json, object_pairs_hook=_unique_object, parse_constant=_reject_nonfinite)
            raw = saved["request"]["render_treatment_json"]
            treatment = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_nonfinite)
            slot = json.loads(saved["slot_payload_json"], object_pairs_hook=_unique_object, parse_constant=_reject_nonfinite)
            slot_treatment = slot["render_treatment"]
            if not (isinstance(treatment, dict) and isinstance(slot_treatment, dict)):
                return False
            if sha256(raw.encode()) != saved["request"]["treatment_sha256"]:
                return False
            # captionDelivery is a delivery hint, not part of the burned
            # treatment body. Compare the body and each copy's opt-in
            # separately so a conflicting copy fails closed through its own
            # guard instead of the shared hash/equality checks.
            core_equal = {k: v for k, v in treatment.items() if k != "captionDelivery"} == \
                         {k: v for k, v in slot_treatment.items() if k != "captionDelivery"}
            request_burned = "captionDelivery" not in treatment
            slot_burned = "captionDelivery" not in slot_treatment
            return core_equal and request_burned and slot_burned
        except (ValueError, TypeError, KeyError, RecursionError):
            return False

    @staticmethod
    def _mismatched_uncertain_markers(db) -> list:
        """Uncertainty markers whose key does not embed their own job_id.

        The only valid uncertainty key is '/output-uncertain/v1/<job_id>'. A
        hand-made marker with a different suffix is never cleared by the normal
        per-job path (which rebuilds the key from the job id) and would keep
        forcing a startup write pass on every boot.
        """
        return db.execute(
            "SELECT key, job_id FROM idempotency "
            "WHERE key >= '/output-uncertain/v1/' AND key < '/output-uncertain/v10' "
            "AND key != '/output-uncertain/v1/' || job_id"
        ).fetchall()

    @staticmethod
    def _needs_identity_backfill(db) -> bool:
        """Ordinary-only startup writes only to remove a stale uncertainty marker."""
        # Heal markers left by the older startup code, even if no in-app row
        # exists to trigger the write pass. Never clear unclassifiable history.
        if PostRenderJobs._mismatched_uncertain_markers(db):
            return True
        for row in db.execute("SELECT jobs.submission_json FROM idempotency JOIN jobs ON jobs.id=idempotency.job_id "
                              "WHERE key >= '/output-uncertain/v1/' AND key < '/output-uncertain/v10'"):
            if PostRenderJobs._ordinary_history(row["submission_json"]):
                return True
        needed = False
        for row in db.execute("SELECT * FROM jobs WHERE state='succeeded' OR receipt_sha256 IS NOT NULL"):
            try:
                request = RenderJobSubmission.model_validate_json(row["submission_json"]).request
                if _caption_delivery(request) == "in_app":
                    needed = True
                elif row["output_authority_json"]:
                    json.loads(row["output_authority_json"])
            except (ValueError, TypeError, RecursionError):
                log.warning("post render identity backfill skipped invalid authority job=%s", row["id"])
                # Old ordinary submissions may fail today's stricter schema.
                if not PostRenderJobs._ordinary_history(row["submission_json"]):
                    needed = True
        return needed

    def _backfill_output_identities(self, db) -> None:
        """Recover in-app identities; quarantine unverifiable in-app history."""
        for mismatched in PostRenderJobs._mismatched_uncertain_markers(db):
            db.execute("DELETE FROM idempotency WHERE key=?", (mismatched["key"],))
            log.warning("post render identity backfill deleted mismatched uncertainty marker key=%s job=%s",
                        mismatched["key"], mismatched["job_id"])
        for marked in db.execute("SELECT jobs.* FROM idempotency JOIN jobs ON jobs.id=idempotency.job_id "
                                 "WHERE key >= '/output-uncertain/v1/' AND key < '/output-uncertain/v10'").fetchall():
            if self._ordinary_history(marked["submission_json"]):
                self._clear_ordinary_uncertainty(db, marked)
        for candidate in db.execute("SELECT * FROM jobs WHERE state='succeeded' OR receipt_sha256 IS NOT NULL"):
            try:
                request = RenderJobSubmission.model_validate_json(candidate["submission_json"]).request
                if _caption_delivery(request) != "in_app":
                    try:
                        if candidate["output_authority_json"]:
                            json.loads(candidate["output_authority_json"])
                    except (ValueError, TypeError, RecursionError):
                        log.warning("post render identity backfill skipped invalid authority job=%s", candidate["id"])
                    continue
                authority = self._validate_output_authority(candidate, self._load_output_authority(candidate))
                fallback = authority.get("burned_fallback")
                identity = fallback["artifact"]["final_sha256"] if fallback else authority["final_sha256"]
            except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
                if self._ordinary_history(candidate["submission_json"]):
                    log.warning("post render identity backfill skipped invalid ordinary submission job=%s", candidate["id"])
                    continue
                log.warning("post render identity backfill quarantined authority job=%s", candidate["id"])
                db.execute("INSERT OR IGNORE INTO idempotency(key,job_id,request_hash) VALUES(?,?,?)",
                           ("/output-uncertain/v1/" + candidate["id"], candidate["id"], candidate["request_hash"]))
                continue
            db.execute("DELETE FROM idempotency WHERE key=?", ("/output-uncertain/v1/" + candidate["id"],))
            db.execute("INSERT OR IGNORE INTO idempotency(key,job_id,request_hash) VALUES(?,?,?)",
                       (self._identity_key(identity), candidate["id"], identity))

    @staticmethod
    def _clear_ordinary_uncertainty(db, row) -> None:
        key = "/output-uncertain/v1/" + row["id"]
        if db.execute("SELECT 1 FROM idempotency WHERE key=?", (key,)).fetchone():
            db.execute("DELETE FROM idempotency WHERE key=?", (key,))
            log.warning("post render identity backfill cleared stale ordinary uncertainty job=%s", row["id"])

    @contextlib.contextmanager
    def _db(self):
        db = sqlite3.connect(self.root / "jobs.sqlite", timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _set_crop_target(db, page_id, crop):
        if page_id not in EDITABLE_CROP_PAGES:
            raise RenderJobError("artifact_not_found")
        crop = PageCrop.model_validate(crop)
        raw = json.dumps(crop.model_dump(), sort_keys=True)
        old = db.execute("SELECT crop_json FROM crop_targets WHERE page_id=?", (page_id,)).fetchone()
        if old:
            previous = json.loads(old["crop_json"])
            if previous["page_revision"] > crop.page_revision:
                raise RenderJobError("crop_revision_stale")
            if previous["page_revision"] == crop.page_revision and old["crop_json"] != raw:
                raise RenderJobError("crop_revision_conflict")
        db.execute("INSERT INTO crop_targets(page_id,crop_json) VALUES(?,?) "
                   "ON CONFLICT(page_id) DO UPDATE SET crop_json=excluded.crop_json", (page_id, raw))
        return crop.model_dump()

    def set_crop_target(self, page_id, crop):
        """Posting pushes each committed crop, including undo/reset, before refresh.

        Revisions increase even when zoom returns to a previous value. This is a
        Lab delivery fence, not authority to install a final into a planned post.
        """
        if not good_boy_crop_enabled():
            raise RenderJobError("crop_disabled")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._set_crop_target(db, page_id, crop)

    def _crop_current(self, row, db=None):
        if not good_boy_crop_enabled() or row["crop_page_id"] is None:
            return True
        if db is None:
            with self._db() as connection:
                return self._crop_current(row, connection)
        target = db.execute("SELECT crop_json FROM crop_targets WHERE page_id=?", (row["crop_page_id"],)).fetchone()
        if row["crop_json"] is None:
            # Old pool renders used the full source frame. A centered zoom-1
            # target is the same framing, regardless of its newer revision.
            return target is None or PageCrop.model_validate_json(target["crop_json"]).zoom == 1
        return target is not None and target["crop_json"] == row["crop_json"]

    def enqueue(self, submission: RenderJobSubmission, key: str) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9._:-]{8,200}", key):
            raise RenderJobError("invalid_idempotency_key")
        submission = RenderJobSubmission.model_validate(submission.model_dump(by_alias=True))
        payload = submission_json(submission)
        request_hash = sha256(payload.encode())
        request, now = submission.request, self.clock_ms()
        if request.crop is not None and not good_boy_crop_enabled():
            raise RenderJobError("crop_disabled")
        if request.created_at_ms > now:
            raise RenderJobError("request_future_dated")
        job_id = "render_" + sha256((request.slot_id + "\0" + request.slot_payload_sha256).encode())[:32]
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing_key = db.execute("SELECT * FROM idempotency WHERE key=?", (key,)).fetchone()
            existing = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if existing_key and existing_key["request_hash"] == request_hash:
                return self.status(existing_key["job_id"])
            if ((existing_key and existing_key["request_hash"] != request_hash)
                    or (existing and existing["request_hash"] != request_hash)):
                raise RenderJobError("idempotency_conflict")
            if existing and not self._crop_current(existing, db):
                db.execute("INSERT OR IGNORE INTO idempotency(key,job_id,request_hash) VALUES(?,?,?)",
                           (key, job_id, request_hash))
                return self.status(job_id)
            if good_boy_crop_enabled() and not existing and request.page_id in EDITABLE_CROP_PAGES and request.crop is None:
                raise RenderJobError("crop_metadata_required")
            if request.crop is not None and not existing:
                target = db.execute("SELECT crop_json FROM crop_targets WHERE page_id=?", (request.page_id,)).fetchone()
                if target is None:
                    raise RenderJobError("crop_target_required")
                if target["crop_json"] != json.dumps(request.crop.model_dump(), sort_keys=True):
                    raise RenderJobError("crop_out_of_date")
            if not existing:
                has_provenance = submission.source_provenance is not None
                pool_without_provenance = pool_supplied_submission(submission)
                matches = pool_without_provenance or (has_provenance and source_visual_matches(request))
                state = "queued" if matches else "regeneration_needed"
                reason = None if matches else "source_treatment_mismatch" if has_provenance else "source_treatment_provenance_missing"
                planned_at_ms = _planned_at_ms(submission.slot_payload_json)
                db.execute("INSERT INTO jobs(id,slot_id,slot_hash,request_hash,submission_json,state,available_at_ms,created_at_ms,updated_at_ms,error_code,planned_at_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (job_id, request.slot_id, request.slot_payload_sha256, request_hash, payload, state, now, now, now, reason, planned_at_ms))
            elif slot_source.pending_command(existing) is not None or slot_source.completed_envelope(existing) is not None:
                # A source repair owns this job's state machine until it is
                # finished; a fresh key may not reset its attempts or command.
                raise RenderJobError("source_regeneration_pending")
            elif (existing["state"] == "failed" and existing["error_code"] == "source_response_rejected"
                    and existing["attempts"] >= MAX_ATTEMPTS):
                # A fresh key is an explicit Control Plane recovery request. The
                # key is stored below, so replaying it returns the current job
                # instead of repeatedly resetting a persistent source failure.
                # request_hash matched above, so submission.slot_payload_json is the
                # same payload already stored; backfill planned_at_ms here too, in case
                # this row predates the column and the schema-init backfill hasn't run.
                planned_at_ms = existing["planned_at_ms"]
                if planned_at_ms is None:
                    planned_at_ms = _planned_at_ms(submission.slot_payload_json)
                db.execute("UPDATE jobs SET state='queued',attempt_id=NULL,attempts=0,available_at_ms=?,updated_at_ms=?,error_code=NULL,receipt_sha256=NULL,planned_at_ms=? WHERE id=?",
                           (now, now, planned_at_ms, job_id))
            if request.page_id in EDITABLE_CROP_PAGES:
                # Keep legacy jobs fenceable if the release gate opens without
                # restarting the process (and rerunning the startup backfill).
                db.execute("UPDATE jobs SET crop_page_id=? WHERE id=?", (request.page_id, job_id))
                db.execute("INSERT OR IGNORE INTO crop_image_orders(job_id) VALUES(?)", (job_id,))
            if request.crop is not None:
                db.execute("UPDATE jobs SET crop_json=?,crop_page_id=? WHERE id=?",
                           (json.dumps(request.crop.model_dump(), sort_keys=True), request.page_id, job_id))
            db.execute("INSERT OR IGNORE INTO idempotency(key,job_id,request_hash) VALUES(?,?,?)", (key, job_id, request_hash))
        return self.status(job_id)

    def _row(self, job_id: str):
        with self._db() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise RenderJobError("job_not_found")
        return row

    def require_page(self, job_id: str, page_id: str):
        request = RenderJobSubmission.model_validate_json(self._row(job_id)["submission_json"]).request
        if request.page_id != page_id:
            raise RenderJobError("job_not_found")

    def set_source_loop(self, loop) -> None:
        """The one ASGI loop captured at startup; the source lane dispatches onto it."""
        self.source_loop = loop

    def _optional_row(self, job_id: str):
        """A durable row or None, for bounded prior-hop ancestry resolution."""
        with self._db() as db:
            return db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()

    def status(self, job_id: str) -> dict:
        row = self._row(job_id)
        result = {key: row[key] for key in ("id", "slot_id", "slot_hash", "state", "attempts", "created_at_ms", "updated_at_ms", "error_code", "acknowledged_at_ms", "retired_at_ms")}
        if good_boy_crop_enabled() and row["crop_json"] is not None:
            result["crop"] = json.loads(row["crop_json"])
        if good_boy_crop_enabled() and row["crop_page_id"] is not None:
            result["crop_current"] = self._crop_current(row)
            if not result["crop_current"]:
                result.update(state="kept_aside", error_code="crop_out_of_date", retryable=False,
                              schema="content-lab.post-render-status.v1")
                return result
        result["schema"] = "content-lab.post-render-status.v1"
        if row["state"] == "regeneration_needed":
            result["next_action"] = "regenerate_source_with_treatment_provenance"
        result["retryable"] = row["state"] == "failed" and row["attempts"] < MAX_ATTEMPTS
        envelope = slot_source.completed_envelope(row)
        if envelope is not None and row["state"] == "regeneration_needed":
            result["source_regeneration"] = envelope
        if row["state"] == "succeeded":
            result["receipt_sha256"] = row["receipt_sha256"]
            # Shared clean bytes may have one UNIQUE column owner. Every job
            # retains its actual primary hash in verified output authority.
            request = RenderJobSubmission.model_validate_json(row["submission_json"]).request
            if _caption_delivery(request) == "in_app":
                authority = self._validate_output_authority(row, self._load_output_authority(row))
            else:
                authority = row if row["final_sha256"] is not None else None
                if authority is None and row["output_authority_json"]:
                    try:
                        authority = self._validate_output_authority(row, self._load_output_authority(row))
                    except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
                        log.warning("post render status omitted invalid authority job=%s", row["id"])
            if authority is not None:
                result["final_sha256"] = authority["final_sha256"]
                result["qa_frame_sha256"] = authority["qa_frame_sha256"]
            result["artifacts"] = {kind: f"/api/control-plane/v1/post-renders/{job_id}/artifacts/{kind}" for kind in (("final", "qa", "receipt", "burned_final", "burned_qa")
                    if authority is not None and not self._legacy_clean_output(row, authority)
                    and _caption_delivery(RenderJobSubmission.model_validate_json(row["submission_json"]).request) == "in_app"
                    else ("final", "qa", "receipt"))}
        return result

    def retry(self, job_id: str) -> dict:
        with self._db() as db:
            changed = db.execute("UPDATE jobs SET state='queued',available_at_ms=?,updated_at_ms=?,error_code=NULL WHERE id=? AND state='failed' AND attempts<?",
                                 (self.clock_ms(), self.clock_ms(), job_id, MAX_ATTEMPTS)).rowcount
        if not changed:
            self._row(job_id)
            raise RenderJobError("job_not_retryable")
        return self.status(job_id)

    def provide_provenance(self, job_id: str, submission: RenderJobSubmission) -> dict:
        submission = RenderJobSubmission.model_validate(submission.model_dump(by_alias=True))
        payload = submission_json(submission)
        request_hash = sha256(payload.encode())
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise RenderJobError("job_not_found")
            if row["request_hash"] == request_hash:
                return self.status(job_id)
            if slot_source.pending_command(row) is not None:
                raise RenderJobError("source_regeneration_pending")
            old = RenderJobSubmission.model_validate_json(row["submission_json"]).model_dump(by_alias=True)
            new = submission.model_dump(by_alias=True)
            for value in (old, new):
                value.pop("source_provenance")
                value.pop("source_origin")
                value["request"].pop("source_visual_treatment_json")
                value["request"].pop("source_visual_treatment_sha256")
            if old != new or row["state"] != "regeneration_needed" or row["attempts"] != 0:
                raise RenderJobError("provenance_revision_conflict")
            if submission.source_provenance is None:
                raise RenderJobError("source_treatment_provenance_missing")
            matches = source_visual_matches(submission.request)
            now = self.clock_ms()
            db.execute("INSERT INTO provenance_updates(job_id,old_submission_json,new_request_hash,updated_at_ms) VALUES(?,?,?,?)",
                       (job_id, row["submission_json"], request_hash, now))
            db.execute("UPDATE jobs SET request_hash=?,submission_json=?,state=?,error_code=?,available_at_ms=?,updated_at_ms=? WHERE id=?",
                       (request_hash, payload, "queued" if matches else "regeneration_needed",
                        None if matches else "source_treatment_mismatch", now, now, job_id))
        return self.status(job_id)

    def request_source_regeneration(self, job_id: str, page_id: str, request, key: str) -> dict:
        """Queue one original-master repair for a source-mismatched prepared job.

        The wire body carries identity only. Everything the repair needs (page,
        account, slot payload hash, requested visual, source SHA, parent recipe
        and exact cut window) comes from the immutable submission and the
        parent generation job, so nothing here can redirect the cut. Every
        authority failure refuses before queueing and before any media IO, and
        the immutable submission_json is never rewritten.
        """
        if not re.fullmatch(r"[A-Za-z0-9._:-]{8,200}", key):
            raise RenderJobError("invalid_idempotency_key")
        request = slot_source.SourceRegenerationRequest.model_validate(request.model_dump(by_alias=True))
        parent_id = request.parent_generation_job_id
        request_hash = sha256(slot_source.canonical_json({
            "schema": slot_source.REQUEST_SCHEMA, "jobId": job_id,
            "pageId": page_id, "parentGenerationJobId": parent_id,
        }).encode())
        row = self._row(job_id)
        submission = RenderJobSubmission.model_validate_json(row["submission_json"])
        if submission.request.page_id != page_id:
            raise RenderJobError("job_not_found")
        queued = slot_source.pending_command(row) or slot_source.completed_envelope(row)
        if queued is not None:
            # A repeated key observes the current state instead of re-deciding.
            return self._replay_source_regeneration(job_id, key, request_hash, queued, parent_id)
        if (row["state"] != "regeneration_needed" or row["attempts"] != 0
                or row["acknowledged_at_ms"] is not None or row["retired_at_ms"] is not None):
            raise RenderJobError("source_regeneration_not_needed")
        try:
            command = slot_source.resolve_parent_authority(
                page_id=page_id, parent_generation_job_id=parent_id, request=submission.request,
                prior_row_loader=self._optional_row,
            )
        except slot_source.SourceRegenerationError as error:
            raise RenderJobError(error.code) from error
        command["submissionSha256"] = row["request_hash"]
        encoded, now = slot_source.canonical_json(command), self.clock_ms()
        job_lock = _locked(self.root / "locks" / (job_id + ".lock"))
        if job_lock is None:
            raise RenderJobError("source_regeneration_busy")
        with job_lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if current is None:
                raise RenderJobError("job_not_found")
            keyed = db.execute("SELECT * FROM idempotency WHERE key=?", (key,)).fetchone()
            if keyed is not None:
                if keyed["request_hash"] != request_hash or keyed["job_id"] != job_id:
                    raise RenderJobError("idempotency_conflict")
                return self.status(job_id)
            landed = slot_source.pending_command(current) or slot_source.completed_envelope(current)
            if landed is not None:
                raise RenderJobError("source_regeneration_conflict")
            changed = db.execute(
                "UPDATE jobs SET state='queued',available_at_ms=?,updated_at_ms=?,output_authority_json=? "
                "WHERE id=? AND state='regeneration_needed' AND attempts=0 "
                "AND acknowledged_at_ms IS NULL AND retired_at_ms IS NULL "
                "AND output_authority_json IS NULL",
                (now, now, encoded, job_id),
            ).rowcount
            if changed != 1:
                raise RenderJobError("source_regeneration_conflict")
            db.execute("INSERT INTO idempotency(key,job_id,request_hash) VALUES(?,?,?)",
                       (key, job_id, request_hash))
        return self.status(job_id)

    def _replay_source_regeneration(self, job_id: str, key: str, request_hash: str,
                                    existing: dict, parent_id: str) -> dict:
        """Only the queueing key replays; any other key observes a conflict.

        A queued command names its parent at the top level; a completed
        envelope names it on the nested receipt. Both must match the caller's
        id, and only the queueing key may observe the current state.
        """
        stored_parent = existing.get("parentGenerationJobId")
        if stored_parent is None and isinstance(existing.get("receipt"), dict):
            stored_parent = existing["receipt"].get("parent_generation_job_id")
        if stored_parent != parent_id:
            raise RenderJobError("source_regeneration_conflict")
        with self._db() as db:
            keyed = db.execute("SELECT * FROM idempotency WHERE key=?", (key,)).fetchone()
        if keyed is None:
            raise RenderJobError("source_regeneration_pending")
        if keyed["request_hash"] != request_hash or keyed["job_id"] != job_id:
            raise RenderJobError("idempotency_conflict")
        return self.status(job_id)

    def _run_source_regenerator(self, command: dict, work_dir, job_id: str, attempt_id: str):
        """Dispatch the source repair onto the one captured ASGI loop.

        The default renderer reaches services.ffmpeg.run_color_correct, whose
        process-wide asyncio.Semaphore must share the main loop. A missing loop
        fails closed rather than spinning a private asyncio.run loop inside the
        worker thread; injected test regenerators stay loop-free.
        """
        regenerator = self.source_regenerator
        if regenerator is slot_source.regenerate:
            if self.source_loop is None:
                raise slot_source.SourceRegenerationError("source_regeneration_runtime_unavailable")
            return regenerator(
                command, work_dir, job_id=job_id, attempt_id=attempt_id, loop=self.source_loop,
            )
        return regenerator(command, work_dir, job_id=job_id, attempt_id=attempt_id)

    def _execute_source_regeneration(self, old, command: dict) -> None:
        """One fenced attempt of the original-master repair lane."""
        if not self._has_workspace_capacity(job_id=old["id"]):
            return
        now, attempt_id = self.clock_ms(), uuid.uuid4().hex
        with self._db() as db:
            if old["attempts"] >= MAX_ATTEMPTS:
                db.execute("UPDATE jobs SET state='failed',error_code='retry_budget_exhausted',"
                           "updated_at_ms=? WHERE id=?", (now, old["id"]))
                return
            if old["state"] == "running":
                db.execute("UPDATE attempts SET state='interrupted',ended_at_ms=?,"
                           "error_code='incomplete_after_restart' WHERE id=?",
                           (now, old["attempt_id"]))
            db.execute("UPDATE jobs SET state='running',attempt_id=?,attempts=attempts+1,"
                       "updated_at_ms=? WHERE id=? AND attempt_id IS ?",
                       (attempt_id, now, old["id"], old["attempt_id"]))
            db.execute("INSERT INTO attempts(id,job_id,state,started_at_ms) VALUES(?,?,'running',?)",
                       (attempt_id, old["id"], now))
        if command.get("submissionSha256") != old["request_hash"]:
            with self._db() as db:
                db.execute("UPDATE jobs SET state='failed',error_code='source_regeneration_command_stale',"
                           "updated_at_ms=? WHERE id=? AND attempt_id=?",
                           (now, old["id"], attempt_id))
                db.execute("UPDATE attempts SET state='failed',error_code=?,ended_at_ms=? WHERE id=?",
                           ("source_regeneration_command_stale", now, attempt_id))
            return
        attempt_root = self.root / "attempts" / old["id"] / attempt_id
        try:
            slot_source.revalidate_parent_authority(command)
            attempt_root.mkdir(parents=True, exist_ok=False, mode=0o700)
            envelope = self._run_source_regenerator(
                command, attempt_root / "source-regeneration", old["id"], attempt_id,
            )
            self._finish_source_regeneration(old["id"], attempt_id, envelope)
        except Exception as error:
            code = getattr(error, "code", "source_regeneration_failed")
            log.warning("post render source repair failed job=%s attempt=%s reason=%s",
                        old["id"], attempt_id, code, exc_info=log.isEnabledFor(logging.DEBUG))
            now = self.clock_ms()
            state = "queued" if code in RETRY_CODES and old["attempts"] < MAX_ATTEMPTS else "failed"
            with self._db() as db:
                # The repair command stays in output_authority_json, so the
                # existing retry door re-runs this same fenced lane.
                db.execute("UPDATE jobs SET state=?,error_code=?,available_at_ms=?,updated_at_ms=? "
                           "WHERE id=? AND attempt_id=? AND state='running'",
                           (state, code, now + 5000 * old["attempts"], now, old["id"], attempt_id))
                db.execute("UPDATE attempts SET state='failed',error_code=?,ended_at_ms=? WHERE id=?",
                           (code, now, attempt_id))

    def _fail_source_regeneration(self, row, code: str) -> None:
        """Refuse rather than silently fall back to the prepared caption renderer."""
        now = self.clock_ms()
        with self._db() as db:
            db.execute("UPDATE jobs SET state='failed',error_code=?,updated_at_ms=? "
                       "WHERE id=? AND state IN ('queued','running')", (code, now, row["id"]))
            if row["attempt_id"]:
                db.execute("UPDATE attempts SET state='failed',error_code=?,ended_at_ms=? "
                           "WHERE id=? AND ended_at_ms IS NULL", (code, now, row["attempt_id"]))

    def _finish_source_regeneration(self, job_id: str, attempt_id: str, envelope: dict) -> None:
        """Publish the repaired-source envelope; the job never becomes succeeded."""
        row = self._row(job_id)
        request = RenderJobSubmission.model_validate_json(row["submission_json"]).request
        slot_source.verify_envelope(
            envelope, root=self.root, job_id=job_id, attempt_id=attempt_id,
            not_before_ms=request.created_at_ms, not_after_ms=self.clock_ms(),
        )
        if slot_source.pending_command(row) is None and slot_source.completed_envelope(row) is None:
            raise RenderJobError("source_regeneration_command_missing")
        encoded, now = slot_source.canonical_json(envelope), self.clock_ms()
        with self._db() as db:
            changed = db.execute(
                "UPDATE jobs SET state='regeneration_needed',output_authority_json=?,updated_at_ms=? "
                "WHERE id=? AND attempt_id=? AND state='running' "
                "AND final_sha256 IS NULL AND qa_frame_sha256 IS NULL",
                (encoded, now, job_id, attempt_id),
            ).rowcount
            if changed != 1:
                raise RenderJobError("attempt_fenced")
            db.execute("UPDATE attempts SET state='succeeded',ended_at_ms=? WHERE id=?", (now, attempt_id))

    def _resume_source_regeneration(self, row) -> bool:
        """Finish a repair whose envelope landed but whose state write did not."""
        envelope = slot_source.completed_envelope(row)
        if envelope is None or not row["attempt_id"]:
            return False
        try:
            self._finish_source_regeneration(row["id"], row["attempt_id"], envelope)
            return True
        except (OSError, ValueError, TypeError):
            # Unverifiable or incomplete bytes: rerun the same command authority.
            return False

    def _output(self, row) -> Path:
        return self.root / "attempts" / row["id"] / row["attempt_id"] / "render"

    @staticmethod
    def _legacy_clean_output(row, authority: dict) -> bool:
        """Recognize already-committed clean-only success, never a new attempt.

        The retained authority must agree exactly with the candidate facts and
        all four durable byte pins. Absence of media alone is not a legacy
        signal: any promised fallback (even null/malformed) still requires the
        pair. No request, receipt, or authority is rewritten for compatibility.
        """
        if row["state"] != "succeeded" or not isinstance(authority, dict):
            return False
        receipt = authority.get("receipt")
        if (not isinstance(receipt, dict) or receipt.get("caption_delivery") != "in_app"
                or "burned_fallback" in receipt or "burned_fallback" in authority):
            return False
        if any(not row[key] or row[key] != authority.get(key) for key in
               ("receipt_sha256", "final_sha256", "qa_frame_sha256", "final_byte_length")):
            return False
        try:
            retained = json.loads(row["output_authority_json"])
            if not isinstance(retained, dict):
                return False
            return {k: v for k, v in retained.items() if k != "receipt_bytes_b64"} == {k: v for k, v in authority.items() if k != "receipt_bytes_b64"}
        except (TypeError, ValueError, RecursionError):
            return False

    def _authenticate_receipt(self, row, authority: dict) -> None:
        """Match decoded receipt contents AND exact bytes to the immutable pin.

        Old canonical receipts can be reconstructed and checked, never guessed.
        Other old encodings require their still-present original file. A retired
        receipt whose bytes cannot be recovered refuses without paid rerender.
        """
        receipt = authority["receipt"]
        encoded = authority.get("receipt_bytes_b64")
        try:
            if encoded is not None:
                if not isinstance(encoded, str) or len(encoded) > 87384:
                    raise ValueError("receipt encoding")
                raw = base64.b64decode(encoded, validate=True)
            else:
                raw = json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
                if sha256(raw) != authority["receipt_sha256"]:
                    with (self._output(row) / "receipt.json").open("rb") as file:
                        raw = file.read(65537)
            if (len(raw) > 65536 or sha256(raw) != authority["receipt_sha256"]
                    or json.loads(raw) != receipt
                    or row["state"] == "succeeded" and not row["receipt_sha256"]):
                raise ValueError("receipt binding")
        except (OSError, ValueError, TypeError, RecursionError, binascii.Error) as error:
            log.warning("post render receipt authentication refused job=%s", row["id"])
            raise RenderJobError("output_authority_changed") from error

    def _validate_output_authority(self, row, authority: dict) -> dict:
        """Validate durable output facts against the immutable request and job row."""
        if authority.get("schema") != OUTPUT_AUTHORITY_SCHEMA:
            raise RenderJobError("output_authority_invalid")
        receipt = authority.get("receipt")
        evidence = authority.get("decode")
        if not isinstance(receipt, dict) or not isinstance(evidence, dict):
            raise RenderJobError("output_authority_invalid")
        request = RenderJobSubmission.model_validate_json(row["submission_json"]).request
        for field in ("slot_id", "slot_payload_sha256", "page_id", "program_id", "device_serial", "account",
                      "source_sha256", "caption_sha256", "treatment_sha256", "renderer_id", "renderer_version"):
            if receipt.get(field) != getattr(request, field):
                raise RenderJobError("receipt_binding_mismatch")
        expected_crop = request.crop.model_dump() if request.crop is not None else None
        if receipt.get("crop") != expected_crop:
            raise RenderJobError("receipt_binding_mismatch")
        repair = getattr(request, "source_duration_repair", None)
        if repair is not None:
            from services.source_duration_repair import command_digest
            if receipt.get("source_duration_repair_sha256") != command_digest(repair):
                raise RenderJobError("receipt_binding_mismatch")
        elif "source_duration_repair_sha256" in receipt:
            raise RenderJobError("receipt_binding_mismatch")
        expected_schema = "posting-prepared-artifact/v2" if isinstance(request, TimedPostRenderRequest) else "posting-prepared-artifact/v1"
        if receipt.get("schema") != expected_schema:
            raise RenderJobError("receipt_binding_mismatch")
        if isinstance(request, TimedPostRenderRequest):
            timing, phrases = _resolve_timing(request)
            duration = receipt.get("duration_ms")
            if (type(duration) is not int
                    or abs(duration - timing["durationMs"]) > DURATION_TOLERANCE_MS):
                raise RenderJobError("receipt_binding_mismatch")
            for field in ("lyric_timing_set_id", "lyric_timing_sha256", "sound_id", "source_program_id", "source_program_sha256"):
                if receipt.get(field) != getattr(request, field):
                    raise RenderJobError("receipt_binding_mismatch")
            supplied_phrases = receipt.get("phrases")
            if (not isinstance(supplied_phrases, list) or len(supplied_phrases) != len(phrases)
                    or any(not isinstance(got, dict) or {k: got.get(k) for k in ("startMs", "endMs", "text")} != expected
                           or not re.fullmatch(r"[0-9a-f]{64}", str(got.get("pngSha256", "")))
                           for got, expected in zip(supplied_phrases, phrases))):
                raise RenderJobError("receipt_binding_mismatch")
            expected_frames = [(index, frame) for index in sorted({0, len(phrases) - 1})
                               for frame in sorted({math.ceil(phrases[index]["startMs"] * 30 / 1000), math.ceil(phrases[index]["endMs"] * 30 / 1000) - 1})]
            checks = receipt.get("phrase_frame_evidence")
            if (not isinstance(checks, list) or len(checks) != len(expected_frames)
                    or any(not isinstance(check, dict) or (check.get("phraseIndex"), check.get("frame")) != expected
                           or type(check.get("maxMeanGlyphError")) not in (int, float)
                           or not math.isfinite(check["maxMeanGlyphError"]) or not 0 <= check["maxMeanGlyphError"] <= 35
                           or not re.fullmatch(r"[0-9a-f]{64}", str(check.get("sha256", "")))
                           for check, expected in zip(checks, expected_frames))
                    or evidence.get("decoded_video_frames") != 600):
                raise RenderJobError("lyric_frame_evidence_missing")
        final_sha = authority.get("final_sha256")
        qa_sha = authority.get("qa_frame_sha256")
        final_length = authority.get("final_byte_length")
        if (not isinstance(final_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", final_sha)
                or not isinstance(qa_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", qa_sha)
                or not isinstance(final_length, int) or isinstance(final_length, bool) or final_length <= 0
                or receipt.get("final_sha256") != final_sha
                or receipt.get("final_byte_length") != final_length
                or receipt.get("qa_frame_sha256") != qa_sha or final_sha == request.source_sha256
                or receipt.get("final_object_key") != f"posting/final/{final_sha}.mp4"
                or receipt.get("mime_type") != "video/mp4" or receipt.get("width") != 1080 or receipt.get("height") != 1920
                or type(receipt.get("completed_at_ms")) not in (int, float)
                or not request.created_at_ms <= receipt["completed_at_ms"] <= self.clock_ms()):
            raise RenderJobError("artifact_binding_mismatch")
        # Retained JSON can be well formed while nested evidence has wrong types.
        # Refuse before comparisons/member access; never repair paid evidence in place.
        probe = evidence.get("final_probe")
        if (evidence.get("final_sha256") != final_sha or evidence.get("qa_frame_sha256") != qa_sha
                or type(evidence.get("decoded_video_frames")) not in (int, float)
                or evidence["decoded_video_frames"] <= 0
                or not isinstance(probe, dict)
                or probe.get("duration_ms") != receipt.get("duration_ms")
                or type(receipt.get("duration_ms")) not in (int, float)
                or receipt["duration_ms"] <= 0):
            raise RenderJobError("decode_evidence_missing")
        refused = authority.get("burned_fallback_refused")
        if refused is not None and _caption_delivery(request) == "in_app" and not self._legacy_clean_output(row, authority):
            if (not isinstance(refused, dict) or set(refused) != {"code"}
                    or refused.get("code") not in IN_APP_FALLBACK_CLEAN_ONLY_CODES
                    or receipt.get("caption_delivery") != "in_app"
                    or "burned_fallback" in receipt or "burned_fallback" in authority):
                raise RenderJobError("burned_fallback_invalid")
        elif _caption_delivery(request) == "in_app" and not self._legacy_clean_output(row, authority):
            fallback = receipt.get("burned_fallback")
            burned = authority.get("burned_fallback")
            if (receipt.get("caption_delivery") != "in_app" or not isinstance(fallback, dict)
                    or not isinstance(burned, dict) or fallback != burned.get("artifact")
                    or set(fallback) != {"final_sha256", "final_byte_length", "final_object_key", "qa_frame_sha256"}
                    or any(not re.fullmatch(r"[0-9a-f]{64}", str(fallback.get(key, "")))
                           for key in ("final_sha256", "qa_frame_sha256"))
                    or type(fallback.get("final_byte_length")) is not int
                    or not 0 < fallback["final_byte_length"] <= MAX_FINAL_BYTES
                    or fallback["final_sha256"] in {final_sha, request.source_sha256}
                    or fallback["final_object_key"] != f"posting/dual-final/{fallback['final_sha256']}.mp4"):
                raise RenderJobError("burned_fallback_invalid")
            decode = burned.get("decode")
            if not isinstance(decode, dict):
                raise RenderJobError("burned_fallback_decode_missing")
            probe = decode.get("final_probe")
            if (decode.get("final_sha256") != fallback["final_sha256"]
                    or decode.get("qa_frame_sha256") != fallback["qa_frame_sha256"]
                    or type(decode.get("decoded_video_frames")) not in (int, float)
                    or decode["decoded_video_frames"] <= 0
                    or not isinstance(probe, dict)
                    or not _paired_duration_matches(
                        receipt.get("duration_ms"), probe.get("duration_ms"),
                        evidence.get("decoded_video_frames"), decode.get("decoded_video_frames"))
                    or (probe.get("width"), probe.get("height"), probe.get("video_codec"), probe.get("pixel_format"))
                       != (1080, 1920, "h264", "yuv420p")):
                raise RenderJobError("burned_fallback_decode_missing")
        elif _caption_delivery(request) != "in_app" and ("burned_fallback" in receipt or "caption_delivery" in receipt
                                                         or "burned_fallback_refused" in authority):
            raise RenderJobError("burned_fallback_invalid")
        receipt_sha = authority.get("receipt_sha256")
        if (not isinstance(receipt_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", receipt_sha)
                or row["receipt_sha256"] and row["receipt_sha256"] != receipt_sha
                or row["final_sha256"] and row["final_sha256"] != final_sha
                or row["qa_frame_sha256"] and row["qa_frame_sha256"] != qa_sha
                or row["final_byte_length"] and row["final_byte_length"] != final_length):
            raise RenderJobError("output_authority_changed")
        if _caption_delivery(request) == "in_app":
            self._authenticate_receipt(row, authority)
        return authority

    @staticmethod
    def _load_output_authority(row) -> dict:
        """Decode retained evidence through the existing typed refusal contract.

        Missing or corrupt authority is retained unchanged. Status/replay must
        not invent authority from primary pins or start another render.
        """
        encoded = row["output_authority_json"]
        if not encoded:
            raise RenderJobError("output_authority_missing")
        try:
            authority = json.loads(encoded)
        except (TypeError, ValueError, RecursionError) as error:
            raise RenderJobError("output_authority_invalid") from error
        if not isinstance(authority, dict):
            raise RenderJobError("output_authority_invalid")
        return authority

    def _verify_output(self, row) -> dict:
        """Return verified output facts from media, or its durable tombstone once removed."""
        from services.post_render import _file_hash
        output = self._output(row)
        required = tuple(output / name for name in ("receipt.json", "final.mp4", "qa.jpg", "decode.json"))
        if not output.is_dir() or not all(path.is_file() for path in required):
            return self._validate_output_authority(row, self._load_output_authority(row))
        with (output / "receipt.json").open("rb") as file:
            receipt_bytes = file.read(64 * 1024 + 1)
        if len(receipt_bytes) > 64 * 1024:
            raise RenderJobError("receipt_invalid")
        receipt = json.loads(receipt_bytes)
        request = RenderJobSubmission.model_validate_json(row["submission_json"]).request
        expected_schema = "posting-prepared-artifact/v2" if isinstance(request, TimedPostRenderRequest) else "posting-prepared-artifact/v1"
        if receipt.get("schema") != expected_schema:
            raise RenderJobError("receipt_invalid")
        final_sha, final_length = _file_hash(output / "final.mp4", MAX_FINAL_BYTES)
        qa_sha, _ = _file_hash(output / "qa.jpg", MAX_QA_BYTES)
        with (output / "decode.json").open("rb") as file:
            evidence_bytes = file.read(64 * 1024 + 1)
        if len(evidence_bytes) > 64 * 1024:
            raise RenderJobError("decode_evidence_invalid")
        evidence = json.loads(evidence_bytes)
        receipt_sha = sha256(receipt_bytes)
        authority = {
            "schema": OUTPUT_AUTHORITY_SCHEMA,
            "receipt_sha256": receipt_sha,
            "final_sha256": final_sha,
            "qa_frame_sha256": qa_sha,
            "final_byte_length": final_length,
            "receipt": receipt,
            "decode": evidence,
        }
        if _caption_delivery(request) == "in_app":
            authority["receipt_bytes_b64"] = base64.b64encode(receipt_bytes).decode("ascii")
        if _caption_delivery(request) != "in_app" and (output / BURNED_REFUSED_MARKER).exists():
            raise RenderJobError("burned_fallback_invalid")  # a refusal marker only belongs to an in-app clean-only output
        refused = (_burned_refused_code(output) if _caption_delivery(request) == "in_app"
                   and not self._legacy_clean_output(row, authority) else None)
        if refused is not None:
            authority["burned_fallback_refused"] = {"code": refused}
        elif _caption_delivery(request) == "in_app" and not self._legacy_clean_output(row, authority):
            try:
                burned_sha, burned_length = _file_hash(output / "burned/final.mp4", MAX_FINAL_BYTES)
                burned_qa, _ = _file_hash(output / "burned/qa.jpg", MAX_QA_BYTES)
                decode_bytes = (output / "burned/decode.json").read_bytes()
                if len(decode_bytes) > 64 * 1024:
                    raise ValueError("oversized decode")
                authority["burned_fallback"] = {"artifact": {
                    "final_sha256": burned_sha, "final_byte_length": burned_length,
                    "final_object_key": f"posting/dual-final/{burned_sha}.mp4", "qa_frame_sha256": burned_qa},
                    "decode": json.loads(decode_bytes)}
            except (OSError, ValueError) as error:
                raise RenderJobError("burned_fallback_invalid") from error
        return self._validate_output_authority(row, authority)

    @staticmethod
    def _authority_values(authority: dict) -> tuple[str, str, str, int, str]:
        return (
            authority["receipt_sha256"],
            authority["final_sha256"],
            authority["qa_frame_sha256"],
            authority["final_byte_length"],
            json.dumps(authority, sort_keys=True, separators=(",", ":")),
        )

    def _reserve_output_identity(self, db, row, authority: dict) -> str | None:
        """Reserve the captioned output inside the caller's writer transaction.

        Clean bytes alone omit the caption and are reusable only with a distinct
        verified burned fallback. Keep the existing UNIQUE primary column and
        use its existing NULL/shared-authority convention for later clean owners.
        """
        primary = authority["final_sha256"]
        fallback = authority.get("burned_fallback")
        identity = fallback["artifact"]["final_sha256"] if fallback else primary
        request = RenderJobSubmission.model_validate_json(row["submission_json"]).request
        if _caption_delivery(request) == "in_app":
            self._validate_output_authority(row, authority)
            duplicate = db.execute("SELECT id FROM jobs WHERE id<>? AND final_sha256=? LIMIT 1",
                                   (row["id"], identity)).fetchone()
            if duplicate:
                raise RenderJobError("duplicate_output")
            key = self._identity_key(identity)
            reserved = db.execute("SELECT job_id FROM idempotency WHERE key=?", (key,)).fetchone()
            if reserved and reserved["job_id"] != row["id"]:
                raise RenderJobError("duplicate_output")
            uncertain = db.execute("SELECT job_id FROM idempotency WHERE key>=? AND key<? LIMIT 1",
                                   ("/output-uncertain/v1/", "/output-uncertain/v10")).fetchone()
            if uncertain:
                raise RenderJobError("output_authority_uncertain")
            db.execute("INSERT OR IGNORE INTO idempotency(key,job_id,request_hash) VALUES(?,?,?)",
                       (key, row["id"], identity))
        else:
            # A retained in-app burned identity also fences ordinary outputs,
            # even when its historical JSON was damaged after reservation.
            reserved = db.execute("SELECT job_id FROM idempotency WHERE key=?",
                                  (self._identity_key(identity),)).fetchone()
            if reserved and reserved["job_id"] != row["id"]:
                raise RenderJobError("duplicate_output")
            # Preserve ordinary writes and duplicate semantics; isolate bad JSON.
            duplicate = db.execute(
                "SELECT id FROM jobs WHERE id<>? AND (final_sha256=? OR "
                "COALESCE(json_extract(CASE WHEN json_valid(output_authority_json) THEN output_authority_json END,'$.burned_fallback.artifact.final_sha256'),"
                "json_extract(CASE WHEN json_valid(output_authority_json) THEN output_authority_json END,'$.final_sha256'))=?) LIMIT 1",
                (row["id"], identity, identity)).fetchone()
            if duplicate:
                raise RenderJobError("duplicate_output")
        owner = db.execute("SELECT id FROM jobs WHERE final_sha256=? AND id<>?",
                           (primary, row["id"])).fetchone()
        if owner and not fallback:
            raise RenderJobError("duplicate_output")
        return None if owner else primary

    def _persist_output_authority(self, row, authority: dict) -> None:
        values = self._authority_values(authority)
        try:
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                stored_primary = self._reserve_output_identity(db, row, authority)
                db.execute(
                    "UPDATE jobs SET receipt_sha256=?,final_sha256=?,qa_frame_sha256=?,"
                    "final_byte_length=?,output_authority_json=? WHERE id=?",
                    (values[0], stored_primary, *values[2:], row["id"]),
                )
        except sqlite3.IntegrityError as error:
            raise RenderJobError("duplicate_output") from error

    def artifact(self, job_id: str, kind: str) -> Path:
        if kind == "source":
            # Exact repaired-source bytes for the authenticated download door,
            # re-verified against the durable envelope before every reuse.
            row = self._row(job_id)
            envelope = slot_source.completed_envelope(row)
            if (envelope is None or row["state"] != "regeneration_needed"
                    or row["retired_at_ms"] is not None or not row["attempt_id"]):
                raise RenderJobError("artifact_not_ready")
            try:
                request = RenderJobSubmission.model_validate_json(row["submission_json"]).request
                return slot_source.verify_envelope(
                    envelope, root=self.root, job_id=job_id, attempt_id=row["attempt_id"],
                    not_before_ms=request.created_at_ms, not_after_ms=self.clock_ms(),
                )
            except slot_source.SourceRegenerationError as error:
                raise RenderJobError("artifact_not_ready") from error
        names = {"final": "final.mp4", "qa": "qa.jpg", "receipt": "receipt.json",
                 "burned_final": "burned/final.mp4", "burned_qa": "burned/qa.jpg"}
        if kind not in names:
            raise RenderJobError("artifact_not_found")
        row = self._row(job_id)
        if not self._crop_current(row):
            raise RenderJobError("crop_out_of_date")
        if row["state"] != "succeeded" or row["retired_at_ms"] is not None:
            raise RenderJobError("artifact_not_ready")
        output = self._output(row)
        if not all((output / name).is_file() for name in ("receipt.json", "final.mp4", "qa.jpg", "decode.json")):
            raise RenderJobError("artifact_not_ready")
        self._verify_output(row)
        # Verification can be slow; do not deliver a target superseded during IO.
        if not self._crop_current(row):
            raise RenderJobError("crop_out_of_date")
        path = self._output(row) / names[kind]
        if not path.is_file():
            raise RenderJobError("artifact_not_found")
        return path

    def acknowledge(self, job_id: str, source_ack=None) -> dict:
        """Record downstream admission.

        A bodyless ACK marks a succeeded final admitted; a closed source-ack
        body marks a completed source-only attempt admitted by its exact
        attempt id, source SHA and slot payload SHA. Both are idempotent: a
        replay after acknowledgment (including after retirement) returns the
        current status from durable metadata without re-verifying deleted media.
        """
        row = self._row(job_id)
        if source_ack is None:
            if row["state"] != "succeeded":
                raise RenderJobError("acknowledge_not_ready")
            if row["acknowledged_at_ms"]:
                return self.status(job_id)
            authority = self._verify_output(row)
            self._persist_output_authority(row, authority)
            now = self.clock_ms()
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                if not self._crop_current(row, db):
                    raise RenderJobError("crop_out_of_date")
                db.execute(
                    "UPDATE jobs SET acknowledged_at_ms=? WHERE id=? AND acknowledged_at_ms IS NULL",
                    (now, job_id),
                )
            return self.status(job_id)
        return self._acknowledge_source(row, source_ack)

    def _acknowledge_source(self, row, source_ack) -> dict:
        """Acknowledge one completed source-only attempt by its exact identity."""
        if row["state"] != "regeneration_needed":
            raise RenderJobError("acknowledge_not_ready")
        envelope = slot_source.completed_envelope(row)
        if envelope is None:
            raise RenderJobError("acknowledge_not_ready")
        receipt, artifact = envelope.get("receipt"), envelope.get("artifact")
        if (
            not isinstance(receipt, dict)
            or not isinstance(artifact, dict)
            or source_ack.attempt_id != row["attempt_id"]
            or source_ack.attempt_id != receipt.get("attempt_id")
            or source_ack.source_sha256 != receipt.get("source_sha256")
            or source_ack.source_sha256 != artifact.get("sha256")
            or source_ack.slot_payload_sha256 != row["slot_hash"]
        ):
            raise RenderJobError("source_ack_mismatch")
        now = self.clock_ms()
        with self._db() as db:
            db.execute(
                "UPDATE jobs SET acknowledged_at_ms=? WHERE id=? AND acknowledged_at_ms IS NULL",
                (now, job_id := row["id"]),
            )
        return self.status(job_id)

    def retire(self, job_id: str) -> dict:
        """Remove media for an acknowledged, succeeded job, keeping its tombstone.

        Receipt/hash/idempotency rows are retained; only the attempt directory
        is deleted. Unacknowledged or non-succeeded jobs are never touched.
        """
        row = self._row(job_id)
        if row["state"] != "succeeded" or not row["acknowledged_at_ms"]:
            raise RenderJobError("retire_not_ready")
        if row["retired_at_ms"]:
            return self.status(job_id)
        if not self._retire_row(row):
            raise RenderJobError("retirement_failed")
        return self.status(job_id)

    def _persist_shared_output_authority(self, row, authority: dict) -> None:
        """Tombstone a job whose final bytes another job already owns.

        jobs.final_sha256 is UNIQUE, so the owning job keeps that column; this
        row keeps the full output authority JSON (which names the same final
        hash), the receipt and QA hashes, and the byte length.
        """
        receipt_sha, _final_sha, qa_sha, length, encoded = self._authority_values(authority)
        with self._db() as db:
            db.execute(
                "UPDATE jobs SET receipt_sha256=?,qa_frame_sha256=?,final_byte_length=?,"
                "output_authority_json=? WHERE id=?",
                (receipt_sha, qa_sha, length, encoded, row["id"]),
            )

    def _retire_row(self, row, *, authority: dict | None = None, allow_shared_final: bool = False) -> bool:
        """Persist output authority, then remove media and finally mark retired."""
        authority = authority or self._verify_output(row)
        try:
            self._persist_output_authority(row, authority)
        except RenderJobError as error:
            if error.code != "duplicate_output" or not allow_shared_final:
                raise
            self._persist_shared_output_authority(row, authority)
        attempt_dir = self._output(row).parent.parent
        try:
            shutil.rmtree(attempt_dir)
        except FileNotFoundError:
            pass
        except OSError:
            log.exception("post render retirement deletion failed job=%s", row["id"])
            return False
        if attempt_dir.exists():
            log.error("post render retirement deletion failed job=%s directory remains", row["id"])
            return False
        with self._db() as db:
            db.execute(
                "UPDATE jobs SET retired_at_ms=? WHERE id=? AND retired_at_ms IS NULL",
                (self.clock_ms(), row["id"]),
            )
            db.execute("UPDATE attempts SET state='retired' WHERE job_id=?", (row["id"],))
        return True

    def _gc(self) -> None:
        """Retire acknowledged, succeeded media after the safety window.

        Best-effort, called from the worker loop. Rows become tombstones
        (receipt/hash/idempotency retained); the attempt directory is removed.
        """
        cutoff = self.clock_ms() - _retire_after_ms()
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE state='succeeded' AND acknowledged_at_ms IS NOT NULL "
                "AND retired_at_ms IS NULL AND acknowledged_at_ms<=?",
                (cutoff,),
            ).fetchall()
        for row in rows:
            try:
                self._retire_row(row)
            except (OSError, ValueError, TypeError):
                log.exception("post render retirement failed job=%s", row["id"])
        self._gc_source_media(cutoff)
        self._gc_failed_attempt_media()
        if self._gc_auxiliary_history():
            self._checkpoint_wal()

    def _gc_source_media(self, cutoff: int) -> int:
        """Retire acknowledged completed source-only attempt media after the window.

        Source repairs stay in state='regeneration_needed' with a completed
        envelope (never 'succeeded'), so the ordinary state='succeeded' GC never
        reaches their media. Once the Worker acknowledges the exact source bytes,
        the attempt directory is removed while the jobs row (request, envelope,
        ancestry, idempotency, tombstone) and the attempts row are retained.
        """
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE state='regeneration_needed' "
                "AND acknowledged_at_ms IS NOT NULL AND retired_at_ms IS NULL "
                "AND acknowledged_at_ms<=?",
                (cutoff,),
            ).fetchall()
        removed = 0
        for row in rows:
            if slot_source.completed_envelope(row) is None:
                continue
            attempt_dir = self.root / "attempts" / row["id"]
            try:
                if attempt_dir.exists():
                    shutil.rmtree(attempt_dir)
            except OSError:
                log.exception("post render source-media retirement failed job=%s", row["id"])
                continue
            if attempt_dir.exists():
                log.error("post render source-media retirement failed job=%s directory remains", row["id"])
                continue
            with self._db() as db:
                db.execute(
                    "UPDATE jobs SET retired_at_ms=? WHERE id=? AND retired_at_ms IS NULL",
                    (self.clock_ms(), row["id"]),
                )
                db.execute("UPDATE attempts SET state='retired' WHERE job_id=?", (row["id"],))
            removed += 1
        return removed

    def _maybe_age_out(self, *, force: bool = False) -> dict | None:
        """One age-out pass when due (or forced); tightens itself under volume pressure."""
        now = self.clock_ms()
        due = self._next_age_out_ms
        if force:  # a refused claim may pull the next pass forward, at most once per floor interval
            due = min(due, self._last_age_out_ms + AGE_OUT_INTERVAL_MS["floor"])
        if now < due or not self._age_out_lock.acquire(blocking=False):
            return None
        try:
            self._last_age_out_ms = now
            pressure = self._volume_pressure()
            summary = {"pressure": pressure, "failed_media_dirs": 0}
            if pressure == "floor":
                # Safest class first: failed attempt bytes are diagnostic only.
                summary["failed_media_dirs"] = self._gc_failed_attempt_media(retention_ms=0)
            summary.update(self._age_out_delivered(pressure))
            if pressure != "normal":
                log.warning("post render age-out acted on volume pressure=%s retired=%d bytes_freed=%d "
                            "failed_media_dirs=%d", pressure, summary["retired"], summary["bytes_freed"],
                            summary["failed_media_dirs"])
            self._next_age_out_ms = self.clock_ms() + AGE_OUT_INTERVAL_MS[pressure]
            return summary
        finally:
            self._age_out_lock.release()

    def _volume_pressure(self) -> str:
        """Log used/free on every pass and classify the volume. Unknown usage changes nothing."""
        try:
            usage = shutil.disk_usage(self.root)
        except OSError:
            log.error("post render volume usage unavailable root=%s; age-out keeps normal windows", self.root)
            return "normal"
        floor = render_claim_floor_bytes(self.worker_count)
        pressure = volume_pressure(usage.free, usage.total, floor)
        log.info("post render volume used_bytes=%d free_bytes=%d total_bytes=%d floor_bytes=%d pressure=%s",
                 usage.used, usage.free, usage.total, floor, pressure)
        return pressure

    def _age_out_delivered(self, pressure: str = "normal") -> dict:
        """Retire succeeded media the Control Plane confirms is admitted to R2 (bounded per run)."""
        started = self.clock_ms()
        cutoff = started - DELIVERED_RETIRE_AFTER_MS[pressure]
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM jobs WHERE state='succeeded' AND retired_at_ms IS NULL AND updated_at_ms<=? "
                "AND (planned_at_ms IS NULL OR planned_at_ms<=?) "
                "AND (age_out_checked_at_ms IS NULL OR age_out_checked_at_ms<=?) "
                "ORDER BY COALESCE(age_out_checked_at_ms,0), updated_at_ms LIMIT ?",
                (cutoff, cutoff, started - AGE_OUT_RECHECK_MS[pressure], AGE_OUT_BATCH),
            ).fetchall()
        summary = {"retired": 0, "unconfirmed": 0, "failed": 0, "bytes_freed": 0}
        for row in rows:
            if self.clock_ms() - started > AGE_OUT_TIME_BUDGET_MS:
                break
            try:
                authority = self._verify_output(row)
                # Another caption may share these clean bytes. Only this job's
                # acknowledgement proves both members of its pair were admitted.
                confirmed = (row["acknowledged_at_ms"] is not None if "burned_fallback" in authority
                             else self.confirm_final(authority["final_sha256"], authority["final_byte_length"]))
                if confirmed is not True:
                    summary["unconfirmed"] += 1
                    with self._db() as db:
                        db.execute("UPDATE jobs SET age_out_checked_at_ms=? WHERE id=?", (self.clock_ms(), row["id"]))
                    continue
                size = _tree_bytes(self.root / "attempts" / row["id"])
                if self._retire_row(row, authority=authority, allow_shared_final=True):
                    summary["retired"] += 1
                    summary["bytes_freed"] += size
                else:
                    summary["failed"] += 1
            except (OSError, ValueError, TypeError):
                summary["failed"] += 1
                log.exception("post render age-out failed job=%s", row["id"])
        if rows:
            log.info("post render age-out pressure=%s retired=%d unconfirmed=%d failed=%d bytes_freed=%d "
                     "candidates=%d", pressure, summary["retired"], summary["unconfirmed"], summary["failed"],
                     summary["bytes_freed"], len(rows))
        return summary

    def _gc_failed_attempt_media(self, *, retention_ms: int = FAILED_MEDIA_RETENTION_MS) -> int:
        cutoff = self.clock_ms() - retention_ms
        removed = 0
        with self._db() as db:
            rows = db.execute(
                "SELECT id,job_id FROM attempts WHERE state IN ('failed','interrupted') "
                "AND ended_at_ms IS NOT NULL AND ended_at_ms<=?",
                (cutoff,),
            ).fetchall()
        for row in rows:
            attempt_dir = self.root / "attempts" / row["job_id"] / row["id"]
            if not attempt_dir.exists():
                continue
            try:
                shutil.rmtree(attempt_dir)
            except FileNotFoundError:
                pass
            except OSError:
                log.exception(
                    "post render failed-attempt cleanup failed job=%s attempt=%s",
                    row["job_id"], row["id"],
                )
                continue
            if attempt_dir.exists():
                log.error(
                    "post render failed-attempt cleanup failed job=%s attempt=%s directory remains",
                    row["job_id"], row["id"],
                )
                continue
            removed += 1
            try:
                attempt_dir.parent.rmdir()
            except OSError:
                pass
        return removed

    def _gc_auxiliary_history(self) -> bool:
        cutoff = self.clock_ms() - AUXILIARY_HISTORY_RETENTION_MS
        with self._db() as db:
            rows = db.execute(
                "SELECT id,job_id FROM attempts WHERE state IN ('failed','interrupted','retired') "
                "AND ended_at_ms IS NOT NULL AND ended_at_ms<=?",
                (cutoff,),
            ).fetchall()
            removable = [
                row["id"] for row in rows
                if not (self.root / "attempts" / row["job_id"] / row["id"]).exists()
            ]
            removed = 0
            for attempt_id in removable:
                removed += db.execute("DELETE FROM attempts WHERE id=?", (attempt_id,)).rowcount
            removed += db.execute(
                "DELETE FROM provenance_updates WHERE updated_at_ms<=?", (cutoff,)
            ).rowcount
        return bool(removed)

    def _checkpoint_wal(self) -> None:
        try:
            db = sqlite3.connect(self.root / "jobs.sqlite", timeout=5, isolation_level=None)
            try:
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                db.close()
        except sqlite3.Error:
            log.exception("post render SQLite WAL checkpoint failed")

    def _free_bytes(self) -> int | None:
        try:
            return shutil.disk_usage(self.root).free
        except OSError:
            log.exception("post render capacity check failed reason=post_render_free_space_unavailable")
            return None

    def _has_workspace_capacity(self, *, job_id: str | None = None) -> bool:
        free = self._free_bytes()
        if free is None:
            return False
        required = render_claim_floor_bytes(self.worker_count)
        if free < required:
            # Act before refusing: one bounded emergency pass, then look again.
            if self._maybe_age_out(force=True) is not None:
                free = self._free_bytes()
                if free is not None and free >= required:
                    return True
                free = free if free is not None else 0
            log.warning(
                "post render claim deferred reason=post_render_workspace_capacity_insufficient "
                "job=%s free_bytes=%d required_bytes=%d workers=%d",
                job_id, free, required, self.worker_count,
            )
            return False
        return True

    def _finish(self, row, authority: dict):
        output = self._output(row)
        artifact_directories = [output]
        if "burned_fallback" in authority:
            artifact_directories.insert(0, output / "burned")
        for directory in artifact_directories:
            for path in directory.iterdir():
                if path.is_file():
                    with path.open("rb") as file:
                        os.fsync(file.fileno())
        for directory in (*artifact_directories, output.parent, output.parent.parent, self.root / "attempts", self.root):
            descriptor = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        now = self.clock_ms()
        values = self._authority_values(authority)
        try:
            with self._db() as db:
                db.execute("BEGIN IMMEDIATE")
                stored_primary = self._reserve_output_identity(db, row, authority)
                changed = db.execute(
                    "UPDATE jobs SET state='succeeded',receipt_sha256=?,final_sha256=?,"
                    "qa_frame_sha256=?,final_byte_length=?,output_authority_json=?,updated_at_ms=?,"
                    "error_code=NULL WHERE id=? AND attempt_id=? AND state='running'",
                    (values[0], stored_primary, *values[2:], now, row["id"], row["attempt_id"]),
                ).rowcount
                if changed != 1:
                    raise RenderJobError("attempt_fenced")
                db.execute("UPDATE attempts SET state='succeeded',ended_at_ms=? WHERE id=?", (now, row["attempt_id"]))
        except sqlite3.IntegrityError as error:
            raise RenderJobError("duplicate_output") from error

    def readmit_pool_jobs(self) -> int:
        """Re-decide jobs parked as regeneration_needed / source_treatment_provenance_missing
        under the pool authority as it is NOW (the page list or a stored Worker
        attestation). enqueue() decides once; a repeat of the same key returns the
        stored row, so without this sweep a job parked one minute before its page
        was listed stayed parked for good (Miles of Memories 11-27 -> 12-03: the
        Worker kept the same key, polled four times, failed the slot by name, and
        swapped to a new clip that was refused the same way). The gate is applied
        again in full: a page that is neither listed nor attested stays parked, and
        a job owned by a source repair is never touched.

        Runs on every run_one tick, so it stays cheap: the parked rows come off
        the jobs_parked_provenance index, a job whose planned posting time has
        already passed is left alone (its slot was re-planned; nothing would
        collect the render), and the stored submission is only parsed for a
        candidate whose page is listed or whose stored body carries a Worker
        attestation. The page list itself is read once per process
        (pool_supplied_pages.load_pool_supplied_page_ids), and a list change ships
        as a deploy that restarts the Lab, so the sweep sees it on the next tick."""
        readmitted = 0
        with self._db() as db:
            now = self.clock_ms()
            rows = db.execute(
                "SELECT *, json_extract(submission_json, '$.request.page_id') AS parked_page_id, "
                "json_extract(submission_json, '$.source_origin') IS NOT NULL AS parked_attested "
                "FROM jobs WHERE state='regeneration_needed' AND error_code='source_treatment_provenance_missing' "
                "AND (planned_at_ms IS NULL OR planned_at_ms >= ?) "
                "ORDER BY CASE WHEN planned_at_ms IS NULL THEN 1 ELSE 0 END, planned_at_ms, created_at_ms",
                (now,)).fetchall()
            for row in rows:
                if not (row["parked_attested"] or (isinstance(row["parked_page_id"], str) and is_pool_supplied(row["parked_page_id"]))):
                    continue
                if slot_source.pending_command(row) is not None or slot_source.completed_envelope(row) is not None:
                    continue
                try:
                    submission = RenderJobSubmission.model_validate_json(row["submission_json"])
                except ValueError:
                    continue
                if not pool_supplied_submission(submission):
                    continue
                changed = db.execute(
                    "UPDATE jobs SET state='queued',available_at_ms=?,updated_at_ms=?,error_code=NULL "
                    "WHERE id=? AND state='regeneration_needed' AND error_code='source_treatment_provenance_missing'",
                    (now, now, row["id"])).rowcount
                if changed:
                    readmitted += 1
                    log.info("post render readmitted parked pool job=%s page=%s", row["id"], submission.request.page_id)
        return readmitted

    def run_one(self) -> bool:
        self._gc()
        permit = next((lock for index in range(self.worker_count) if (lock := _locked(self.root / "locks" / f"worker-{index}.lock")) is not None), None)
        if permit is None:
            return False
        with permit:
            if not self._has_workspace_capacity():
                return False
            self.readmit_pool_jobs()
            with self._db() as db:
                # Running rows (restart recovery) stay at least as prioritized as before by
                # always sorting ahead of queued rows. Among the rest, earliest planned
                # posting time first; rows with no planned_at_ms (the slot payload carried
                # no parseable planned_at/planned_at_ms, e.g. legacy rows) sort last and
                # fall back to created_at_ms.
                rows = db.execute("""
                    SELECT * FROM jobs WHERE state IN ('queued','running') AND available_at_ms<=?
                    ORDER BY
                        CASE WHEN state = 'running' THEN 0 ELSE 1 END,
                        CASE WHEN planned_at_ms IS NULL THEN 1 ELSE 0 END,
                        planned_at_ms,
                        created_at_ms
                    LIMIT 100
                """, (self.clock_ms(),)).fetchall()
            for row in rows:
                lock = _locked(self.root / "locks" / (row["id"] + ".lock"))
                if lock is None:
                    continue
                with lock:
                    row = self._row(row["id"])
                    if row["state"] not in {"queued", "running"}:
                        continue
                    if slot_source.malformed_authority(row):
                        # A nonblank authority that is none of the typed variants
                        # must never fall through to the ordinary renderer.
                        self._fail_source_regeneration(row, "source_regeneration_authority_corrupt")
                        return True
                    command = slot_source.pending_command(row)
                    completed = slot_source.completed_envelope(row)
                    if command is not None or completed is not None:
                        # Only the source-repair lane may act on its own authority
                        # variant; the normal prepared path never treats it as a
                        # final output and never fetches a prepared source grant.
                        if row["state"] == "running" and completed is not None                                 and self._resume_source_regeneration(row):
                            return True
                        if command is not None:
                            self._execute_source_regeneration(row, command)
                        else:
                            self._fail_source_regeneration(row, "source_regeneration_command_missing")
                        return True
                    if row["state"] == "running":
                        try:
                            self._finish(row, self._verify_output(row))
                            return True
                        except (OSError, ValueError, TypeError):
                            pass
                    self._execute(row)
                    return True
        return False

    def crop_image(self, client_id: str, page_id: str) -> Path:
        # This route has a server-owned tenant/page map, never a caller-selected path.
        if client_id != GOOD_BOY_CLIENT_ID or page_id not in EDITABLE_CROP_PAGES:
            raise RenderJobError("artifact_not_found")
        image = self.root / "crop-images-v2" / f"{page_id}.jpg"
        if image.is_symlink() or not image.is_file() or not 0 < image.stat().st_size <= 60_000:
            raise RenderJobError("artifact_not_found")
        return image

    def save_crop_image(self, source: Path, request: PostRenderRequest, *, accepted_order: int):
        """One recent verified source frame per editable page, before any crop.

        The per-page lock prevents concurrent workers publishing an older source over
        a newer one. mtime stores the server-assigned SQLite insertion sequence; publication is durable.
        """
        if not good_boy_crop_enabled() or request.page_id not in EDITABLE_CROP_PAGES:
            return
        actual, _ = _file_hash(source, MAX_SOURCE_BYTES)
        if actual != request.source_sha256:
            raise PostRenderError("source_sha256_mismatch", "source hash mismatch")
        directory = self.root / "crop-images-v2"
        directory.mkdir(mode=0o700, exist_ok=True)
        image = directory / f"{request.page_id}.jpg"
        with (directory / f"{request.page_id}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                if image.exists() and image.stat().st_mtime_ns >= accepted_order:
                    return
                temporary = directory / f"{request.page_id}.tmp.jpg"
                try:
                    tools = RenderTools()
                    _run([tools.ffmpeg, "-nostdin", "-v", "error", "-xerror", "-y",
                          "-protocol_whitelist", "file,pipe", "-noautorotate", "-f", "mov", "-i", str(source),
                          "-vf", "scale=-2:720:force_original_aspect_ratio=decrease,setsar=1",
                          "-frames:v", "1", "-q:v", "4", "-update", "1", str(temporary)],
                         tools, output_file=temporary, output_limit=MAX_QA_BYTES)
                    from PIL import Image
                    with Image.open(temporary) as frame:
                        frame.load()
                        picture = frame.convert("RGB")
                    # A busy source may need lower JPEG quality to meet the small-image budget.
                    for quality in (80, 65, 50, 35, 20):
                        picture.save(temporary, format="JPEG", quality=quality, optimize=True)
                        if temporary.stat().st_size <= 60_000:
                            break
                    if temporary.stat().st_size > 60_000 or picture.height > 720:
                        raise PostRenderError("crop_image_too_large", "source still exceeds its budget")
                    os.utime(temporary, ns=(accepted_order,) * 2)
                    with temporary.open("rb") as file:
                        os.fsync(file.fileno())
                    os.replace(temporary, image)
                finally:
                    temporary.unlink(missing_ok=True)
            finally:
                try:
                    # Also flush a replay/older-writer skip: a previous process
                    # may have died after rename but before syncing the directory.
                    for parent in (directory, self.root):
                        descriptor = os.open(parent, os.O_RDONLY)
                        try:
                            os.fsync(descriptor)
                        finally:
                            os.close(descriptor)
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)

    def _execute(self, old):
        if not self._has_workspace_capacity(job_id=old["id"]):
            return
        now, attempt_id = self.clock_ms(), uuid.uuid4().hex
        with self._db() as db:
            if old["attempts"] >= MAX_ATTEMPTS:
                db.execute("UPDATE jobs SET state='failed',error_code='retry_budget_exhausted',updated_at_ms=? WHERE id=?", (now, old["id"]))
                return
            if old["state"] == "running":
                db.execute("UPDATE attempts SET state='interrupted',ended_at_ms=?,error_code='incomplete_after_restart' WHERE id=?", (now, old["attempt_id"]))
            db.execute("UPDATE jobs SET state='running',attempt_id=?,attempts=attempts+1,updated_at_ms=?,error_code=NULL,receipt_sha256=NULL WHERE id=?", (attempt_id, now, old["id"]))
            db.execute("INSERT INTO attempts(id,job_id,state,started_at_ms) VALUES(?,?,'running',?)", (attempt_id, old["id"], now))
        row = self._row(old["id"])
        attempt_root = self._output(row).parent
        attempt_root.mkdir(parents=True, exist_ok=False, mode=0o700)
        source = attempt_root / "source.mp4"
        try:
            submission = RenderJobSubmission.model_validate_json(row["submission_json"])
            request = submission.request
            if request.source_duration_repair is not None:
                # A durable repaired job is never run bare: without the capability
                # it is fenced with a typed refusal, and a timed repair is refused
                # regardless of the capability flag.
                if isinstance(request, TimedPostRenderRequest):
                    raise RenderJobError("TIMED_REPAIR_UNSUPPORTED")
                if not source_duration_repair_enabled():
                    raise RenderJobError("SOURCE_DURATION_REPAIR_UNSUPPORTED")
            self.fetcher(request, source)
            renderer_kwargs = {"clock_ms": self.clock_ms}
            if pool_supplied_submission(submission):
                # A finished pool clip (Worker-attested per asset, or a listed
                # pool page) is the one path permitted to cross the renderer's
                # no-receipt gate.
                renderer_kwargs["allow_pool_supplied_without_provenance"] = True
                if submission.source_origin is not None:
                    renderer_kwargs["source_origin"] = submission.source_origin
            if good_boy_crop_enabled() and request.page_id in EDITABLE_CROP_PAGES:
                try:
                    with self._db() as db:
                        # Legacy jobs acquire an order once; retries/restarts retain it.
                        db.execute("INSERT OR IGNORE INTO crop_image_orders(job_id) VALUES(?)", (row["id"],))
                        accepted_order = db.execute("SELECT id FROM crop_image_orders WHERE job_id=?", (row["id"],)).fetchone()[0]
                    self.save_crop_image(source, request, accepted_order=accepted_order)
                except Exception:
                    log.exception("crop source still failed page=%s", request.page_id)
            self.renderer(source, self._output(row), request, **renderer_kwargs)
            authority = self._verify_output(row)
            self._finish(row, authority)
        except Exception as error:
            code = getattr(error, "code", "render_failed")
            log.warning("post render attempt failed job=%s attempt=%s reason=%s", row["id"], attempt_id, code)
            now = self.clock_ms()
            state = "queued" if code in RETRY_CODES and row["attempts"] < MAX_ATTEMPTS else "failed"
            with self._db() as db:
                db.execute("UPDATE jobs SET state=?,error_code=?,available_at_ms=?,updated_at_ms=? WHERE id=? AND attempt_id=? AND state='running'",
                           (state, code, now + 5000 * row["attempts"], now, row["id"], attempt_id))
                db.execute("UPDATE attempts SET state='failed',error_code=?,ended_at_ms=? WHERE id=?", (code, now, attempt_id))
        finally:
            # This authenticated download is scratch, not an artifact or receipt.
            # Failed attempts must not fill the persistent render volume.
            try:
                source.unlink(missing_ok=True)
            except OSError:
                log.exception("post render source cleanup failed job=%s attempt=%s", row["id"], attempt_id)

    def workers_alive(self) -> int:
        return sum(1 for thread in self._threads if thread.is_alive())

    def queue_age_ms(self) -> int:
        with self._db() as db:
            row = db.execute(
                "SELECT MIN(created_at_ms) FROM jobs WHERE state IN ('queued','running')",
            ).fetchone()
        if row is None or row[0] is None:
            return 0
        return max(0, self.clock_ms() - row[0])

    def start(self):
        if any(thread.is_alive() for thread in self._threads):
            return
        self._stop.clear()
        def worker():
            while not self._stop.is_set():
                try:
                    worked = self.run_one()
                except Exception:
                    log.exception("post render worker iteration failed")
                    worked = False
                if not worked:
                    self._stop.wait(1)
        self._threads = [threading.Thread(target=worker, name=f"post-render-{index}", daemon=True) for index in range(self.worker_count)]
        for thread in self._threads:
            thread.start()

        # Age-out has its own thread so a sweep never delays a render claim.
        def age_out():
            while not self._stop.is_set():
                try:
                    self._maybe_age_out()
                except Exception:
                    log.exception("post render age-out iteration failed")
                self._stop.wait(30)
        self._age_out_thread = threading.Thread(target=age_out, name="post-render-age-out", daemon=True)
        self._age_out_thread.start()

    def stop(self):
        self._stop.set()
        for thread in [*self._threads, self._age_out_thread]:
            if thread is not None:
                thread.join(timeout=2)
