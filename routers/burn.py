"""
Caption burning router.
Burns overlay PNGs (from html2canvas) onto videos using FFmpeg.
All endpoints are project-scoped via `project` query param.
"""

import asyncio
import base64
import csv
import logging
import math
import os
import re
import shutil
import tempfile
import unicodedata
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from project_manager import (
    BASE_DIR,
    PROJECTS_DIR,
    get_project_burn_dir,
    get_project_clips_dir,
    get_project_video_dir,
    sanitize_project_name,
)
from services.captions import scan_project_captions, caption_facets
from services.caption_render import (
    ERROR_SCHEMA as CAPTION_RENDER_ERROR_SCHEMA,
    CaptionRenderError,
    CaptionRenderRequest,
    CaptionRenderRequestV2,
    CaptionRenderResult,
    CaptionRenderResultV2,
    picture_frame_rows,
    render_caption_overlay,
)
from services.ffmpeg import TIKTOK_ENCODE_ARGS, build_cc_filter
from services.fsutil import is_within, safe_unlink
from services.json_store import atomic_load, atomic_save
from routers.control_plane_recipes import require_control_plane_bearer

log = logging.getLogger("burn")

router = APIRouter()

FONT_DIR = BASE_DIR / "fonts"

# Limit concurrent ffmpeg burn processes to avoid resource exhaustion
_burn_semaphore = asyncio.Semaphore(4)
_BURN_TIMEOUT_SECONDS = 600


def _make_batch_id(project: str, burn_dir: Path, label: str | None = None) -> str:
    """Generate a systematic batch ID: {project}-{MMDDHHmm}-{run}.

    Example: "my-project-04011430-1", "my-project-04011430-2"
    If a label is provided, use: {label}-{MMDDHHmm}-{run}
    """
    ts = datetime.now().strftime("%m%d%H%M")
    prefix = (label or project).lower().replace(" ", "-")[:30]
    # Find next run number for this prefix+timestamp
    run = 1
    if burn_dir.exists():
        for d in burn_dir.iterdir():
            if d.is_dir() and d.name.startswith(f"{prefix}-{ts}-"):
                try:
                    existing_run = int(d.name.rsplit("-", 1)[-1])
                    run = max(run, existing_run + 1)
                except ValueError:
                    pass
    return f"{prefix}-{ts}-{run}"


def _is_safe_batch_id(batch_id: object) -> bool:
    """True when `batch_id` names one directory under the project's burn dir.

    Every route that joins a caller-supplied batch id onto the burn dir uses
    this check: '.'-prefixed ids (so no '..' or hidden dirs) and any '/', '\\'
    or NUL are refused, which keeps the target a direct child.
    """
    return (
        isinstance(batch_id, str)
        and bool(batch_id)
        and not batch_id.startswith(".")
        and not any(ch in batch_id for ch in ("/", "\\", "\x00"))
    )


def _confined_batch_dir(burn_dir: Path, batch_id: object) -> Path | None:
    """The batch directory under `burn_dir`, or None when it escapes it.

    `_is_safe_batch_id` keeps `batch_id` a single name; this also refuses a
    symlinked batch directory, whose real path lies outside the burn dir.
    """
    if not _is_safe_batch_id(batch_id):
        return None
    batch_dir = burn_dir / batch_id
    return batch_dir if is_within(batch_dir, burn_dir) else None


def _is_symlink_leaf(path: Path) -> bool:
    """True when `path` itself is a symlink (dangling or not).

    Burned files are written and archived through their leaf name, and both
    ffmpeg and ZipFile.write follow symlinks, so a leaf symlink is refused
    before any work is done.
    """
    return path.is_symlink()


def _save_batch_meta(batch_dir: Path, meta: dict) -> None:
    """Write batch metadata sidecar JSON (atomic: tmp + fsync + rename)."""
    meta_path = batch_dir / "batch_meta.json"
    atomic_save(meta_path, meta)


def _load_batch_meta(batch_dir: Path) -> dict | None:
    """Load batch metadata if it exists."""
    return atomic_load(batch_dir / "batch_meta.json", default=None)


# Characters that would end the quoted-string, start a new header parameter or
# split the header (CR/LF), plus every other C0/DEL control character.
_DISPOSITION_UNSAFE_CHARS = re.compile(r'["\\;\x00-\x1f\x7f]')

# A batch label is free-form, so bound what one Content-Disposition may carry:
# servers cap header size (h11 defaults to 16 KiB) and `filename*` percent-encodes
# up to three bytes per character.
_DISPOSITION_MAX_STEM_CHARS = 120


