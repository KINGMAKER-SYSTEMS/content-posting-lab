"""Clipper router — download any video link and chop it into 8-15s 9:16 UGC clips."""

import asyncio
import json
import logging
import math
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional
import zipfile
from zipfile import ZipFile

from fastapi import APIRouter, HTTPException, Query, Request, UploadFile, File, Form, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from project_manager import PROJECTS_DIR, sanitize_project_name
import services.r2 as r2
from services.ws_auth import ws_authorized
from services.fsutil import is_within, safe_rmtree, safe_unlink
from services.json_store import atomic_load, atomic_save
from services.video_urls import validate_public_video_url, validate_video_url

log = logging.getLogger("clipper")

router = APIRouter()

# ── WebSocket client registry ────────────────────────────────────────
_ws_clients: dict[str, list[WebSocket]] = {}


def _make_clip_job_id(project: str = "clip") -> str:
    """Generate a readable clip job ID: clip-{project}-{MMDDHHmm}-{short_uuid}."""
    prefix = project.lower().replace(" ", "-")[:20]
    ts = datetime.now().strftime("%m%d%H%M")
    short = uuid.uuid4().hex[:4]
    return f"clip-{prefix}-{ts}-{short}"


_BATCH_ID_RE = re.compile(r"[0-9a-f]{12}")


def _clip_job_path(clipper_dir: Path, job_id: str) -> Path:
    """Resolve a legacy or current job ID as a direct, non-symlink child."""
    # Historical clip directories include 12-character UUID hex IDs, full
    # UUID hex IDs from uploads, and caller-provided upload IDs. Keep those
    # jobs manageable; confinement is enforced by path structure below.
    if (
        not isinstance(job_id, str)
        or not job_id
        or job_id in {".", ".."}
        or "/" in job_id
        or "\\" in job_id
    ):
        raise HTTPException(400, "Invalid clipper job ID")
    parent = Path(clipper_dir)
    candidate = parent / job_id
    try:
        if candidate.is_symlink():
            raise HTTPException(400, "Invalid clipper job path")
        resolved_parent = parent.resolve()
        resolved_candidate = candidate.resolve()
        if resolved_candidate.parent != resolved_parent or resolved_candidate.name != job_id:
            raise HTTPException(400, "Invalid clipper job path")
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(400, "Invalid clipper job path")
    return resolved_candidate


def _validate_batch_id(batch_id: object) -> str:
    """Reject caller supplied IDs before they participate in filesystem paths."""
    if not isinstance(batch_id, str) or _BATCH_ID_RE.fullmatch(batch_id) is None:
        raise HTTPException(400, "batch_id must be 12 lowercase hexadecimal characters")
    return batch_id


def _delete_staging_dir(clipper_dir: Path, batch_id: str) -> bool:
    """Remove only this ID's direct, non-symlink staging child."""
    if not isinstance(batch_id, str) or _BATCH_ID_RE.fullmatch(batch_id) is None:
        log.warning("refusing staging cleanup for invalid batch_id %r", batch_id)
        return False
    parent = Path(clipper_dir)
    candidate = parent / f"_staging_{batch_id}"
    try:
        if candidate.is_symlink():
            log.warning("refusing staging cleanup for symlink %s", candidate)
            return False
        resolved_parent = parent.resolve()
        resolved_candidate = candidate.resolve()
        if (resolved_candidate.parent != resolved_parent
                or resolved_candidate.name != f"_staging_{batch_id}"):
            log.warning("refusing staging cleanup outside clipper directory: %s", candidate)
            return False
    except OSError as exc:
        log.warning("refusing staging cleanup for %s: %s", candidate, exc)
        return False
    return safe_rmtree(resolved_candidate)


def _confined_clip_source(clipper_dir: Path, raw_path: object) -> Path:
    """Resolve a caller-supplied source video as a real file inside ``clips/``.

    trim-batch, process-batch and the WebSocket pipeline all take a source path
    from the request body. Unconfined, that path reaches ffmpeg/ffprobe and the
    bytes are copied into the publicly served ``/projects/.../clips/`` tree (and
    R2), so any file on the volume -- reserved service-state directories or
    another project's media -- could be republished. Only paths whose real path
    stays inside this project's clipper directory (uploaded job directories and
    ``_staging_<batch_id>``) are accepted, which also refuses symlinks aimed
    outside it.
    """
    if isinstance(raw_path, os.PathLike):
        raw_path = os.fspath(raw_path)
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        raise HTTPException(400, "Invalid source path")
    try:
        candidate = Path(raw_path)
        if not is_within(candidate, clipper_dir):
            raise HTTPException(400, "Source path must be inside the clipper directory")
        return candidate.resolve()
    except HTTPException:
        raise
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(400, "Invalid source path")


MIN_CLIP_SECONDS = 0.5
MAX_CLIP_SEGMENTS = 2000


def _check_clip_bounds(clip_min, clip_max) -> tuple[float, float]:
    """Return validated (clip_min, clip_max) floats or raise ValueError.

    Both must be finite numbers with MIN_CLIP_SECONDS <= clip_min <= clip_max.
    Zero, negative, NaN, infinite and non-numeric lengths would stall or
    overflow the segment planner.
    """
    try:
        lo = float(clip_min)
        hi = float(clip_max)
    except (TypeError, ValueError):
        raise ValueError("clip_min and clip_max must be numbers")
    if not (math.isfinite(lo) and math.isfinite(hi)):
        raise ValueError("clip_min and clip_max must be finite")
    if lo < MIN_CLIP_SECONDS or hi < lo:
        raise ValueError(
            f"clip lengths must satisfy {MIN_CLIP_SECONDS} <= clip_min <= clip_max"
        )
    return lo, hi


def _plan_segments(
    duration: float,
    clip_min: float,
    clip_max: float,
    strategy: str,
) -> list[tuple[float, float]]:
    """Compute (start, seg_duration) clip boundaries for a source of `duration`.

    Pure function — no I/O. Two strategies:
      - "even": split the whole source into N near-equal clips, each within
        [clip_min, clip_max]; bumps N up if a single clip would exceed clip_max.
      - anything else ("sequential"): chop clip_max-long clips from the start,
        stopping once the remaining tail is shorter than clip_min.

    Raises ValueError for invalid clip bounds, a non-finite duration, or a plan
    longer than MAX_CLIP_SEGMENTS.
    """
    clip_min, clip_max = _check_clip_bounds(clip_min, clip_max)
    if not math.isfinite(duration) or duration < 0:
        raise ValueError("duration must be a finite, non-negative number")
    if strategy == "even":
        clip_dur = min(clip_max, max(clip_min, duration))
        num_clips = max(1, math.floor(duration / clip_dur))
        actual_dur = duration / num_clips
        if actual_dur > clip_max:
            num_clips += 1
            actual_dur = duration / num_clips
        if num_clips > MAX_CLIP_SEGMENTS:
            raise ValueError(f"clip plan exceeds {MAX_CLIP_SEGMENTS} segments")
        return [(i * actual_dur, actual_dur) for i in range(num_clips)]

    segments: list[tuple[float, float]] = []
    pos = 0.0
    while pos + clip_min <= duration:
        seg_dur = min(clip_max, duration - pos)
        if seg_dur < clip_min:
            break
        if len(segments) >= MAX_CLIP_SEGMENTS:
            raise ValueError(f"clip plan exceeds {MAX_CLIP_SEGMENTS} segments")
        segments.append((pos, seg_dur))
        pos += seg_dur
    return segments


def _get_clipper_dir(project: str) -> Path:
    sanitized = sanitize_project_name(project)
    d = PROJECTS_DIR / sanitized / "clips"
    d.mkdir(parents=True, exist_ok=True)
    return d


async def _send(job_id: str, event: str, data: dict):
    """Broadcast a JSON event to all WebSocket clients for this job."""
    clients = _ws_clients.get(job_id, [])
    msg = json.dumps({"event": event, **data})
    # Iterate over a copy and guard removals: concurrent _safe_send calls
    # (a pipeline broadcasts per clip/phase) may both mark the same dead
    # socket, and the handler's finally-block removes it too, so a plain
    # `clients.remove(ws)` on an already-removed socket would raise
    # ValueError and abort the caller.
    dead: list[WebSocket] = []
    for ws in list(clients):
        try:
            await ws.send_text(msg)
        except Exception:
            dead.append(ws)
    for ws in dead:
        if ws in clients:
            clients.remove(ws)


async def _safe_send(job_id: str, event: str, data: dict):
    """Broadcast without letting a client failure kill the pipeline.

    A disconnected browser must not abort the clip run: one bad socket (or a
    send that raises for any other reason) is logged and skipped so the rest
    of the pipeline runs on.
    """
    try:
        await _send(job_id, event, data)
    except Exception as e:
        log.warning("send failed job=%s event=%s: %s", job_id[:8], event, e)