def _fold_ascii(text: str) -> str:
    """Fold `text` to printable ASCII with no header-breaking characters.

    Quotes, backslashes, semicolons and control characters are dropped, every
    non-ASCII character is decomposed away where it can be (`é` becomes `e`) and
    otherwise dropped, whitespace is collapsed, and leading/trailing dots and
    spaces go so the result can neither grow a path segment nor break out of the
    quoted string.
    """
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    folded = _DISPOSITION_UNSAFE_CHARS.sub("", folded)
    folded = " ".join(folded.split())
    return folded.strip(". ")


def _ascii_attachment_name(name: str, fallback_stem: str) -> str:
    """Fold a batch label into a plain ASCII filename usable in a quoted string.

    Starlette encodes header values as latin-1 when it builds a response, so a
    label carrying a curly apostrophe, em-dash or emoji would raise
    UnicodeEncodeError and fail the download. The ASCII form is the always-safe
    `filename=` parameter; a label with nothing left to keep falls back to the
    (already validated) batch id.
    """
    folded = _fold_ascii(name) or _fold_ascii(fallback_stem) or "batch"
    return f"{folded}.zip"


def _attachment_content_disposition(stem: str, fallback_stem: str) -> str:
    """Build an attachment Content-Disposition for `{stem}.zip`, latin-1 safe.

    A plain ASCII stem keeps its exact `filename="{stem}.zip"` form. Anything
    else also carries the RFC 5987 `filename*` value, percent-encoded UTF-8, so
    the browser still shows the operator's label (quotes and newlines arrive
    encoded, never as raw header bytes).
    """
    stem = stem[:_DISPOSITION_MAX_STEM_CHARS]
    filename = f"{stem}.zip"
    ascii_name = _ascii_attachment_name(stem, fallback_stem)
    header = f'attachment; filename="{ascii_name}"'
    if ascii_name != filename:
        header += "; filename*=UTF-8''" + quote(filename, safe="")
    return header


# ── Helpers ──────────────────────────────────────────────────────────


def _extract_job_id(filename: str) -> str | None:
    """Extract the job_id prefix from a generated video filename.

    Filenames follow the pattern: {job_id}_{index}.mp4 or {job_id}_{index}_crop{n}.mp4
    where job_id can be:
    - Legacy hex string (8-12 chars): "a1b2c3d4_0.mp4"
    - New readable format: "grok-stars-and-gal-04011430-a1b2_0.mp4"
    """
    import re
    # New format: everything before the last _N or _N_cropN
    m = re.match(r"^(.+?)_\d+(?:_crop\d+)?\.mp4$", filename)
    return m.group(1) if m else None


def _scan_project_videos(project: str) -> list[dict]:
    """Recursively find all mp4 files under projects/{name}/videos/ and clips/.

    Excludes original source videos when multi-crop variants (_crop0, _crop1, …)
    exist in the same directory, so triptych/dual burns only pick up the crops.

    Groups videos by job run: if a directory contains files from multiple jobs,
    each job gets its own virtual sub-folder so runs aren't merged in the burn UI.
    """
    videos = []
    video_dir = get_project_video_dir(project)
    if video_dir.exists():
        all_mp4s = sorted(video_dir.rglob("*.mp4"))
        # Build a set of stems that have crop variants so we can skip the source
        crop_sources: set[Path] = set()
        for mp4 in all_mp4s:
            if "_crop" in mp4.stem:
                # e.g. "abc_0_crop1" → source stem is "abc_0"
                base_stem = mp4.stem.rsplit("_crop", 1)[0]
                crop_sources.add(mp4.parent / f"{base_stem}.mp4")

        # Group files by directory to detect multi-job folders
        from collections import defaultdict
        dir_jobs: dict[Path, dict[str, list[Path]]] = defaultdict(lambda: defaultdict(list))
        kept_mp4s = [mp4 for mp4 in all_mp4s if mp4 not in crop_sources]
        for mp4 in kept_mp4s:
            job_id = _extract_job_id(mp4.name)
            dir_jobs[mp4.parent][job_id or "unknown"].append(mp4)

        for parent_dir, jobs_in_dir in dir_jobs.items():
            # If only one job in the directory, use the normal folder path
            # If multiple jobs, append /run_{job_id} to split them
            multi_job = len(jobs_in_dir) > 1
            for job_id, mp4s in jobs_in_dir.items():
                for mp4 in mp4s:
                    rel = mp4.relative_to(video_dir)
                    base_folder = str(rel.parent) if len(rel.parts) > 1 else ""
                    if multi_job and job_id != "unknown":
                        folder = f"{base_folder}/run_{job_id}" if base_folder else f"run_{job_id}"
                    else:
                        folder = base_folder
                    videos.append(
                        {
                            "path": str(rel),
                            "name": mp4.name,
                            "folder": folder,
                            "created": int(mp4.stat().st_mtime),
                        }
                    )

    # Also include clips — prefixed with "clips/" so the burn resolver can find them
    clips_dir = get_project_clips_dir(project)
    if clips_dir.exists():
        for mp4 in sorted(clips_dir.rglob("clip_*.mp4")):
            rel = mp4.relative_to(clips_dir)
            # path = "clips/{job_id}/clip_001.mp4", folder = "clips/{job_id}"
            prefixed = Path("clips") / rel
            videos.append(
                {
                    "path": str(prefixed),
                    "name": mp4.name,
                    "folder": str(prefixed.parent),
                    "created": int(mp4.stat().st_mtime),
                }
            )

    return videos


# Caption loading delegated to services.captions (load_captions, scan_project_captions)


def _list_fonts() -> list[dict]:
    """List available TikTokSans fonts (only Bold/ExtraBold, no Italic)."""
    fonts = []
    if not FONT_DIR.exists():
        return fonts
    for f in sorted(FONT_DIR.glob("TikTokSans*.ttf")):
        if "Italic" in f.name:
            continue
        name = (
            f.stem.replace("TikTokSans", "TikTok Sans ")
            .replace("16pt-", "")
            .replace("12pt-", "")
            .replace("36pt-", "")
        )
        fonts.append({"file": f.name, "name": name.strip()})
    return fonts


# ── Shared FFmpeg colour pipeline ─────────────────────────────────────


def _build_filter_complex(color_correction: dict | None = None) -> str:
    """Build the overlay graph with the shared CSS-equivalent colour path."""
    chain = build_cc_filter(color_correction, scale="1080:1920")
    return (
        f"[0:v]{chain}[corrected];"
        "[1:v]scale=1080:1920:flags=lanczos[ovr];"
        "[corrected][ovr]overlay=0:0"
    )

def _build_color_only_filter(color_correction: dict | None) -> str:
    """Build a -vf filter string for color correction only (no overlay input).

    Thin wrapper around services.ffmpeg.build_cc_filter that keeps burn's
    1080×1920 TikTok scale as the default. See services/ffmpeg.py for the
    full color-matrix implementation.
    """
    return build_cc_filter(color_correction, scale="1080:1920")


async def _burn_video(
    video_path: str,
    overlay_png_b64: str | None,
    output_path: str,
    color_correction: dict | None = None,
) -> str:
    """Burn overlay onto video using a browser-rendered PNG + ffmpeg color correction.

    overlay_png_b64: base64-encoded PNG from browser canvas (text overlay at full video res).
                     If None/empty, only color correction is applied.
    """
    overlay_path = None

    try:
        # Write browser-rendered overlay PNG to temp file
        if overlay_png_b64:
            # Strip data URL prefix if present (e.g. "data:image/png;base64,...")
            if "," in overlay_png_b64:
                overlay_png_b64 = overlay_png_b64.split(",", 1)[1]
            # Guard against OOM from oversized payloads (50MB base64 ≈ 37.5MB decoded)
            if len(overlay_png_b64) > 50_000_000:
                raise ValueError("Overlay PNG too large (>50MB base64). Reduce overlay resolution.")
            png_bytes = base64.b64decode(overlay_png_b64)
            fd, overlay_path = tempfile.mkstemp(suffix=".png")
            os.write(fd, png_bytes)
            os.close(fd)

        # Fail fast with a clear message if ffmpeg isn't installed, rather than
        # letting create_subprocess_exec raise a cryptic FileNotFoundError.
        if shutil.which("ffmpeg") is None:
            raise RuntimeError("ffmpeg not available on PATH; cannot burn video")

        filter_complex = _build_filter_complex(color_correction)

        if overlay_path:
            # Have overlay — use it
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                video_path,
                "-i",
                overlay_path,
                "-filter_complex",
                filter_complex,
                *TIKTOK_ENCODE_ARGS,
                output_path,
            ]
        else:
            # No overlay — just apply color correction to the video directly
            cc_filter = _build_color_only_filter(color_correction)
            cmd = [
                "ffmpeg",
                "-y",
                "-i",
                video_path,
                "-vf",
                cc_filter,
                *TIKTOK_ENCODE_ARGS,
                output_path,
            ]

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=_BURN_TIMEOUT_SECONDS
            )
        except (asyncio.TimeoutError, asyncio.CancelledError):
            # Reap this child before releasing the burn permit or removing files.
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.communicate()
            raise

        if proc.returncode != 0:
            raise RuntimeError(stderr.decode()[-2000:])

        return output_path

    finally:
        if overlay_path:
            safe_unlink(overlay_path)


# ── API Routes ───────────────────────────────────────────────────────


@router.get("/videos")
async def list_videos(project: str = Query(..., description="Project name")):
    """List all videos in project's videos/ directory, grouped by folder."""
    try:
        return {"videos": _scan_project_videos(project)}
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