async def _generate_thumbnail(video_path: Path, thumb_path: Path, seek: float = -1) -> bool:
    """Extract a single JPEG frame for use as a poster/thumbnail.

    Uses -ss after -i for accurate frame-level seeking.
    Tries multiple seek points to avoid blank intro frames.
    """
    # Get duration to calculate smart seek points
    duration = 0.0
    if seek < 0:
        try:
            info = await _get_video_info(video_path)
            duration = info.get("duration", 0)
        except Exception:
            pass

    # Try multiple seek points: 10%, 2s, 5s, 0.5s
    if seek >= 0:
        seek_points = [seek]
    elif duration > 0:
        seek_points = [duration * 0.1, 2.0, 5.0, 0.5]
        seek_points = [s for s in seek_points if s < duration]
        if not seek_points:
            seek_points = [0.1]
    else:
        seek_points = [2.0, 0.5, 0.1]

    min_thumb_size = 2000  # bytes — below this likely a blank/black frame

    for sp in seek_points:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y",
            "-i", str(video_path),
            "-ss", f"{sp:.3f}",
            "-vframes", "1",
            "-q:v", "3",
            "-vf", "scale=270:480:force_original_aspect_ratio=decrease",
            str(thumb_path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode == 0 and thumb_path.exists():
            if thumb_path.stat().st_size >= min_thumb_size:
                return True
            log.debug("thumbnail at %.1fs too small (%d bytes), trying next seek",
                      sp, thumb_path.stat().st_size)

    # Accept whatever we got even if small
    if thumb_path.exists():
        return True
    log.warning("thumbnail failed for %s: %s", video_path, stderr.decode(errors="replace")[-200:])
    return False


async def _faststart(mp4_path: Path) -> None:
    """Move moov atom to front of mp4 for instant browser playback/seeking."""
    tmp = mp4_path.with_suffix(".faststart.mp4")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-i", str(mp4_path),
        "-c", "copy", "-movflags", "+faststart",
        str(tmp),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode == 0 and tmp.exists():
        tmp.replace(mp4_path)
    else:
        safe_unlink(tmp)
        log.warning("faststart failed: %s", stderr.decode(errors="replace")[-200:])


async def _get_video_info(video_path: Path) -> dict:
    """Get duration, dimensions, and rotation via ffprobe.

    Returns the *displayed* width/height (after rotation is applied),
    since ffmpeg auto-rotates when decoding.
    """
    proc = await asyncio.create_subprocess_exec(
        "ffprobe",
        "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,duration",
        "-show_entries", "stream_side_data=rotation,displaymatrix",
        "-show_entries", "format=duration",
        "-of", "json",
        str(video_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError(f"ffprobe timed out after 15s — file may be corrupt: {video_path.name}")
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {stderr.decode(errors='replace')[:300]}")

    info = json.loads(stdout.decode())
    log.debug("ffprobe raw: %s", json.dumps(info)[:800])
    duration = None
    width = None
    height = None
    rotation = 0

    # Try stream-level duration and dimensions
    streams = info.get("streams", [])
    for s in streams:
        if s.get("width"):
            width = int(s["width"])
            height = int(s.get("height", 0))
            dur_str = s.get("duration")
            if dur_str:
                d = float(dur_str)
                if d > 0:
                    duration = d
            # Check for rotation in side_data_list
            for sd in s.get("side_data_list", []):
                if "rotation" in sd:
                    rotation = int(float(sd["rotation"]))
            break

    # If rotation is 90 or -90 (or 270), swap width/height to get displayed dimensions
    # ffmpeg auto-applies rotation when decoding, so filters see the rotated frame
    if abs(rotation) in (90, 270, -90, -270):
        log.info("Video has rotation=%d — swapping %dx%d → %dx%d", rotation, width, height, height, width)
        width, height = height, width

    # Fallback to format-level duration
    if not duration:
        fmt = info.get("format", {})
        dur_str = fmt.get("duration")
        if dur_str:
            d = float(dur_str)
            if d > 0:
                duration = d

    # Last resort: raw format probe
    if not duration:
        log.info("ffprobe json had no duration, trying raw format probe...")
        proc2 = await asyncio.create_subprocess_exec(
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(video_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout2, _ = await proc2.communicate()
        raw = stdout2.decode().strip()
        if raw:
            d = float(raw)
            if d > 0:
                duration = d

    if not duration or duration <= 0:
        raise RuntimeError("Could not determine video duration — is this a valid video file?")

    if duration < 1.0:
        raise RuntimeError(
            f"File duration is only {duration:.2f}s — this looks like an image, not a video. "
            "Please upload or link an actual video file (MP4, MOV, MKV, WEBM)."
        )

    log.info("video info: duration=%.2f, displayed=%dx%d, rotation=%d", duration, width or 0, height or 0, rotation)
    return {"duration": duration, "width": width or 1920, "height": height or 1080}


async def _clip_segment(
    source: Path,
    output: Path,
    start: float,
    clip_duration: float,
    src_width: int,
    src_height: int,
) -> bool:
    """Cut a segment. Only crop/scale to 9:16 if the source isn't already 9:16."""
    out_w, out_h = 1080, 1920
    target_ratio = out_w / out_h  # 0.5625

    src_ratio = src_width / src_height if src_height else 1.0
    is_already_9_16 = abs(src_ratio - target_ratio) < 0.02  # ~1% tolerance

    # Use fast preset on deployed environments (RAILWAY_ENVIRONMENT set) or large files
    # slow preset causes proxy timeouts on Railway due to long encode times
    import os
    source_size = source.stat().st_size if source.exists() else 0
    is_deployed = bool(os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_SERVICE_ID"))
    preset = "fast" if is_deployed or source_size > 500 * 1024 * 1024 else "slow"

    log.info(
        "clip_segment: src=%dx%d ratio=%.4f target=%.4f diff=%.4f is_9_16=%s",
        src_width, src_height, src_ratio, target_ratio,
        abs(src_ratio - target_ratio), is_already_9_16,
    )

    if is_already_9_16 and src_width >= 1080 and src_height >= 1920:
        # Already 9:16 at full res — re-encode to H.264 for browser compatibility
        # (source may be HEVC which Chrome can't play)
        log.info("Source is already 9:16 (%dx%d) at full res, re-encoding to H.264 (preset=%s)", src_width, src_height, preset)
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{start:.3f}",
            "-i", str(source),
            "-t", f"{clip_duration:.3f}",
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", "16",
            "-minrate", "8M",
            "-maxrate", "20M",
            "-bufsize", "20M",
            "-profile:v", "high",
            "-level", "4.2",
            "-pix_fmt", "yuv420p",
            "-an",
            "-movflags", "+faststart",
            str(output),
        ]
    elif is_already_9_16:
        # Already 9:16 but low res — scale up to 1080x1920 with high quality encode
        log.info("Source is 9:16 (%dx%d) but below 1080x1920, scaling up (preset=%s)", src_width, src_height, preset)
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{start:.3f}",
            "-i", str(source),
            "-t", f"{clip_duration:.3f}",
            "-vf", f"scale=1080:1920:flags=lanczos",
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", "16",
            "-minrate", "8M",
            "-maxrate", "20M",
            "-bufsize", "20M",
            "-profile:v", "high",
            "-level", "4.2",
            "-pix_fmt", "yuv420p",
            "-an",
            "-movflags", "+faststart",
            str(output),
        ]
    else:
        # Need to crop to 9:16 and re-encode
        if src_ratio > target_ratio:
            # Source is wider — crop sides
            crop_h = src_height
            crop_w = int(src_height * target_ratio)
            crop_x = (src_width - crop_w) // 2
            crop_y = 0
            vf = f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y},scale={out_w}:{out_h}:flags=lanczos"
        else:
            # Source is taller — crop top/bottom
            crop_w = src_width
            crop_h = int(src_width / target_ratio)
            crop_x = 0
            crop_y = (src_height - crop_h) // 2
            vf = f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y},scale={out_w}:{out_h}:flags=lanczos"

        log.debug("cropping %dx%d → 9:16 with vf=%s (preset=%s)", src_width, src_height, vf, preset)
        cmd = [
            "ffmpeg", "-y",
            "-ss", f"{start:.3f}",
            "-i", str(source),
            "-t", f"{clip_duration:.3f}",
            "-vf", vf,
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", "16",
            "-minrate", "8M",
            "-maxrate", "20M",
            "-bufsize", "20M",
            "-profile:v", "high",
            "-level", "4.2",
            "-pix_fmt", "yuv420p",
            "-an",
            "-movflags", "+faststart",
            str(output),
        ]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()

    if proc.returncode != 0:
        log.error("ffmpeg clip failed: %s", stderr.decode(errors="replace")[-300:])
        return False

    return output.exists()


async def _run_pipeline(
    job_id: str,
    video_url: str,
    project: str,
    clip_min: float,
    clip_max: float,
    strategy: str,
):
    """Download video and chop into clips."""
    from scraper.frame_extractor import download_video

    t0 = time.time()
    log.info("pipeline START job=%s url=%s", job_id[:8], video_url[:80])

    clipper_dir = _get_clipper_dir(project)
    try:
        job_dir = _clip_job_path(clipper_dir, job_id)
    except HTTPException:
        log.warning("refusing pipeline for invalid job ID %r", job_id)
        await _safe_send(job_id, "error", {"error": "Invalid clipper job ID"})
        return
    job_dir.mkdir(parents=True, exist_ok=True)

    try:
        # Phase 1: Download
        await _safe_send(job_id, "status", {"text": "Downloading video..."})
        source_path = job_dir / "source.mp4"
        await download_video(video_url, source_path)
        log.info("downloaded: %d bytes", source_path.stat().st_size if source_path.exists() else 0)

        # Phase 2: Probe video info
        await _safe_send(job_id, "status", {"text": "Analyzing video..."})
        info = await _get_video_info(source_path)
        duration = info["duration"]
        src_w = info["width"]
        src_h = info["height"]
        log.info("video info: %.1fs, %dx%d", duration, src_w, src_h)

        await _safe_send(job_id, "video_info", {
            "duration": duration,
            "width": src_w,
            "height": src_h,
        })

        # Phase 3: Calculate clip segments
        segments = _plan_segments(duration, clip_min, clip_max, strategy)

        total = len(segments)
        log.info("will create %d clips (strategy=%s)", total, strategy)
        await _safe_send(job_id, "clip_plan", {"total": total, "segments": [
            {"start": s, "duration": d} for s, d in segments
        ]})

        # Phase 4: Cut clips
        clips: list[dict] = []
        for idx, (start, seg_dur) in enumerate(segments):
            clip_name = f"clip_{idx + 1:03d}.mp4"
            clip_path = job_dir / clip_name
            await _safe_send(job_id, "clipping", {
                "index": idx,
                "total": total,
                "start": round(start, 2),
                "duration": round(seg_dur, 2),
            })

            ok = await _clip_segment(source_path, clip_path, start, seg_dur, src_w, src_h)
            clip_info = {
                "index": idx,
                "name": clip_name,
                "start": round(start, 2),
                "duration": round(seg_dur, 2),
                "ok": ok,
            }
            if ok:
                clip_info["url"] = f"/projects/{sanitize_project_name(project)}/clips/{job_id}/{clip_name}"
            clips.append(clip_info)

            await _safe_send(job_id, "clipped", {
                "index": idx,
                "total": total,
                **clip_info,
            })

        # Phase 5: Complete
        await _safe_send(job_id, "complete", {
            "job_id": job_id,
            "clips": clips,
            "total": total,
            "ok_count": sum(1 for c in clips if c["ok"]),
        })
        log.info("pipeline COMPLETE job=%s clips=%d total=%.1fs", job_id[:8], len(clips), time.time() - t0)

    except Exception as e:
        import traceback
        log.error("pipeline FAILED job=%s: %s", job_id[:8], e)
        traceback.print_exc()
        await _safe_send(job_id, "error", {"error": str(e)})


# ── File upload endpoints ─────────────────────────────────────────────

# Max file size: 10 GB
_MAX_UPLOAD_BYTES = 10 * 1024 * 1024 * 1024


# ── R2 direct-upload flow ─────────────────────────────────────────────
# Bypasses the Railway edge proxy entirely for large file uploads.
# Client:  POST /r2/upload-init → gets presigned PUT URLs
# Client:  PUT each file directly to R2 (no proxy, no 5-min ceiling)
# Client:  POST /r2/upload-complete → server downloads R2 → staging → probes
# Result:  same staged-file response shape as legacy /upload-batch, so
#          the trim/process-batch frontend flow works unchanged.


@router.post("/r2/upload-init")
async def r2_upload_init(body: dict):
    """Return one presigned PUT URL per file. Client uploads directly to R2."""
    if not r2.is_configured():
        raise HTTPException(503, "R2 storage is not configured on this deployment")

    project = body.get("project", "quick-test")
    files = body.get("files") or []
    if not files:
        raise HTTPException(400, "files[] is required")
    if len(files) > 20:
        raise HTTPException(400, "max 20 files per batch")

    sanitized = sanitize_project_name(project)
    batch_id = uuid.uuid4().hex[:12]

    # Make the init→complete contract explicit: every presigned PUT URL in this
    # batch expires at the same wall-clock deadline. The client echoes this back
    # on /upload-complete so the server can reject an expired batch with a clear
    # "re-initialize" error instead of letting the R2 fetch fail with a confusing
    # S3 SignatureDoesNotExist / AccessDenied error.
    expires_at = int(time.time()) + r2.UPLOAD_TTL

    items = []
    for i, f in enumerate(files):
        filename = str(f.get("filename") or f"video_{i}.mp4")
        content_type = str(f.get("content_type") or "video/mp4")
        key = r2.upload_key(sanitized, batch_id, i, filename)
        put_url = r2.presign_put(key, content_type=content_type)
        items.append({
            "index": i,
            "filename": filename,
            "key": key,
            "put_url": put_url,
        })

    return {"batch_id": batch_id, "items": items, "expires_at": expires_at}


@router.post("/r2/upload-complete")
async def r2_upload_complete(body: dict):
    """After client PUTs files to R2, this downloads them to staging + probes.

    Body:
      project: str
      batch_id: str (from /r2/upload-init)
      items: [{index, filename, key}]
    Returns the same {batch_id, files: [...]} shape as /upload-batch.
    """
    if not r2.is_configured():
        raise HTTPException(503, "R2 storage is not configured on this deployment")

    project = body.get("project", "quick-test")
    batch_id = _validate_batch_id(body.get("batch_id"))
    items = body.get("items") or []
    if not items:
        raise HTTPException(400, "items[] is required")

    # If the client echoes back the batch deadline from /upload-init and it has
    # already passed, the presigned PUT URLs are dead — the R2 fetch below would
    # fail with an opaque S3 error. Fail fast with an actionable 409 so the client
    # knows to re-initialize the upload rather than retrying a doomed complete.
    expires_at = body.get("expires_at")
    if expires_at is not None:
        try:
            deadline = int(expires_at)
        except (TypeError, ValueError):
            deadline = None  # malformed deadline → ignore, fall through to best-effort fetch
        if deadline is not None and deadline <= int(time.time()):
            raise HTTPException(
                409,
                "upload session expired — re-initialize the upload (call /r2/upload-init again)",
            )

    sanitized = sanitize_project_name(project)
    clipper_dir = _get_clipper_dir(project)
    staging_dir = clipper_dir / f"_staging_{batch_id}"
    staging_dir.mkdir(parents=True, exist_ok=True)

    files_out: list[dict] = []
    errors: list[dict] = []

    # Same shape as upload_batch: an exception anywhere in this loop escaped
    # the handler with the staging dir still on disk. The all-failed branch
    # below only runs when the loop completes normally.
    try:
        for item in items:
            try:
                index = int(item.get("index", 0))
            except (TypeError, ValueError):
                index = 0
            filename = str(item.get("filename") or f"video_{index}.mp4")
            key = str(item.get("key") or "")
            if not key:
                errors.append({"filename": filename, "error": "missing R2 key"})
                continue

            # The client supplies the key it was handed by /r2/upload-init, but
            # it is client-controlled input: only accept the exact key this
            # project/batch/index/filename would mint. Anything else (another
            # account prefix, another batch, traversal) is refused before it is
            # fetched into staging and published under /projects/.../clips.
            if key != r2.upload_key(sanitized, batch_id, index, filename):
                raise HTTPException(400, "R2 key does not belong to this upload batch")

            orig_ext = (Path(filename).suffix or ".mp4").lower()
            safe_name = f"src_{index:03d}.mp4"
            dest = staging_dir / safe_name

            # Pull from R2 to the Railway volume (server-to-server, no edge proxy).
            if orig_ext == ".mp4":
                write_path = dest
            else:
                write_path = staging_dir / f"_raw_{index:03d}{orig_ext}"

            try:
                bytes_written = await asyncio.to_thread(r2.download_to_path, key, write_path)
            except Exception as e:
                log.error("r2 download failed for key=%s: %s", key, e)
                errors.append({"filename": filename, "error": f"R2 fetch failed: {e}"})
                continue

            if bytes_written == 0:
                safe_unlink(write_path)
                errors.append({"filename": filename, "error": "uploaded file is empty"})
                continue

            # Non-mp4 → transcode to mp4 for browser compatibility
            if orig_ext != ".mp4":
                proc = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-y", "-i", str(write_path),
                    "-c:v", "libx264", "-preset", "fast", "-crf", "23",
                    "-c:a", "aac", "-movflags", "+faststart",
                    str(dest),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, stderr = await proc.communicate()
                safe_unlink(write_path)
                if proc.returncode != 0:
                    safe_unlink(dest)
                    tail = stderr.decode(errors="replace")[-200:]
                    errors.append({"filename": filename, "error": f"transcode failed: {tail.strip()}"})
                    continue
            else:
                await _faststart(dest)

            try:
                info = await _get_video_info(dest)
            except Exception as e:
                safe_unlink(dest)
                errors.append({"filename": filename, "error": f"probe failed: {e}"})
                continue

            if not info.get("duration") or info["duration"] <= 0:
                safe_unlink(dest)
                errors.append({"filename": filename, "error": "zero-duration video"})
                continue

            thumb_name = f"thumb_{index:03d}.jpg"
            thumb_path = staging_dir / thumb_name
            thumb_ok = await _generate_thumbnail(dest, thumb_path)

            files_out.append({
                "index": index,
                "original_name": filename,
                "path": str(dest),
                "url": f"/projects/{sanitized}/clips/_staging_{batch_id}/{safe_name}",
                "thumb_url": f"/projects/{sanitized}/clips/_staging_{batch_id}/{thumb_name}" if thumb_ok else "",
                "duration": info["duration"],
                "width": info["width"],
                "height": info["height"],
                "r2_key": key,
            })

    except Exception:
        _delete_staging_dir(clipper_dir, batch_id)
        raise

    if not files_out and errors:
        # `upload_batch` clears staging in exactly this situation; this branch
        # did not, leaving an empty directory per all-failed request.
        _delete_staging_dir(clipper_dir, batch_id)
        raise HTTPException(400, f"All {len(errors)} files failed: {errors}")

    log.info("r2 upload-complete: project=%s batch=%s ok=%d err=%d",
             sanitized, batch_id, len(files_out), len(errors))

    return {"batch_id": batch_id, "files": files_out, "errors": errors}


@router.post("/upload-stream")
async def upload_video_stream(request: Request):
    """Streaming upload that bypasses multipart parsing — handles files >3GB.

    Query params: project, job_id (optional), filename (optional)
    Body: raw binary video data (Content-Type: application/octet-stream)
    """
    project = request.query_params.get("project", "quick-test")
    job_id = request.query_params.get("job_id") or str(uuid.uuid4())
    filename = request.query_params.get("filename", "video.mp4")

    clipper_dir = _get_clipper_dir(project)
    job_dir = _clip_job_path(clipper_dir, job_id)
    job_dir.mkdir(parents=True, exist_ok=True)

    ext = Path(filename).suffix or ".mp4"
    dest = job_dir / f"source{ext}"

    total_bytes = 0
    try:
        with open(dest, "wb") as f:
            async for chunk in request.stream():
                total_bytes += len(chunk)
                if total_bytes > _MAX_UPLOAD_BYTES:
                    safe_unlink(dest)
                    raise HTTPException(413, f"File exceeds maximum size of {_MAX_UPLOAD_BYTES // (1024**3)}GB")
                f.write(chunk)
    except HTTPException:
        raise
    except Exception as e:
        safe_unlink(dest)
        log.error("streaming upload failed at %d bytes: %s", total_bytes, e)
        raise HTTPException(500, f"Upload failed after {total_bytes / (1024**3):.2f}GB: {e}")

    log.info("stream upload: %s → %s (%d bytes / %.2f GB)", filename, dest, total_bytes, total_bytes / (1024**3))
    return {"job_id": job_id, "path": str(dest), "size_bytes": total_bytes}


@router.post("/stage-streamed")
async def stage_streamed(request: Request):
    """Streaming single-file upload that lands in a staging batch dir and runs
    the same probe/thumbnail/transcode pipeline as /upload-batch.

    Use this instead of /upload-batch for large files to avoid multipart parsing
    and Railway-style proxy limits that kill big multipart requests.

    Query params:
      project: project name
      batch_id: optional — pass an existing batch_id to group multiple files into
                the same staging dir. If absent, a new one is created.
      filename: original filename (for extension detection + error messages)
      index: integer index within the batch (for naming src_NNN.mp4)
    Body: raw binary video (Content-Type: application/octet-stream)
    """
    project = request.query_params.get("project", "quick-test")
    batch_id = request.query_params.get("batch_id") or uuid.uuid4().hex[:12]
    batch_id = _validate_batch_id(batch_id)
    filename = request.query_params.get("filename", "video.mp4")
    try:
        index = int(request.query_params.get("index", "0"))
    except ValueError:
        index = 0

    clipper_dir = _get_clipper_dir(project)
    staging_dir = clipper_dir / f"_staging_{batch_id}"
    staging_dir.mkdir(parents=True, exist_ok=True)

    # staging-leak-exempt: the caller supplies batch_id so several requests
    # group their files into ONE staging dir, so rmtree here would destroy a
    # sibling upload that is still in flight. Every branch already frees its own
    # bytes (including the 413 inside the open handle), so only an empty
    # directory can accumulate, never space.
    orig_ext = (Path(filename).suffix or ".mp4").lower()
    safe_name = f"src_{index:03d}.mp4"
    dest = staging_dir / safe_name

    # For non-mp4, stream to a raw path and transcode afterward
    if orig_ext == ".mp4":
        write_path = dest
    else:
        write_path = staging_dir / f"_raw_{index:03d}{orig_ext}"

    total_bytes = 0
    try:
        with open(write_path, "wb") as f:
            async for chunk in request.stream():
                total_bytes += len(chunk)
                if total_bytes > _MAX_UPLOAD_BYTES:
                    safe_unlink(write_path)
                    raise HTTPException(413, f"File exceeds maximum size of {_MAX_UPLOAD_BYTES // (1024**3)}GB")
                f.write(chunk)
    except HTTPException:
        raise
    except Exception as e:
        safe_unlink(write_path)
        log.error("stage-streamed upload failed at %d bytes: %s", total_bytes, e)
        raise HTTPException(500, f"Upload failed after {total_bytes / (1024**3):.2f}GB: {e}")

    if total_bytes == 0:
        safe_unlink(write_path)
        raise HTTPException(400, f"{filename}: uploaded file is empty (0 bytes)")

    log.info("stage-streamed: %s → %s (%.2f GB)", filename, write_path, total_bytes / (1024**3))

    # MP4: faststart in place. Non-MP4: transcode to mp4.
    if orig_ext == ".mp4":
        await _faststart(dest)
    else:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-i", str(write_path),
            "-c:v", "libx264", "-preset", "fast", "-crf", "23",
            "-c:a", "aac", "-movflags", "+faststart",
            str(dest),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            stderr_text = stderr.decode(errors="replace")[-300:]
            log.error("transcode failed for %s: %s", filename, stderr_text)
            safe_unlink(write_path)
            safe_unlink(dest)
            raise HTTPException(500, f"{filename}: transcode failed: {stderr_text.strip()[-200:]}")
        safe_unlink(write_path)

    try:
        info = await _get_video_info(dest)
    except Exception as e:
        log.error("probe failed for %s: %s", filename, e)
        safe_unlink(dest)
        raise HTTPException(400, f"{filename}: probe failed: {e}")

    if not info.get("duration") or info["duration"] <= 0:
        safe_unlink(dest)
        raise HTTPException(400, f"{filename}: could not determine video duration")

    thumb_name = f"thumb_{index:03d}.jpg"
    thumb_path = staging_dir / thumb_name
    thumb_ok = await _generate_thumbnail(dest, thumb_path)

    sanitized = sanitize_project_name(project)
    return {
        "batch_id": batch_id,
        "file": {
            "index": index,
            "original_name": filename,
            "path": str(dest),
            "url": f"/projects/{sanitized}/clips/_staging_{batch_id}/{safe_name}",
            "thumb_url": f"/projects/{sanitized}/clips/_staging_{batch_id}/{thumb_name}" if thumb_ok else "",
            "duration": info["duration"],
            "width": info["width"],
            "height": info["height"],
        },
    }


@router.post("/upload")
async def upload_video(
    file: UploadFile = File(...),
    project: str = Form(default="quick-test"),
    job_id: str = Form(default=""),
):
    """Accept a video file upload, store it in the job dir, return the local path."""
    if not job_id:
        job_id = str(uuid.uuid4())

    clipper_dir = _get_clipper_dir(project)
    job_dir = _clip_job_path(clipper_dir, job_id)
    job_dir.mkdir(parents=True, exist_ok=True)

    # Preserve original extension or default to .mp4
    ext = Path(file.filename or "video.mp4").suffix or ".mp4"
    dest = job_dir / f"source{ext}"

    # Stream to disk in 8MB chunks for better throughput on large files
    total_bytes = 0
    try:
        with open(dest, "wb") as f:
            while chunk := await file.read(8 * 1024 * 1024):  # 8MB chunks
                f.write(chunk)
                total_bytes += len(chunk)
                if total_bytes > _MAX_UPLOAD_BYTES:
                    safe_unlink(dest)
                    raise HTTPException(413, f"File exceeds maximum size of {_MAX_UPLOAD_BYTES // (1024**3)}GB")
    except HTTPException:
        raise
    except Exception as e:
        safe_unlink(dest)
        log.error("upload failed at %d bytes: %s", total_bytes, e)
        raise HTTPException(500, f"Upload failed after {total_bytes / (1024**2):.0f}MB: {e}")

    log.info("upload: %s → %s (%d bytes)", file.filename, dest, total_bytes)

    return {"job_id": job_id, "path": str(dest), "size_bytes": total_bytes}


@router.post("/upload-batch")
async def upload_batch(
    files: list[UploadFile] = File(...),
    project: str = Form(default="quick-test"),
):
    """Accept multiple video files, store each in a staging dir, return paths + info."""
    clipper_dir = _get_clipper_dir(project)
    batch_id = uuid.uuid4().hex[:12]
    staging_dir = clipper_dir / f"_staging_{batch_id}"
    staging_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict] = []
    errors: list[dict] = []
    # Nothing guarded this loop. The chunked write below is unprotected, so a
    # disk-full ENOSPC part-way through a multi-GB upload escaped the handler
    # and left the partial staging dir behind -- which fires precisely in the
    # out-of-space situation this whole change is about, and makes it worse.
    try:
        for i, file in enumerate(files):
            orig_ext = (Path(file.filename or "video.mp4").suffix or ".mp4").lower()
            # Always output as .mp4 for browser compatibility
            safe_name = f"src_{i:03d}.mp4"
            dest = staging_dir / safe_name

            # Stream to disk in 8MB chunks for better throughput on large files
            if orig_ext == ".mp4":
                total_bytes = 0
                with open(dest, "wb") as f:
                    while chunk := await file.read(8 * 1024 * 1024):
                        f.write(chunk)
                        total_bytes += len(chunk)
                log.info("batch upload: %s → %s (%d bytes)", file.filename, dest, total_bytes)
                if total_bytes == 0:
                    log.error("upload for %s produced 0 bytes", file.filename)
                    safe_unlink(dest)
                    errors.append({"name": file.filename, "reason": "uploaded file is empty (0 bytes)"})
                    continue
                await _faststart(dest)
            else:
                # Non-MP4 (.mov, .mkv, .webm, etc): transcode to mp4 with faststart
                raw_path = staging_dir / f"_raw_{i:03d}{orig_ext}"
                total_bytes = 0
                with open(raw_path, "wb") as f:
                    while chunk := await file.read(8 * 1024 * 1024):
                        f.write(chunk)
                        total_bytes += len(chunk)
                log.info("batch upload: %s (%d bytes) → transcoding to mp4...", file.filename, total_bytes)
                if total_bytes == 0:
                    log.error("upload for %s produced 0 bytes", file.filename)
                    safe_unlink(raw_path)
                    errors.append({"name": file.filename, "reason": "uploaded file is empty (0 bytes)"})
                    continue
                proc = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-y", "-i", str(raw_path),
                    "-c:v", "libx264", "-preset", "fast", "-crf", "23",
                    "-c:a", "aac", "-movflags", "+faststart",
                    str(dest),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, stderr = await proc.communicate()
                if proc.returncode != 0:
                    stderr_text = stderr.decode(errors="replace")[-300:]
                    log.error("transcode failed for %s: %s", file.filename, stderr_text)
                    safe_unlink(raw_path)
                    safe_unlink(dest)
                    errors.append({
                        "name": file.filename,
                        "reason": f"transcode failed: {stderr_text.strip()[-200:]}",
                    })
                    continue
                safe_unlink(raw_path)
                log.info("batch upload: %s → transcoded to %s", file.filename, dest)

            # Probe video info — fail loudly if unreadable
            try:
                info = await _get_video_info(dest)
            except Exception as e:
                log.error("probe failed for %s: %s", file.filename, e)
                safe_unlink(dest)
                errors.append({"name": file.filename, "reason": f"probe failed: {e}"})
                continue

            if not info.get("duration") or info["duration"] <= 0:
                log.error("probe returned zero duration for %s", file.filename)
                safe_unlink(dest)
                errors.append({"name": file.filename, "reason": "could not determine video duration"})
                continue

            # Generate thumbnail (best-effort — not fatal)
            thumb_name = f"thumb_{i:03d}.jpg"
            thumb_path = staging_dir / thumb_name
            thumb_ok = await _generate_thumbnail(dest, thumb_path)
            if not thumb_ok:
                log.warning("thumbnail generation failed for %s (continuing without)", file.filename)

            sanitized = sanitize_project_name(project)
            results.append({
                "index": i,
                "original_name": file.filename,
                "path": str(dest),
                "url": f"/projects/{sanitized}/clips/_staging_{batch_id}/{safe_name}",
                "thumb_url": f"/projects/{sanitized}/clips/_staging_{batch_id}/{thumb_name}" if thumb_ok else "",
                "duration": info["duration"],
                "width": info["width"],
                "height": info["height"],
            })

        # If every file failed, remove the empty staging dir and 4xx out so the UI shows toast
    except Exception:
        _delete_staging_dir(clipper_dir, batch_id)
        raise

    if not results and errors:
        _delete_staging_dir(clipper_dir, batch_id)
        detail = "; ".join(f"{e['name']}: {e['reason']}" for e in errors)
        raise HTTPException(status_code=400, detail=f"All uploads failed — {detail}")

    return {"batch_id": batch_id, "files": results, "errors": errors}


@router.post("/download-url")
async def download_url(body: dict):
    """Download a video from URL into staging, return it as a staged file for trimming."""
    from scraper.frame_extractor import download_video

    try:
        video_url = validate_video_url(body.get("video_url"))
        validate_public_video_url(video_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    project = body.get("project", "quick-test")

    clipper_dir = _get_clipper_dir(project)
    batch_id = uuid.uuid4().hex[:12]
    staging_dir = clipper_dir / f"_staging_{batch_id}"
    staging_dir.mkdir(parents=True, exist_ok=True)

    dest = staging_dir / "src_000.mp4"
    try:
        # USE the returned path. `download_video` returns whatever yt-dlp
        # actually produced, which is not always the name asked for: when the
        # selected streams cannot go in an mp4 it merges to `.mkv` and exits 0,
        # and its own fallback globs `src_000*` to find it. Discarding that and
        # trusting `dest` returned HTTP 200 with a path to a file that does not
        # exist, a url that 404s and `duration: 0` -- a dead player, with the
        # real bytes sitting in staging under another name and nothing to
        # collect them, all on the SUCCESS path this change's other fix never
        # touches.
        dest = await download_video(video_url, dest) or dest
    except Exception as e:
        # A failed download leaves every yt-dlp intermediate behind: the .part
        # files, the separately-fetched video and audio streams, the .temp
        # remux. No job record exists for a download that never produced one,
        # so `/api/clipper/jobs` cannot see them. (`delete_project` DOES remove
        # them, since it rmtrees the whole project -- but that is a far bigger
        # hammer than the situation calls for.)
        #
        # MEASURED on production 2026-09-23: two abandoned attempts from a
        # four-minute window held 20.7 GB between them (an 8.61 GB `f401`
        # video stream, a 5.08 GB `.temp`, and a 6.92 GB `.part`), on a volume
        # that was 98.6% full. Every source import after that failed with
        # "source import storage capacity is unavailable" -- so one video the
        # clipper could not fetch stopped content for every page on the fleet.
        #
        # Every handler in this module that makes a staging dir must clear it
        # on EVERY exit; several did not, and are fixed in the same change.
        _delete_staging_dir(clipper_dir, batch_id)
        raise HTTPException(500, f"Download failed: {e}")

    try:
        info = await _get_video_info(dest)
    except Exception:
        info = {"duration": 0, "width": 0, "height": 0}

    # Generate thumbnail
    thumb_path = staging_dir / "thumb_000.jpg"
    await _generate_thumbnail(dest, thumb_path)

    sanitized = sanitize_project_name(project)
    return {
        "batch_id": batch_id,
        "files": [{
            "index": 0,
            "original_name": video_url.split("/")[-1].split("?")[0] or "video.mp4",
            "path": str(dest),
            "url": f"/projects/{sanitized}/clips/_staging_{batch_id}/{dest.name}",
            "thumb_url": f"/projects/{sanitized}/clips/_staging_{batch_id}/thumb_000.jpg",
            "duration": info["duration"],
            "width": info["width"],
            "height": info["height"],
        }],
    }


@router.post("/trim-batch")
async def trim_batch(body: dict):
    """Trim multiple staged videos with custom start/end times.

    Body: {
        "project": "...",
        "batch_id": "...",
        "trims": [{"path": "...", "start": 0.0, "end": 10.0, "original_name": "..."}]
    }
    """
    project = body.get("project", "quick-test")
    batch_id = _validate_batch_id(body.get("batch_id", ""))
    trims = body.get("trims", [])

    if not trims:
        raise HTTPException(400, "No trims provided")

    clipper_dir = _get_clipper_dir(project)
    # Every source must already live inside this project's clip directory;
    # check them all before the first write so a bad path publishes nothing.
    sources = [
        _confined_clip_source(clipper_dir, trim.get("path") if isinstance(trim, dict) else None)
        for trim in trims
    ]
    job_id = _make_clip_job_id(project)
    job_dir = _clip_job_path(clipper_dir, job_id)
    job_dir.mkdir(parents=True, exist_ok=True)

    sanitized = sanitize_project_name(project)
    results: list[dict] = []

    for i, trim in enumerate(trims):
        source = sources[i]
        if not source.exists():
            results.append({"index": i, "ok": False, "error": "Source not found"})
            continue

        start = float(trim.get("start", 0))
        end = float(trim.get("end", 0))
        clip_duration = end - start
        if clip_duration <= 0.1:
            results.append({"index": i, "ok": False, "error": "Trim range too short"})
            continue

        # Probe source for dimensions
        try:
            info = await _get_video_info(source)
        except Exception:
            info = {"width": 1080, "height": 1920}

        clip_name = f"clip_{i + 1:03d}.mp4"
        clip_path = job_dir / clip_name
        ok = await _clip_segment(
            source, clip_path, start, clip_duration,
            info["width"], info["height"],
        )
        results.append({
            "index": i,
            "name": clip_name,
            "ok": ok,
            "url": f"/projects/{sanitized}/clips/{job_id}/{clip_name}" if ok else None,
            "duration": round(clip_duration, 2),
        })
        log.info("trim %d: %.1f-%.1f → %s (%s)", i, start, end, clip_name, "ok" if ok else "FAIL")

    # Clean up staging dir
    staging_dir = clipper_dir / f"_staging_{batch_id}"
    if staging_dir.exists():
        _delete_staging_dir(clipper_dir, batch_id)
        log.info("cleaned up staging dir: %s", staging_dir)

    return {
        "job_id": job_id,
        "clips": results,
        "ok_count": sum(1 for r in results if r.get("ok")),
        "total": len(results),
    }


# ── Job state for process-batch (polling pattern) ───────────────────────
# In-memory source of truth, mirrored to disk so jobs survive container restarts
# and Railway deploys. State is tiny (<100KB), so full-file atomic writes are fine.

_batch_jobs: dict[str, dict] = {}
_JOBS_LOADED = False


def _job_state_path(project: str, job_id: str) -> Path:
    return _get_clipper_dir(project) / job_id / "_state.json"


def _persist_job(job: dict) -> None:
    """Write current job state to disk atomically. Best-effort — never raises."""
    try:
        project = job.get("_project")
        job_id = job.get("job_id")
        if not project or not job_id:
            return
        path = _job_state_path(project, job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Don't serialize transient runtime refs
        serialisable = {k: v for k, v in job.items() if not k.startswith("_")}
        # atomic_save does tmp + flush + fsync + os.replace: a crash mid-write
        # can't leave a truncated/partial file.
        atomic_save(path, serialisable)
    except Exception as e:
        log.warning("failed to persist job %s: %s", job.get("job_id"), e)


def _load_jobs_from_disk() -> None:
    """Rehydrate _batch_jobs from every projects/*/clips/*/_state.json."""
    global _JOBS_LOADED
    if _JOBS_LOADED:
        return
    _JOBS_LOADED = True
    try:
        for state_file in PROJECTS_DIR.glob("*/clips/*/_state.json"):
            try:
                data = atomic_load(state_file, default={})
                jid = data.get("job_id")
                if not jid:
                    continue
                # Any job still marked "running" when we load must have been
                # interrupted by a restart — flip to "interrupted" so the UI
                # can show a clean error instead of a spinner.
                if data.get("status") == "running":
                    data["status"] = "interrupted"
                    data["error"] = data.get("error") or "Server restarted mid-job — clips may be incomplete"
                # Remember project so future persists find the right path
                data["_project"] = state_file.parent.parent.parent.name
                _batch_jobs[jid] = data
            except Exception as e:
                log.warning("skipping bad job state %s: %s", state_file, e)
        if _batch_jobs:
            log.info("rehydrated %d batch jobs from disk", len(_batch_jobs))
    except Exception as e:
        log.warning("job rehydrate scan failed: %s", e)


@router.post("/process-batch")
async def process_batch(body: dict):
    """Start a clip batch job in the background. Returns job_id immediately.
    Poll GET /process-batch/{job_id} for progress — no SSE, no timeouts.
    """
    project = body.get("project", "quick-test")
    raw_batch_id = body.get("batch_id", "")
    batch_id = _validate_batch_id(raw_batch_id) if raw_batch_id else ""
    try:
        clip_length = float(body.get("clip_length", 7))
    except (TypeError, ValueError):
        raise HTTPException(400, "clip_length must be a number")
    sources = body.get("sources", [])

    if not sources:
        raise HTTPException(400, "No sources provided")
    if not math.isfinite(clip_length) or clip_length < 1:
        raise HTTPException(400, "clip_length must be a finite number >= 1 second")

    job_id = _make_clip_job_id(project)

    # Confine every source before any job row, directory, clip or R2 upload is
    # created: an arbitrary volume path would otherwise be clipped into the
    # publicly served clips tree.
    clipper_dir = _get_clipper_dir(project)
    confined_sources = [
        _confined_clip_source(clipper_dir, src.get("path") if isinstance(src, dict) else None)
        for src in sources
    ]

    # Pre-calculate total clips
    total_clips = 0
    for src, confined in zip(sources, confined_sources):
        trim_start = float(src.get("trim_start", 0))
        trim_end = float(src.get("trim_end", 0))
        trim_duration = trim_end - trim_start
        if not confined.exists() or trim_duration < 0.5:
            total_clips += 1
        else:
            total_clips += max(1, math.floor(trim_duration / clip_length))

    _load_jobs_from_disk()
    sanitized = sanitize_project_name(project)
    _batch_jobs[job_id] = {
        "job_id": job_id,
        "status": "running",
        "clip": 0,
        "total": total_clips,
        "source": "",
        "clips": [],
        "ok_count": 0,
        "clip_length": clip_length,
        "error": None,
        "_project": sanitized,
    }
    _persist_job(_batch_jobs[job_id])

    asyncio.create_task(_run_batch_job(job_id, project, batch_id, clip_length, sources))

    return {"job_id": job_id, "total_clips": total_clips}


@router.get("/process-batch/{job_id}")
async def poll_batch(job_id: str):
    """Poll a clip batch job for progress. Returns current state."""
    _load_jobs_from_disk()
    job = _batch_jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    # Don't leak internal runtime refs
    return {k: v for k, v in job.items() if not k.startswith("_")}


async def _run_batch_job(
    job_id: str,
    project: str,
    batch_id: str,
    clip_length: float,
    sources: list[dict],
):
    """Background task: process all clips, update _batch_jobs in-memory state."""
    job = _batch_jobs[job_id]
    clipper_dir = _get_clipper_dir(project)
    job_dir = _clip_job_path(clipper_dir, job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    sanitized = sanitize_project_name(project)

    try:
        source_plans: list[dict] = []
        for src_idx, src in enumerate(sources):
            # Re-check here as well: this job outlives the request that created
            # it, and a source that moves outside the clip directory between
            # admission and execution must not be read.
            try:
                source = _confined_clip_source(clipper_dir, src.get("path"))
            except HTTPException:
                source = None
            trim_start = float(src.get("trim_start", 0))
            trim_end = float(src.get("trim_end", 0))
            trim_duration = trim_end - trim_start
            if source is None or not source.exists() or trim_duration < 0.5:
                source_plans.append({
                    "skip": True, "src_idx": src_idx, "src": src, "source": source,
                })
                continue
            num = max(1, math.floor(trim_duration / clip_length))
            source_plans.append({
                "skip": False, "src_idx": src_idx, "src": src,
                "source": source, "trim_start": trim_start, "trim_end": trim_end,
                "trim_duration": trim_duration, "num_clips": num,
            })

        results: list[dict] = []
        clip_counter = 0

        for plan in source_plans:
            src = plan["src"]
            src_idx = plan["src_idx"]
            source_name = src.get("original_name", f"source_{src_idx}")

            if plan.get("skip"):
                clip_counter += 1
                skipped_source = plan.get("source")
                if skipped_source is None:
                    error = "Source path outside the clipper directory"
                elif not skipped_source.exists():
                    error = "Source not found"
                else:
                    error = "Trim too short"
                results.append({"index": clip_counter - 1, "ok": False, "error": error})
                job["clip"] = clip_counter
                job["clips"] = list(results)
                continue

            source = plan["source"]
            trim_start = plan["trim_start"]
            num_clips = plan["num_clips"]
            actual_clip_len = min(clip_length, plan["trim_duration"])

            try:
                info = await _get_video_info(source)
            except Exception:
                info = {"width": 1080, "height": 1920}

            for c in range(num_clips):
                clip_counter += 1
                clip_start = trim_start + c * actual_clip_len
                clip_name = f"clip_{clip_counter:03d}.mp4"
                clip_path = job_dir / clip_name

                job["clip"] = clip_counter
                job["source"] = source_name

                ok = await _clip_segment(
                    source, clip_path, clip_start, actual_clip_len,
                    info["width"], info["height"],
                )

                thumb_name = f"thumb_{clip_counter:03d}.jpg"
                thumb_path = job_dir / thumb_name
                if ok:
                    await _generate_thumbnail(clip_path, thumb_path, seek=actual_clip_len * 0.3)

                # Mirror clip + thumb to R2 for durable downloads (bypasses edge proxy).
                r2_key: Optional[str] = None
                if ok and r2.is_configured():
                    try:
                        r2_key = r2.clip_key(sanitized, job_id, clip_name)
                        await asyncio.to_thread(r2.upload_from_path, r2_key, clip_path, "video/mp4")
                        if thumb_path.exists():
                            await asyncio.to_thread(
                                r2.upload_from_path,
                                r2.clip_key(sanitized, job_id, thumb_name),
                                thumb_path,
                                "image/jpeg",
                            )
                    except Exception as e:
                        log.warning("r2 upload failed for clip %s: %s", clip_name, e)
                        r2_key = None  # fall back to local URL

                result = {
                    "index": clip_counter - 1,
                    "name": clip_name,
                    "source_name": source_name,
                    "ok": ok,
                    "url": f"/projects/{sanitized}/clips/{job_id}/{clip_name}" if ok else None,
                    "thumb_url": f"/projects/{sanitized}/clips/{job_id}/{thumb_name}" if ok else None,
                    "r2_key": r2_key,
                    "start": round(clip_start, 2),
                    "duration": round(actual_clip_len, 2),
                }
                results.append(result)
                job["clips"] = list(results)
                job["ok_count"] = sum(1 for r in results if r.get("ok"))
                _persist_job(job)

                log.info("  clip %d/%d: %.1f+%.1fs → %s (%s)",
                         clip_counter, job["total"], clip_start, actual_clip_len, clip_name, "ok" if ok else "FAIL")

        job["status"] = "complete"
        job["clips"] = results
        job["ok_count"] = sum(1 for r in results if r.get("ok"))
        _persist_job(job)
        log.info("batch COMPLETE: %s — %d/%d clips ok", job_id, job["ok_count"], job["total"])

    except Exception as e:
        log.error("batch FAILED: %s — %s", job_id, e)
        import traceback
        traceback.print_exc()
        job["status"] = "error"
        job["error"] = str(e)
        _persist_job(job)

    finally:
        # The staging dir holds every uploaded source video for the batch -- the
        # largest set this module writes. Its cleanup used to sit inside the try
        # above, just before `status = "complete"`, so ANY failure in the clip
        # loop skipped it and stranded the sources for good: `delete_clipper_job`
        # removes `clipper_dir/<job_id>`, never `clipper_dir/_staging_<batch_id>`,
        # so an operator who sees a failed job and deletes it still leaves the
        # bytes behind. A `finally` is the only placement that survives both
        # exits.
        staging_dir = clipper_dir / f"_staging_{batch_id}"
        if staging_dir.exists():
            _delete_staging_dir(clipper_dir, batch_id)


# ── Pipeline for local files ─────────────────────────────────────────

async def _run_pipeline_local(
    job_id: str,
    source_path: Path,
    project: str,
    clip_min: float,
    clip_max: float,
    strategy: str,
):
    """Clip pipeline for an already-uploaded local file (skips download)."""
    t0 = time.time()
    log.info("pipeline-local START job=%s path=%s", job_id[:8], source_path)

    try:
        # Phase 1: Probe video info
        await _safe_send(job_id, "status", {"text": "Analyzing video..."})
        info = await _get_video_info(source_path)
        duration = info["duration"]
        src_w = info["width"]
        src_h = info["height"]
        log.info("video info: %.1fs, %dx%d", duration, src_w, src_h)

        await _safe_send(job_id, "video_info", {
            "duration": duration,
            "width": src_w,
            "height": src_h,
        })

        # Phase 2: Calculate clip segments
        segments = _plan_segments(duration, clip_min, clip_max, strategy)

        total = len(segments)
        log.info("will create %d clips (strategy=%s)", total, strategy)

        clipper_dir = _get_clipper_dir(project)
        # Job IDs arrive from the browser over the socket; resolve the job
        # directory the same way the management routes do so `..`, separators
        # and symlinks can never write clips outside `clips/`.
        job_dir = _clip_job_path(clipper_dir, job_id)

        await _safe_send(job_id, "clip_plan", {"total": total, "segments": [
            {"start": s, "duration": d} for s, d in segments
        ]})

        # Phase 3: Cut clips
        clips: list[dict] = []
        for idx, (start, seg_dur) in enumerate(segments):
            clip_name = f"clip_{idx + 1:03d}.mp4"
            clip_path = job_dir / clip_name
            await _safe_send(job_id, "clipping", {
                "index": idx,
                "total": total,
                "start": round(start, 2),
                "duration": round(seg_dur, 2),
            })

            ok = await _clip_segment(source_path, clip_path, start, seg_dur, src_w, src_h)
            clip_info = {
                "index": idx,
                "name": clip_name,
                "start": round(start, 2),
                "duration": round(seg_dur, 2),
                "ok": ok,
            }
            if ok:
                clip_info["url"] = f"/projects/{sanitize_project_name(project)}/clips/{job_id}/{clip_name}"
            clips.append(clip_info)

            await _safe_send(job_id, "clipped", {
                "index": idx,
                "total": total,
                **clip_info,
            })

        # Phase 4: Complete
        await _safe_send(job_id, "complete", {
            "job_id": job_id,
            "clips": clips,
            "total": total,
            "ok_count": sum(1 for c in clips if c["ok"]),
        })
        log.info("pipeline-local COMPLETE job=%s clips=%d total=%.1fs", job_id[:8], len(clips), time.time() - t0)

    except Exception as e:
        import traceback
        log.error("pipeline-local FAILED job=%s: %s", job_id[:8], e)
        traceback.print_exc()
        await _safe_send(job_id, "error", {"error": str(e)})


# ── WebSocket endpoint ────────────────────────────────────────────────

def _ws_job_id_ok(project: str, job_id: str) -> bool:
    """True when ``job_id`` names a direct clipper child for ``project``.

    The socket carries the same caller-supplied job ID as the REST job routes,
    so it is confined the same way: `..`, path separators and symlinked job
    directories are refused before any pipeline can write clip files.
    """
    try:
        _clip_job_path(_get_clipper_dir(project), job_id)
    except HTTPException:
        log.warning("WS refused invalid clipper job ID %r", job_id)
        return False
    return True


@router.websocket("/ws/{job_id}")
async def websocket_clipper(ws: WebSocket, job_id: str):
    if not ws_authorized(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    log.info("WS connected: %s", job_id[:8])
    _ws_clients.setdefault(job_id, []).append(ws)
    try:
        while True:
            raw = await ws.receive_text()
            msg = json.loads(raw)
            if msg.get("action") == "ping":
                await ws.send_text(json.dumps({"event": "pong"}))
            elif msg.get("action") == "start":
                try:
                    video_url = validate_video_url(msg.get("video_url"))
                    validate_public_video_url(video_url)
                except ValueError as exc:
                    await _send(job_id, "error", {"error": str(exc)})
                    continue
                project = msg.get("project", "quick-test")
                if not _ws_job_id_ok(project, job_id):
                    await _send(job_id, "error", {"error": "Invalid clipper job ID"})
                    continue
                try:
                    clip_min, clip_max = _check_clip_bounds(
                        msg.get("clip_min", 8.0), msg.get("clip_max", 15.0),
                    )
                except ValueError as e:
                    await _send(job_id, "error", {"error": str(e)})
                    continue
                asyncio.create_task(
                    _run_pipeline(
                        job_id,
                        video_url,
                        project,
                        clip_min,
                        clip_max,
                        msg.get("strategy", "sequential"),
                    )
                )
            elif msg.get("action") == "start_local":
                project = msg.get("project", "quick-test")
                if not _ws_job_id_ok(project, job_id):
                    await _send(job_id, "error", {"error": "Invalid clipper job ID"})
                    continue
                try:
                    clip_min, clip_max = _check_clip_bounds(
                        msg.get("clip_min", 8.0), msg.get("clip_max", 15.0),
                    )
                except ValueError as e:
                    await _send(job_id, "error", {"error": str(e)})
                    continue
                clipper_dir = _get_clipper_dir(project)
                try:
                    source = _confined_clip_source(clipper_dir, msg.get("source_path"))
                except HTTPException:
                    await _send(job_id, "error", {
                        "error": "Source path must be inside the clipper directory",
                    })
                    continue
                if not source.exists():
                    await _send(job_id, "error", {"error": "Uploaded file not found on server"})
                else:
                    asyncio.create_task(
                        _run_pipeline_local(
                            job_id,
                            source,
                            project,
                            clip_min,
                            clip_max,
                            msg.get("strategy", "sequential"),
                        )
                    )
    except WebSocketDisconnect:
        log.info("WS disconnected: %s", job_id[:8])
    finally:
        clients = _ws_clients.get(job_id, [])
        if ws in clients:
            clients.remove(ws)


# ── REST endpoints ────────────────────────────────────────────────────

@router.get("/jobs")
async def list_clipper_jobs(project: str = Query(default="quick-test")):
    clipper_dir = _get_clipper_dir(project)
    jobs: list[dict] = []

    for job_dir in sorted(clipper_dir.iterdir(), reverse=True):
        if not job_dir.is_dir() or job_dir.name == "__pycache__":
            continue
        clips = sorted(job_dir.glob("clip_*.mp4"))
        if not clips:
            continue
        sanitized = sanitize_project_name(project)
        meta_path = job_dir / "job_meta.json"
        meta_label = None
        if meta_path.exists():
            try:
                meta_label = json.loads(meta_path.read_text(encoding="utf-8")).get("label")
            except Exception:
                pass
        jobs.append({
            "job_id": job_dir.name,
            "label": meta_label,
            "clip_count": len(clips),
            "clips": [
                {
                    "name": c.name,
                    "url": f"/projects/{sanitized}/clips/{job_dir.name}/{c.name}",
                    "thumb_url": f"/projects/{sanitized}/clips/{job_dir.name}/{c.stem}_thumb.jpg"
                        if (job_dir / f"{c.stem}_thumb.jpg").exists()
                        else f"/projects/{sanitized}/clips/{job_dir.name}/thumb_{c.stem.split('_')[-1]}.jpg"
                        if (job_dir / f"thumb_{c.stem.split('_')[-1]}.jpg").exists()
                        else None,
                }
                for c in clips
            ],
        })

    return {"jobs": jobs}


@router.patch("/jobs/{job_id}/rename")
async def rename_clipper_job(job_id: str, body: dict, project: str = Query(default="quick-test")):
    """Rename a clipper job by writing/updating a meta sidecar."""
    new_label = (body.get("label") or "").strip()
    if not new_label:
        return JSONResponse({"error": "Label is required"}, status_code=400)
    clipper_dir = _get_clipper_dir(project)
    job_dir = _clip_job_path(clipper_dir, job_id)
    if not job_dir.exists():
        raise HTTPException(404, "Job not found")
    meta_path = job_dir / "job_meta.json"
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    meta["label"] = new_label
    atomic_save(meta_path, meta)
    return {"ok": True, "label": new_label}


@router.delete("/jobs/{job_id}")
async def delete_clipper_job(job_id: str, project: str = Query(default="quick-test")):
    clipper_dir = _get_clipper_dir(project)
    job_dir = _clip_job_path(clipper_dir, job_id)

    if not job_dir.exists() or not job_dir.is_dir():
        raise HTTPException(404, "Job not found")

    safe_rmtree(job_dir)
    log.info("deleted job %s", job_id[:8])
    return {"deleted": True, "job_id": job_id}


@router.get("/jobs/{job_id}/download-all")
async def download_all_clips(job_id: str, project: str = Query(default="quick-test")):
    """Return presigned R2 URLs for every clip so the browser can download
    directly from R2 (bypasses the Railway edge proxy and its 5-minute ceiling).

    Falls back to a server-built ZIP if R2 is not configured or clips weren't
    mirrored — keeps the endpoint working in local dev / pre-R2 jobs.
    """
    clipper_dir = _get_clipper_dir(project)
    job_dir = _clip_job_path(clipper_dir, job_id)

    if not job_dir.exists():
        raise HTTPException(404, "Job not found")

    clips = sorted(job_dir.glob("clip_*.mp4"))
    if not clips:
        raise HTTPException(404, "No clips found")

    sanitized = sanitize_project_name(project)

    if r2.is_configured():
        urls = []
        missing_in_r2: list[Path] = []
        for clip in clips:
            key = r2.clip_key(sanitized, job_id, clip.name)
            if r2.head(key):
                urls.append({
                    "name": clip.name,
                    "url": r2.presign_get(key, download_as=clip.name),
                    "size": clip.stat().st_size,
                })
            else:
                missing_in_r2.append(clip)

        # Backfill any clips missing from R2 (older jobs from before mirroring).
        for clip in missing_in_r2:
            try:
                key = r2.clip_key(sanitized, job_id, clip.name)
                await asyncio.to_thread(r2.upload_from_path, key, clip, "video/mp4")
                urls.append({
                    "name": clip.name,
                    "url": r2.presign_get(key, download_as=clip.name),
                    "size": clip.stat().st_size,
                })
            except Exception as e:
                log.warning("r2 backfill upload failed for %s: %s", clip.name, e)

        if urls:
            return {"mode": "r2", "job_id": job_id, "clips": urls}

    # Fallback: server-built ZIP (pre-R2 behaviour).
    zip_path = job_dir / "clips.zip"
    with ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for clip in clips:
            zf.write(clip, clip.name)

    return FileResponse(
        zip_path,
        media_type="application/zip",
        filename=f"{job_id}.zip",
    )


# ── yt-dlp cookies management ────────────────────────────────────────
# Lets ops upload a cookies.txt to the Railway volume without redeploying.

def _cookies_volume_path() -> Path:
    import os
    base = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "")
    if base and Path(base).exists():
        return Path(base) / "cookies.txt"
    return Path(__file__).resolve().parent.parent / "cookies.txt"


@router.get("/cookies/status")
async def cookies_status():
    """Report which yt-dlp cookies source is currently active, if any."""
    import os
    from scraper.frame_extractor import get_cookies_path

    path = get_cookies_path()
    volume_path = _cookies_volume_path()

    source = None
    if path is not None:
        if os.getenv("YTDLP_COOKIES_FILE") and str(path) == os.getenv("YTDLP_COOKIES_FILE"):
            source = "env:YTDLP_COOKIES_FILE"
        elif path.name.startswith("ytdlp_cookies_") and "/tmp" in str(path):
            source = "env:YTDLP_COOKIES"
        elif path == volume_path:
            source = "volume"
        else:
            source = "cwd"

    return {
        "configured": path is not None,
        "source": source,
        "path": str(path) if path else None,
        "size_bytes": path.stat().st_size if path and path.exists() else 0,
        "volume_path": str(volume_path),
        "volume_writable": volume_path.parent.exists(),
    }


@router.post("/cookies")
async def cookies_upload(file: UploadFile = File(...)):
    """Upload a Netscape-format cookies.txt to the persistent volume.

    Replaces any existing file. Takes effect immediately for new downloads.
    """
    from scraper.frame_extractor import reset_cookies_cache

    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Empty file")
    if len(raw) > 2 * 1024 * 1024:
        raise HTTPException(400, "File too large (max 2MB)")

    # Light sanity check — Netscape format starts with "# Netscape" header
    # or has tab-separated cookie lines. Accept both; just verify it's text.
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise HTTPException(400, "File must be UTF-8 text (Netscape cookies.txt)")
    if "\t" not in text and not text.lstrip().startswith("#"):
        raise HTTPException(400, "Does not look like a Netscape cookies.txt file")

    dest = _cookies_volume_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".txt.tmp")
    tmp.write_bytes(raw)
    tmp.replace(dest)
    reset_cookies_cache()

    return {"ok": True, "path": str(dest), "size_bytes": dest.stat().st_size}


@router.delete("/cookies")
async def cookies_delete():
    """Remove the cookies.txt from the volume. Env-var sources are unaffected."""
    from scraper.frame_extractor import reset_cookies_cache

    dest = _cookies_volume_path()
    existed = dest.exists()
    if existed:
        dest.unlink()
    reset_cookies_cache()
    return {"ok": True, "deleted": existed}