@router.get("/captions")
async def list_captions(project: str = Query(..., description="Project name")):
    """List caption CSVs plus facets (creators / sounds / moods) for filtering."""
    try:
        sources = scan_project_captions(project)
        return {"sources": sources, "facets": caption_facets(sources)}
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)


_TOS_CSV_FIELDS = (
    "video_id",
    "video_url",
    "caption",
    "creator",
    "sound_id",
    "song",
    "views",
)


class _TosFetchError(Exception):
    """Raised when fetching or decoding TOS captions from Supabase fails."""


def _coerce_views(raw) -> int:
    """Coerce a raw Supabase views value to an integer without raising."""
    if raw is None or isinstance(raw, bool):
        return 0
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        return int(raw) if math.isfinite(raw) else 0
    if isinstance(raw, str):
        text = raw.strip().replace(",", "")
        if not text:
            return 0
        try:
            return int(text)
        except ValueError:
            try:
                value = float(text)
            except ValueError:
                return 0
            return int(value) if math.isfinite(value) else 0
    return 0


def _sanitize_remote_error(err: Exception, secret: str = "") -> str:
    """Strip credentials, tokens, and URL queries/fragments from remote error text."""
    text = str(err)
    if secret:
        text = text.replace(secret, "[redacted]")
    text = re.sub(r"(https?://)[^/\s@]+@", r"\1[redacted]@", text, flags=re.IGNORECASE)
    text = re.sub(r"(https?://[^\s?#]+)[?#][^\s\"'<>]*", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(Bearer|Basic)\s+\S+", r"\1 [redacted]", text, flags=re.IGNORECASE)
    text = re.sub(
        r"(?i)\b([a-z0-9_]*_?key|token|secret|password|signature|cookie)\s*([=:])\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;&]+)",
        r"\1\2[redacted]",
        text,
    )
    text = re.sub(r"[A-Za-z0-9_+/=-]{32,}", "[redacted]", text)
    if len(text) > 240:
        text = text[:240] + "..."
    return text


def _write_csv_atomic(dest: Path, fieldnames: tuple[str, ...], rows: list[dict]) -> None:
    """Write a CSV file atomically via a same-directory temp file + os.replace."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{dest.stem}-",
        suffix=".csv.tmp",
        dir=dest.parent,
    )
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            fd = -1
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, dest)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        safe_unlink(tmp_path)
        raise


def _fetch_and_write_tos_captions(url: str, key: str, caption_dir: Path) -> dict:
    """Blocking fetch from Supabase and atomic CSV writes (run off event loop)."""
    import requests as _requests

    try:
        r = _requests.get(
            f"{url}/rest/v1/tos_captions",
            headers={"apikey": key, "Authorization": f"Bearer {key}"},
            params={
                "select": "text_raw,username,video_url,views,sound_id,song_title,campaign_slug",
                "order": "views.desc",
            },
            timeout=60,
        )
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, list):
            raise ValueError("unexpected Supabase response payload")
        rows = [
            x
            for x in payload
            if isinstance(x, dict) and str(x.get("text_raw") or "").strip()
        ]
    except Exception as e:
        raise _TosFetchError(_sanitize_remote_error(e, secret=key)) from e

    def _slug(s: object) -> str:
        return re.sub(r"[^a-z0-9]+", "-", str(s or "").lower()).strip("-") or "tos"

    def _vid(u: object) -> str:
        m = re.search(r"/video/(\d+)", str(u or ""))
        return m.group(1) if m else ""

    groups: dict[str, list[dict]] = {}
    for row in rows:
        label = str(row.get("campaign_slug") or row.get("sound_id") or "tos")
        groups.setdefault(label, []).append(row)

    prepared: list[tuple[Path, str, str, list[dict]]] = []
    for label, grp in groups.items():
        grp.sort(key=lambda x: _coerce_views(x.get("views")), reverse=True)
        source_name = f"tos-{_slug(label)}"
        csv_rows = [
            {
                "video_id": _vid(row.get("video_url")),
                "video_url": str(row.get("video_url") or ""),
                "caption": str(row.get("text_raw") or "").strip(),
                "creator": str(row.get("username") or "").lstrip("@"),
                "sound_id": str(row.get("sound_id") or ""),
                "song": str(row.get("song_title") or ""),
                "views": _coerce_views(row.get("views")),
            }
            for row in grp
        ]
        song = str(grp[0].get("song_title") or label)
        prepared.append((caption_dir / source_name / "captions.csv", source_name, song, csv_rows))

    written = []
    for dest, source_name, song, csv_rows in prepared:
        _write_csv_atomic(dest, _TOS_CSV_FIELDS, csv_rows)
        written.append({"source": source_name, "song": song, "count": len(csv_rows)})
    return {"imported": len(written), "total_captions": len(rows), "sources": written}


@router.post("/import-tos")
async def import_tos_captions(
    project: str = Query(..., description="Project name"),
    authorization: str | None = Header(default=None),
):
    """Pull Slingshot TOS captions from Supabase into this project's caption bank.

    Writes one source CSV per song under captions/tos-<slug>/ so the burn UI
    (and search) can use them. Works on the deployed volume — needs SUPABASE_URL
    and a server-held SUPABASE_SERVICE_KEY env var.
    """
    if not (os.environ.get("CONTROL_PLANE_TOKEN") or "").strip():
        raise HTTPException(503, "Content Lab control-plane credential is not configured")
    require_control_plane_bearer(authorization)

    try:
        sanitize_project_name(project)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    url = (os.getenv("SUPABASE_URL") or "").rstrip("/")
    key = (os.getenv("SUPABASE_SERVICE_KEY") or "").strip()
    if not (url and key):
        return JSONResponse(
            {"error": "SUPABASE_URL / SUPABASE_SERVICE_KEY not configured"},
            status_code=503,
        )

    from project_manager import get_project_caption_dir

    try:
        caption_dir = get_project_caption_dir(project)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    try:
        return await run_in_threadpool(_fetch_and_write_tos_captions, url, key, caption_dir)
    except _TosFetchError as e:
        return JSONResponse({"error": f"supabase fetch failed: {e}"}, status_code=502)


@router.get("/fonts")
async def list_fonts():
    """List available fonts from fonts/ directory."""
    return {"fonts": _list_fonts()}


@router.post(
    "/caption-render/v1",
    response_model=CaptionRenderResult,
    response_model_exclude_none=True,
)
async def caption_render_v1(request: CaptionRenderRequest):
    """Render the exact Dossier caption text/style into a 1080x1920 PNG.

    The result is immediately consumable by the existing burn compositor via
    its ``overlayPng`` field. Unknown fields, unavailable fonts, clipped text,
    and incomplete styles fail closed before any video bytes are touched.
    """

    try:
        result = render_caption_overlay(request, font_dir=FONT_DIR)
        if result.plan.fitted_font_size_px is not None:
            raise CaptionRenderError(
                "CAPTION_FIT_REQUIRES_V2",
                "frame-aware caption fitting requires caption-render/v2",
            )
        return result
    except CaptionRenderError as error:
        return JSONResponse(
            {
                "schema": CAPTION_RENDER_ERROR_SCHEMA,
                "error": error.code,
                "message": error.message,
            },
            status_code=422,
        )


@router.post(
    "/caption-render/v2",
    response_model=CaptionRenderResultV2,
    response_model_exclude_none=True,
)
async def caption_render_v2(request: CaptionRenderRequestV2):
    """Render against the required, explicit viewer-visible picture frame."""
    try:
        return render_caption_overlay(
            request,
            font_dir=FONT_DIR,
            fit_rows=picture_frame_rows(request.picture_frame),
        )
    except CaptionRenderError as error:
        return JSONResponse(
            {
                "schema": CAPTION_RENDER_ERROR_SCHEMA,
                "error": error.code,
                "message": error.message,
            },
            status_code=422,
        )


# ── Background burn job tracking ────────────────────────────────────
# Stores per-batch item status so the frontend can poll progress.
# Each batch_id → {index: {"status": "queued"|"burning"|"done"|"error", ...}}
_burn_jobs: dict[str, dict[int, dict]] = {}


async def _burn_background(
    batch_id: str,
    idx: int,
    video_abs: str,
    overlay_b64: str | None,
    mp4_path: str,
    color_correction: dict | None,
    video_rel: str,
) -> None:
    """Run a single burn in the background, updating _burn_jobs status."""
    _burn_jobs.setdefault(batch_id, {})[idx] = {"status": "burning"}
    tmp_path = None
    try:
        # Staging files never match the batch/ZIP burned_*.mp4 glob.
        fd, tmp_path = tempfile.mkstemp(
            prefix=".burn-", suffix=".mp4", dir=Path(mp4_path).parent
        )
        os.close(fd)
        if overlay_b64 or color_correction:
            async with _burn_semaphore:
                await _burn_video(video_abs, overlay_b64, tmp_path, color_correction)
        else:
            copy_task = asyncio.create_task(
                asyncio.to_thread(shutil.copy2, video_abs, tmp_path)
            )
            try:
                await asyncio.shield(copy_task)
            except asyncio.CancelledError:
                # A thread cannot be cancelled: settle it before unlinking staging.
                try:
                    await copy_task
                except Exception:
                    pass
                raise
        os.replace(tmp_path, mp4_path)

        out_file = f"{batch_id}/burned_{idx:03d}.mp4"
        log.info("burn OK #%d -> %s", idx, out_file)
        _burn_jobs[batch_id][idx] = {
            "status": "done",
            "index": idx,
            "ok": True,
            "file": out_file,
        }
    except (Exception, asyncio.CancelledError) as e:
        safe_unlink(mp4_path)
        # Do not expose provider stderr or filesystem paths/credentials.
        error = f"Burn failed ({type(e).__name__})"
        log.error("burn FAIL #%d: %s", idx, error)
        _burn_jobs[batch_id][idx] = {
            "status": "error",
            "index": idx,
            "ok": False,
            "error": error,
        }
        if isinstance(e, asyncio.CancelledError):
            raise
    finally:
        if tmp_path:
            safe_unlink(tmp_path)


@router.post("/overlay")
async def burn_overlay(request: Request):
    """Accept a burn request and process it in the background.

    Returns immediately with {"index": N, "ok": true, "status": "queued"}.
    Frontend polls GET /batch-status/{batch_id} for progress.
    This avoids Railway's ~30s proxy timeout on long ffmpeg operations.
    """
    body = await request.json()

    project = body.get("project")
    if not project:
        return JSONResponse({"error": "project is required"}, status_code=400)

    batch_id = body.get("batchId") or body.get("batch_id", "")
    idx = int(body["index"])
    video_rel = body["videoPath"]
    overlay_b64 = body.get("overlayPng")
    color_correction = body.get("colorCorrection")

    log.info("overlay #%d project=%s batch=%s video=%s overlay=%s cc=%s", idx, project, batch_id, video_rel, 'yes' if overlay_b64 else 'no', 'yes' if color_correction else 'no')

    # batch_id names one directory under the burn dir; the output is written there.
    if not _is_safe_batch_id(batch_id):
        return JSONResponse({"index": idx, "ok": False, "error": "Invalid batch id"}, status_code=400)

    try:
        burn_dir = get_project_burn_dir(project)

        if video_rel.startswith("clips/"):
            project_dir = PROJECTS_DIR / sanitize_project_name(project)
            video_abs = str(project_dir / video_rel)
        else:
            video_dir = get_project_video_dir(project)
            video_abs = str(video_dir / video_rel)

        # Real-path containment, not a string prefix: project `p` is a string
        # prefix of `projects/page_roster.json`, `c` of `projects/cookies.txt`.
        project_root = PROJECTS_DIR / sanitize_project_name(project)
        if not is_within(video_abs, project_root):
            log.error("burn #%d: path traversal blocked: %s", idx, video_rel)
            return JSONResponse({"index": idx, "ok": False, "error": "Invalid path"}, status_code=400)

        if not Path(video_abs).exists():
            log.error("burn #%d: video not found: %s", idx, video_abs)
            return JSONResponse({"index": idx, "ok": False, "error": f"Video not found: {video_rel}"}, status_code=404)

        # A symlinked batch directory is followed by mkdir and ffmpeg -y, so
        # the resolved directory must stay inside this project's burn dir.
        batch_dir = _confined_batch_dir(burn_dir, batch_id)
        if batch_dir is None:
            log.error("burn #%d: batch dir escapes burn dir: %s", idx, batch_id)
            return JSONResponse({"index": idx, "ok": False, "error": "Invalid batch id"}, status_code=400)
        mp4_leaf = batch_dir / f"burned_{idx:03d}.mp4"
        if _is_symlink_leaf(mp4_leaf):
            log.error("burn #%d: symlinked output refused: %s", idx, mp4_leaf)
            return JSONResponse({"index": idx, "ok": False, "error": "Invalid output path"}, status_code=400)

        burn_dir.mkdir(parents=True, exist_ok=True)
        batch_dir.mkdir(exist_ok=True)
        mp4_path = str(mp4_leaf)

        # Track as queued and fire background task
        _burn_jobs.setdefault(batch_id, {})[idx] = {"status": "queued"}
        asyncio.create_task(
            _burn_background(batch_id, idx, video_abs, overlay_b64, mp4_path, color_correction, video_rel)
        )

        return {"index": idx, "ok": True, "status": "queued"}

    except ValueError as e:
        log.error("burn #%d ValueError: %s", idx, e)
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        log.error("burn FAIL #%d: %s", idx, e, exc_info=True)
        return JSONResponse(
            {"index": idx, "ok": False, "error": str(e)[:2000]},
            status_code=500,
        )


@router.get("/batch-status/{batch_id}")
async def batch_status(batch_id: str):
    """Poll endpoint for burn batch progress.

    Returns the status of all items in a batch. Each item has:
      - status: "queued" | "burning" | "done" | "error"
      - index, ok, file (when done)
      - error (when error)
    """
    items = _burn_jobs.get(batch_id, {})
    return {
        "batchId": batch_id,
        "items": items,
        "total": len(items),
        "done": sum(1 for v in items.values() if v.get("status") in ("done", "error")),
        "ok": sum(1 for v in items.values() if v.get("ok")),
        "failed": sum(1 for v in items.values() if v.get("status") == "error"),
    }


@router.get("/batches")
async def list_batches(project: str = Query(..., description="Project name")):
    """List all past burn batches with file counts and timestamps."""
    try:
        burn_dir = get_project_burn_dir(project)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    batches = []
    if not burn_dir.exists():
        return {"batches": batches}

    for d in sorted(burn_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not d.is_dir():
            continue
        mp4s = list(d.glob("burned_*.mp4"))
        if not mp4s:
            continue
        meta = _load_batch_meta(d)
        batches.append(
            {
                "id": d.name,
                "label": meta.get("label") if meta else None,
                "count": len(mp4s),
                "created": int(d.stat().st_mtime),
            }
        )
    return {"batches": batches}


@router.patch("/batches/{batch_id}/rename")
async def rename_batch(
    batch_id: str,
    body: dict,
    project: str = Query(..., description="Project name"),
):
    """Rename a burn batch by updating its metadata label."""
    if not _is_safe_batch_id(batch_id):
        return JSONResponse({"error": "Invalid batch id"}, status_code=400)
    new_label = (body.get("label") or "").strip()
    if not new_label:
        return JSONResponse({"error": "Label is required"}, status_code=400)
    try:
        burn_dir = get_project_burn_dir(project)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    batch_dir = burn_dir / batch_id
    if not batch_dir.exists():
        return JSONResponse({"error": "Batch not found"}, status_code=404)

    meta = _load_batch_meta(batch_dir) or {"batch_id": batch_id, "project": project}
    meta["label"] = new_label
    _save_batch_meta(batch_dir, meta)
    return {"ok": True, "label": new_label}


def _sanitize_folder_leaf(name: str) -> str:
    """Sanitize a folder leaf name for filesystem safety.

    Mirrors sanitize_project_name's ruleset: lowercase, replace spaces with
    hyphens, strip everything except [a-z0-9_-], cap at 100 chars, reject empty.
    Blocks path traversal characters up front.
    """
    if not isinstance(name, str) or not name.strip():
        raise ValueError("New folder name must be a non-empty string")

    raw = name.strip()
    if ".." in raw or "/" in raw or "\\" in raw:
        raise ValueError("New folder name cannot contain path separators or traversal characters")

    sanitized = raw.lower().replace(" ", "-")
    import re as _re
    sanitized = _re.sub(r"[^a-z0-9\-_]", "", sanitized)
    sanitized = sanitized[:100]
    if not sanitized:
        raise ValueError("New folder name must contain at least one alphanumeric character")
    return sanitized


def _is_virtual_folder(folder: str) -> bool:
    """Check if a folder string corresponds to a virtual (non-disk) folder
    invented by _scan_project_videos (e.g. `run_{job_id}` subfolders)."""
    if not folder or folder == "(root)":
        return True
    # Any segment matching run_* is virtual
    for segment in folder.split("/"):
        if segment.startswith("run_"):
            return True
    return False


@router.patch("/folders/rename")
async def rename_folder(
    body: dict,
    project: str = Query(..., description="Project name"),
):
    """Rename a source video/clips folder on disk.

    Accepts a `folder` string exactly as returned by GET /api/burn/videos and
    a `new_name` leaf. Renames only the final path segment. Preserves the
    `clips/` prefix for clips folders. Rejects virtual (run_*) folders, root,
    and path-traversal attempts.
    """
    folder = (body.get("folder") or "").strip()
    new_name_raw = body.get("new_name") or ""

    if not folder:
        return JSONResponse({"error": "folder is required"}, status_code=400)

    # Block virtual folders (run_*, root) and the clips root itself.
    if _is_virtual_folder(folder):
        return JSONResponse(
            {"error": "This folder is virtual and cannot be renamed"},
            status_code=400,
        )
    if folder == "clips":
        return JSONResponse({"error": "The clips root cannot be renamed"}, status_code=400)

    # Sanitize the new leaf name.
    try:
        new_leaf = _sanitize_folder_leaf(new_name_raw)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    # Route to videos/ or clips/ root based on the `clips/` prefix.
    try:
        if folder.startswith("clips/"):
            root_dir = get_project_clips_dir(project)
            rel_folder = folder[len("clips/"):]  # strip prefix for disk path
            response_prefix = "clips/"
        else:
            root_dir = get_project_video_dir(project)
            rel_folder = folder
            response_prefix = ""
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    if not rel_folder:
        return JSONResponse({"error": "Cannot rename the root folder"}, status_code=400)

    src_path = (root_dir / rel_folder).resolve()
    root_resolved = root_dir.resolve()

    # Defensive containment check — prevents .. escape even after sanitize.
    try:
        src_path.relative_to(root_resolved)
    except ValueError:
        return JSONResponse({"error": "Folder path escapes project root"}, status_code=400)

    if not src_path.exists() or not src_path.is_dir():
        return JSONResponse({"error": f"Folder not found: {folder}"}, status_code=404)

    # Leaf-only rename: keep any parent path, replace last segment.
    parent_rel = Path(rel_folder).parent  # Path('.') if no parent
    new_rel = parent_rel / new_leaf if str(parent_rel) != "." else Path(new_leaf)
    dst_path = (root_dir / new_rel).resolve()

    try:
        dst_path.relative_to(root_resolved)
    except ValueError:
        return JSONResponse({"error": "Destination path escapes project root"}, status_code=400)

    if src_path == dst_path:
        # No-op: sanitized new leaf matches current leaf. Checked before the
        # exists check: dst_path is src_path here, so it always exists.
        return {"ok": True, "old_folder": folder, "new_folder": folder}

    if dst_path.exists():
        return JSONResponse(
            {"error": f"A folder named '{new_leaf}' already exists here"},
            status_code=409,
        )

    try:
        src_path.rename(dst_path)
    except OSError as e:
        log.error("folder rename failed: %s -> %s: %s", src_path, dst_path, e)
        return JSONResponse({"error": f"Rename failed: {e}"}, status_code=500)

    new_folder = f"{response_prefix}{new_rel.as_posix()}"
    log.info("folder renamed: %s -> %s (project=%s)", folder, new_folder, project)
    return {"ok": True, "old_folder": folder, "new_folder": new_folder}


@router.get("/zip/{batch_id}")
async def download_burn_zip(
    batch_id: str,
    project: str = Query(..., description="Project name"),
):
    """Zip all burned MP4s in a batch and stream the archive.

    Uses ZIP_STORED (no compression) and streams chunks as they're written
    so the first bytes reach the client immediately. This prevents Railway's
    ~30s proxy timeout from killing large batch downloads.
    """
    if not _is_safe_batch_id(batch_id):
        return JSONResponse({"error": "Invalid batch id"}, status_code=400)
    try:
        burn_dir = get_project_burn_dir(project)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)

    batch_dir = _confined_batch_dir(burn_dir, batch_id)
    if batch_dir is None:
        log.error("burn zip: batch dir escapes burn dir: %s", batch_id)
        return JSONResponse({"error": "Invalid batch id"}, status_code=400)
    if not batch_dir.exists():
        return JSONResponse({"error": "Batch not found"}, status_code=404)

    mp4s = sorted(batch_dir.glob("burned_*.mp4"))
    if not mp4s:
        return JSONResponse({"error": "No burned files in batch"}, status_code=404)
    # ZipFile.write follows a leaf symlink, which would archive bytes outside
    # the batch; every leaf must be a real file in the batch directory.
    if any(_is_symlink_leaf(p) for p in mp4s):
        log.error("burn zip: symlinked burned file in batch: %s", batch_id)
        return JSONResponse({"error": "Unsafe path in batch"}, status_code=400)

    # Use label from metadata for ZIP filename if available. The label is
    # free-form (and can legitimately hold Unicode punctuation or emoji), so it
    # only ever reaches the header through the sanitizer below.
    meta = _load_batch_meta(batch_dir)
    zip_label = meta.get("label") if meta else None
    zip_stem = batch_id
    if isinstance(zip_label, str) and zip_label.strip():
        zip_stem = zip_label.strip()
    disposition = _attachment_content_disposition(zip_stem, batch_id)

    # Build ZIP to temp file with ZIP_STORED (no compression = near-instant).
    # Then stream it in chunks so Railway's proxy sees continuous data and
    # doesn't kill the connection on large batches.
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".zip")
    os.close(tmp_fd)

    async def _stream_chunks():
        """Stream the ZIP file in 1 MB chunks, then clean up."""
        try:
            CHUNK = 1024 * 1024  # 1 MB
            with open(tmp_path, "rb") as f:
                while True:
                    chunk = f.read(CHUNK)
                    if not chunk:
                        break
                    yield chunk
        finally:
            safe_unlink(tmp_path)

    # The temp archive must not outlive a failed build or a failed response.
    # Response construction encodes the headers (latin-1) before the body is
    # streamed, so an error there never reaches _stream_chunks's finally-block:
    # one except covers both the build and the construction, and the background
    # task is a net for a stream that never starts (safe_unlink is idempotent
    # on an already-removed file).
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_STORED) as zf:
            for mp4 in mp4s:
                zf.write(mp4, mp4.name)
        zip_size = os.path.getsize(tmp_path)
        return StreamingResponse(
            _stream_chunks(),
            media_type="application/zip",
            headers={
                "Content-Disposition": disposition,
                "Content-Length": str(zip_size),
            },
            background=BackgroundTask(safe_unlink, tmp_path),
        )
    except Exception:
        safe_unlink(tmp_path)
        raise
