"""Recreate router — extract frames from TikTok videos, remove burned-in text."""

import asyncio
import base64
import json
import logging
import os
import hashlib
import re
import tempfile
import time
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from project_manager import get_project_recreate_dir
from services.ws_auth import ws_authorized
from services.fsutil import safe_rmtree
from services.generation_recovery import runner_lock
from services.video_urls import validate_public_video_url, validate_video_url

log = logging.getLogger("recreate")
log.setLevel(logging.DEBUG)
if not log.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("[recreate] %(levelname)s  %(message)s"))
    log.addHandler(_h)

# ── OpenAI client (lazy singleton, same pattern as caption_extractor) ─
_openai_client = None


def _get_openai():
    global _openai_client
    if _openai_client is None:
        from openai import AsyncOpenAI
        key = (os.getenv("OPENAI_API_KEY") or "").strip()
        if not key:
            raise RuntimeError("OPENAI_API_KEY not set")
        _openai_client = AsyncOpenAI(api_key=key)
        log.info("OpenAI client initialized (key len=%d)", len(key))
    return _openai_client

router = APIRouter()

_RECREATE_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")


def _safe_recreate_job_dir(project: str, job_id: str) -> Path:
    """Confine untrusted REST/WS job ids to one real recreate child."""
    if not _RECREATE_JOB_ID.fullmatch(job_id):
        raise ValueError("Invalid recreate job id")
    root = get_project_recreate_dir(project).resolve()
    candidate = root / job_id
    if candidate.is_symlink():
        raise ValueError("Recreate job symlink is not allowed")
    target = candidate.resolve()
    if target.parent != root:
        raise ValueError("Recreate job escapes its project")
    return target


# ── WebSocket client registry ────────────────────────────────────────
_ws_clients: dict[str, list[WebSocket]] = {}
# Retain tasks across disconnects and claim each id before yielding.
_running_jobs: dict[str, asyncio.Task] = {}


async def _send(job_id: str, event: str, data: dict):
    """Broadcast a JSON event to all WebSocket clients for this job."""
    clients = _ws_clients.get(job_id, [])
    # Truncate base64 fields for logging
    log_data = {k: (f"{v[:40]}..." if isinstance(v, str) and len(v) > 50 else v) for k, v in data.items()}
    log.debug("_send(%s): event=%s, clients=%d, data_keys=%s", job_id[:8], event, len(clients), list(log_data.keys()))
    msg = json.dumps({"event": event, **data})
    # Iterate over a copy and guard removals: concurrent _safe_send calls
    # (the pipeline broadcasts per phase/frame) may both mark the same dead
    # socket, and the handler's finally-block removes it too, so a plain
    # `clients.remove(ws)` on an already-removed socket would raise
    # ValueError and abort the caller.
    dead: list[WebSocket] = []
    for ws in list(clients):
        try:
            await ws.send_text(msg)
        except Exception as e:
            log.warning("_send failed for client: %s", e)
            dead.append(ws)
    for ws in dead:
        if ws in clients:
            clients.remove(ws)


async def _safe_send(job_id: str, event: str, data: dict):
    """Broadcast without letting a client failure kill the pipeline.

    A disconnected browser must not abort the recreate run: one bad socket
    (or a send that raises for any other reason) is logged and skipped so the
    rest of the pipeline runs on and the frames are still written.
    """
    try:
        await _send(job_id, event, data)
    except Exception as e:
        log.warning("send failed job=%s event=%s: %s", job_id[:8], event, e)


def _image_to_data_uri(path: Path) -> str:
    """Convert an image file to a base64 data URI string."""
    data = path.read_bytes()
    b64 = base64.b64encode(data).decode()
    ext = path.suffix.lower().lstrip(".")
    mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}.get(
        ext, "image/png"
    )
    log.debug("_image_to_data_uri: %s → %d bytes, %d chars b64", path.name, len(data), len(b64))
    return f"data:{mime};base64,{b64}"


async def _get_video_duration(video_path: Path) -> float:
    """Run ffprobe to get video duration in seconds."""
    log.debug("ffprobe: %s", video_path)
    proc = await asyncio.create_subprocess_exec(
        "ffprobe",
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(video_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        err_msg = stderr.decode(errors='replace')[:300]
        log.error("ffprobe failed (rc=%d): %s", proc.returncode, err_msg)
        raise RuntimeError(f"ffprobe failed: {err_msg}")
    duration = float(stdout.decode().strip())
    log.info("ffprobe: duration=%.2fs", duration)
    return duration


# Stable cross-process claim follows the validated real project child.
def _job_lock_id(job_dir: Path) -> str:
    return "recreate-" + hashlib.sha256(str(job_dir.resolve()).encode()).hexdigest()


def _retired_receipt_path(job_dir: Path) -> Path:
    # The dot directory is outside the accepted job-ID alphabet.
    parent = job_dir.parent / ".paid-receipts"
    if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
        raise ValueError("Invalid paid receipt directory")
    if parent.resolve().parent != job_dir.parent.resolve():
        raise ValueError("Paid receipt directory escapes its project")
    return parent / (job_dir.name + ".json")


# ── Pipeline ─────────────────────────────────────────────────────────


def _persist_recreate_receipt(path: Path, record: dict) -> None:
    """Commit a private original-attempt receipt before the paid request."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp = tempfile.mkstemp(prefix=".lama-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(record, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


async def _remove_text_with_retry(
    image_b64: str, client: httpx.AsyncClient, label: str,
    receipt_path: Path,
) -> str:
    """Resume one original LaMa attempt; never resubmit an ambiguous create."""
    from providers.replicate import remove_text
    from services.generation_recovery import PredictionCheckpoint, runner_lock

    # The kernel lock serializes same-job retries across workers. Receipt
    # presence alone is never treated as an active owner.
    with runner_lock(receipt_path, label.replace(" ", "-")) as acquired:
        if not acquired:
            raise RuntimeError(f"Text removal already running for {label}")
        try:
            if receipt_path.is_symlink():
                raise ValueError("Receipt symlink is not allowed")
            exists = receipt_path.exists()
            record = json.loads(receipt_path.read_text()) if exists else None
            if exists and (not isinstance(record, dict) or not record):
                raise ValueError("Invalid existing LaMa receipt")
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Cannot read original LaMa receipt for {label}") from exc
        checkpoint = PredictionCheckpoint(
            record, lambda value: _persist_recreate_receipt(receipt_path, value)
        )
        return await remove_text(image_b64, client=client, checkpoint=checkpoint)


async def _download_cleaned_image(
    client: httpx.AsyncClient, url: str, dest: Path, label: str,
) -> None:
    """Download a cleaned image from Replicate CDN with retry."""
    for attempt in range(1, 4):
        try:
            resp = await client.get(url, timeout=60)
            resp.raise_for_status()
            # A failed/restarted GET must not leave a partial file that the
            # job listing treats as a finished clean frame.
            from io import BytesIO
            from PIL import Image
            with Image.open(BytesIO(resp.content)) as image:
                image.verify()
            fd, temp = tempfile.mkstemp(prefix=".clean-", dir=dest.parent)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(resp.content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, dest)
                directory = os.open(dest.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)
            return
        except Exception as e:
            log.warning("download %s attempt %d failed: %s", label, attempt, e)
            if attempt < 3:
                await asyncio.sleep(2)
    raise RuntimeError(f"Failed to download cleaned {label} from {url[:80]}")


async def _run_pipeline(job_id: str, video_url: str, project: str):
    """Hold one stable kernel claim across all job writes and paid submissions."""
    try:
        job_dir = _safe_recreate_job_dir(project, job_id)
        with runner_lock(job_dir.parent / ".recreate-lock-anchor", _job_lock_id(job_dir)) as acquired:
            if not acquired:
                await _safe_send(job_id, "error", {"error": "Recreate job already running"})
                return
            if _retired_receipt_path(job_dir).exists() or _retired_receipt_path(job_dir).is_symlink():
                await _safe_send(job_id, "error", {"error": "Recreate job ID already retired"})
                return
            await _run_pipeline_owned(job_id, video_url, project)
    except ValueError as exc:
        await _safe_send(job_id, "error", {"error": str(exc)})


async def _run_pipeline_owned(job_id: str, video_url: str, project: str):
    """Download video, extract first/last frames, remove text from each."""
    from scraper.frame_extractor import download_video, extract_frame

    t0 = time.time()
    log.info("pipeline START job=%s url=%s project=%s", job_id[:8], video_url[:80], project)

    try:
        job_dir = _safe_recreate_job_dir(project, job_id)
    except ValueError as exc:
        await _safe_send(job_id, "error", {"error": str(exc)})
        return
    if _retired_receipt_path(job_dir).exists() or _retired_receipt_path(job_dir).is_symlink():
        await _safe_send(job_id, "error", {"error": "Recreate job ID already retired"})
        return
    job_dir.mkdir(parents=True, exist_ok=True)

    try:
        # Phase 1: Download video
        t1 = time.time()
        await _safe_send(job_id, "downloading", {"text": "Downloading video..."})
        video_path = job_dir / "source_video.mp4"
        first_frame = job_dir / "first_frame_original.jpg"
        last_frame = job_dir / "last_frame_original.jpg"
        has_paid_receipt = any(
            (job_dir / name).exists() or (job_dir / name).is_symlink()
            for name in ("first_lama_receipt.json", "last_lama_receipt.json")
        )
        if has_paid_receipt:
            # Preserve exact original pixels for the known paid attempt. A
            # changed source URL must never replace the frame under its receipt.
            if any(not path.is_file() or path.is_symlink()
                   for path in (first_frame, last_frame)):
                raise RuntimeError("Original recreate frames unavailable; reconcile paid attempt")
        else:
            try:
                await asyncio.wait_for(download_video(video_url, video_path), timeout=120)
            except asyncio.TimeoutError:
                raise RuntimeError("Video download timed out after 2 minutes. Try a shorter video or check the URL.")
        if not has_paid_receipt and (not video_path.exists() or video_path.is_symlink() or video_path.stat().st_size < 1000):
            raise RuntimeError("Video download failed — file is empty or missing. Check if the URL is accessible.")
        log.info("phase1 source: %.1fs, resume=%s", time.time() - t1, has_paid_receipt)

        # Phase 2: Extract first and last frames
        t2 = time.time()
        await _safe_send(job_id, "extracting_frames", {"text": "Extracting frames..."})
        duration = None
        if not has_paid_receipt:
            try:
                duration = await _get_video_duration(video_path)
            except Exception as e:
                raise RuntimeError(f"Could not read video duration — file may be corrupted: {e}")
            await extract_frame(video_path, first_frame, timestamp=0.0)
            if not first_frame.exists():
                raise RuntimeError("Failed to extract first frame from video")

            last_ts = max(0.0, duration - 0.1)
            await extract_frame(video_path, last_frame, timestamp=last_ts)
            if not last_frame.exists():
                raise RuntimeError("Failed to extract last frame from video")

        first_b64 = _image_to_data_uri(first_frame)
        last_b64 = _image_to_data_uri(last_frame)
        log.info("phase2 frames: %.1fs, first=%d chars, last=%d chars", time.time() - t2, len(first_b64), len(last_b64))

        await _safe_send(job_id, "frames_ready", {
            "first_frame": first_b64,
            "last_frame": last_b64,
            "duration": duration,
        })

        # Phase 3: Remove text from each frame (local mask + LaMa inpainting)
        t3 = time.time()
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=15)) as client:
            # First frame
            await _safe_send(job_id, "removing_text", {
                "text": "Removing text from first frame (attempt 1)...",
            })
            log.debug("remove_text: first frame (%d chars)", len(first_b64))
            first_clean_url = await _remove_text_with_retry(first_b64, client, "first frame", job_dir / "first_lama_receipt.json")
            log.info("remove_text: first frame done → %s", first_clean_url[:120] if first_clean_url else "None")

            await _safe_send(job_id, "status", {"text": "Downloading cleaned first frame..."})
            first_clean_path = job_dir / "first_frame_clean.png"
            await _download_cleaned_image(client, first_clean_url, first_clean_path, "first frame")
            first_clean_b64 = _image_to_data_uri(first_clean_path)

            # Last frame
            await _safe_send(job_id, "removing_text", {
                "text": "Removing text from last frame...",
            })
            log.debug("remove_text: last frame (%d chars)", len(last_b64))
            last_clean_url = await _remove_text_with_retry(last_b64, client, "last frame", job_dir / "last_lama_receipt.json")
            log.info("remove_text: last frame done → %s", last_clean_url[:120] if last_clean_url else "None")

            await _safe_send(job_id, "status", {"text": "Downloading cleaned last frame..."})
            last_clean_path = job_dir / "last_frame_clean.png"
            await _download_cleaned_image(client, last_clean_url, last_clean_path, "last frame")
            last_clean_b64 = _image_to_data_uri(last_clean_path)

            log.info("phase3 text removal: %.1fs, first_clean=%d chars, last_clean=%d chars", time.time() - t3, len(first_clean_b64), len(last_clean_b64))

            await _safe_send(job_id, "text_removed", {
                "first_clean": first_clean_b64,
                "last_clean": last_clean_b64,
            })

        # Phase 4: Complete — send all base64 images so frontend can display them
        await _safe_send(job_id, "complete", {
            "job_id": job_id,
            "first_original": first_b64,
            "last_original": last_b64,
            "first_clean": first_clean_b64,
            "last_clean": last_clean_b64,
        })
        log.info("pipeline COMPLETE job=%s total=%.1fs", job_id[:8], time.time() - t0)

    except Exception as e:
        import traceback
        log.error("pipeline FAILED job=%s after %.1fs: %s", job_id[:8], time.time() - t0, e)
        traceback.print_exc()
        try:
            await _safe_send(job_id, "error", {"error": str(e)})
        except Exception:
            log.error("Failed to send error event to WebSocket")


# ── Prompt generation ─────────────────────────────────────────────────

_PROMPT_GEN_SYSTEM = (
    "You are a video generation prompt writer. You will receive the first and "
    "last frames of a short TikTok-style video. Write one plain, minimal "
    "image-to-video prompt that follows the frames. Keep it under 30 words. "
    "Name only the main subject, simple camera motion, and implied action. "
    "Avoid style stacks, hashtags, brand names, creator names, emotions, "
    "marketing language, and detailed scene invention. Do NOT mention "
    "'first frame' or 'last frame'. Output ONLY the prompt text."
)


class GeneratePromptRequest(BaseModel):
    first_frame: str
    last_frame: str


_MAX_FRAME_DATA_URI_CHARS = 10 * 1024 * 1024
_FRAME_DATA_URI = re.compile(r"data:image/(png|jpeg|webp);base64,", re.IGNORECASE)


def _validate_frame_data_uri(label: str, uri: str) -> None:
    """Bound and type-check one frame data URI before any paid vision call."""
    if len(uri) > _MAX_FRAME_DATA_URI_CHARS:
        log.warning("generate-prompt: %s too large (%d chars)", label, len(uri))
        raise HTTPException(413, f"{label} must be at most {_MAX_FRAME_DATA_URI_CHARS} characters")
    match = _FRAME_DATA_URI.match(uri)
    if not match:
        log.error("generate-prompt: %s is not an allowed data URI (starts with %r)", label, uri[:60])
        raise HTTPException(
            400,
            f"{label} must be a data:image/(png|jpeg|webp);base64,... URI, got: {uri[:60]}...",
        )
    payload = uri[match.end():]
    try:
        base64.b64decode(payload, validate=True)
    except Exception:
        log.error("generate-prompt: %s has invalid base64 (%d chars)", label, len(payload))
        raise HTTPException(400, f"{label} must be valid base64")


@router.post("/generate-prompt")
async def generate_prompt(request: Request, req: GeneratePromptRequest):
    """Use GPT-4o vision to write a video generation prompt from clean frames."""
    content_length = request.headers.get("content-length", "?")
    log.info(
        "generate-prompt: content-length=%s, first_frame=%d chars, last_frame=%d chars",
        content_length, len(req.first_frame), len(req.last_frame),
    )

    if not req.first_frame or not req.last_frame:
        log.warning("generate-prompt: empty frames")
        raise HTTPException(400, "Both first_frame and last_frame are required")

    # Validate data URI format, MIME, size and base64 before any provider work
    for label, uri in [("first_frame", req.first_frame), ("last_frame", req.last_frame)]:
        _validate_frame_data_uri(label, uri)

    try:
        client = _get_openai()
    except RuntimeError as e:
        log.error("generate-prompt: OpenAI client init failed: %s", e)
        raise HTTPException(500, str(e))

    try:
        t0 = time.time()
        log.info("generate-prompt: calling OpenAI gpt-4o ...")
        resp = await client.chat.completions.create(
            model="gpt-4o",
            messages=[
                {"role": "system", "content": _PROMPT_GEN_SYSTEM},
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": req.first_frame}},
                        {"type": "image_url", "image_url": {"url": req.last_frame}},
                        {
                            "type": "text",
                            "text": "Write a video generation prompt for recreating this video.",
                        },
                    ],
                },
            ],
            max_tokens=300,
            temperature=0.7,
        )
        prompt = resp.choices[0].message.content.strip()
        log.info(
            "generate-prompt: OK in %.1fs, tokens=%s, prompt=%r",
            time.time() - t0,
            getattr(resp.usage, "total_tokens", "?"),
            prompt[:80],
        )
        return {"prompt": prompt}
    except Exception as e:
        import traceback
        log.error("generate-prompt: OpenAI call FAILED: %s", e)
        traceback.print_exc()
        detail = str(e)
        if hasattr(e, "status_code"):
            detail = f"OpenAI API error ({e.status_code}): {detail}"
        raise HTTPException(502, detail)


# ── WebSocket endpoint ────────────────────────────────────────────────


@router.websocket("/ws/{job_id}")
async def websocket_recreate(ws: WebSocket, job_id: str):
    """WebSocket endpoint for real-time recreate pipeline progress."""
    if not ws_authorized(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        _safe_recreate_job_dir("quick-test", job_id)
    except ValueError:
        await ws.close(code=1008)
        return
    log.info("WS connected: %s", job_id[:8])
    _ws_clients.setdefault(job_id, []).append(ws)
    try:
        while True:
            raw = await ws.receive_text()
            msg = json.loads(raw)
            log.info("WS received: action=%s", msg.get("action"))
            if msg.get("action") == "ping":
                await ws.send_text(json.dumps({"event": "pong"}))
            elif msg.get("action") == "start":
                try:
                    video_url = validate_video_url(msg.get("video_url"))
                    validate_public_video_url(video_url)
                except ValueError as exc:
                    await _send(job_id, "error", {"error": str(exc)})
                    continue
                if job_id in _running_jobs:
                    continue
                task = asyncio.create_task(
                    _run_pipeline(
                        job_id,
                        video_url,
                        msg.get("project", "quick-test"),
                    )
                )
                _running_jobs[job_id] = task
                task.add_done_callback(lambda _task: _running_jobs.pop(job_id, None))
    except WebSocketDisconnect:
        log.info("WS disconnected: %s", job_id[:8])
    finally:
        clients = _ws_clients.get(job_id, [])
        if ws in clients:
            clients.remove(ws)


# ── REST endpoints ────────────────────────────────────────────────────


DEFAULT_JOBS_LIMIT = 50


def _job_mtime(job_dir: Path) -> float:
    try:
        return job_dir.stat().st_mtime
    except OSError:
        return 0.0


def _scan_recreate_jobs(project: str, limit: int) -> list[dict]:
    """Scan one project's recreate directory for listable jobs, newest first.

    Synchronous and file-bound on purpose: the async route runs it in a worker
    thread via asyncio.to_thread, so reading multi-megabyte frames and base64
    encoding them never blocks the event loop. ``limit`` keeps the response
    bounded: only that many newest jobs are returned.
    """
    recreate_dir = get_project_recreate_dir(project)
    if not recreate_dir.exists():
        return []

    jobs: list[dict] = []
    for job_dir in sorted(recreate_dir.iterdir(), key=_job_mtime, reverse=True):
        try:
            if _safe_recreate_job_dir(project, job_dir.name) != job_dir.resolve():
                continue
        except ValueError:
            continue
        if not job_dir.is_dir() or job_dir.is_symlink():
            continue

        # A job is visible once it has any extracted frame. Jobs that completed
        # the clean stage are "complete"; jobs that have original frames but no
        # cleaned ones failed mid-pipeline and must still surface so the user can
        # see the failure and delete/retry it (otherwise it's silent data loss).
        first_clean = job_dir / "first_frame_clean.png"
        last_clean = job_dir / "last_frame_clean.png"
        first_original = job_dir / "first_frame_original.jpg"
        if ((first_clean.is_symlink() or first_original.is_symlink())
                or not first_clean.exists() and not first_original.exists()):
            continue

        entry: dict = {
            "job_id": job_dir.name,
            "status": (
                "complete"
                if all(path.is_file() and not path.is_symlink()
                       for path in (first_clean, last_clean))
                else "incomplete"
            ),
        }

        # Return base64 data URIs for all available frames
        for key, filename in [
            ("first_original", "first_frame_original.jpg"),
            ("last_original", "last_frame_original.jpg"),
            ("first_clean", "first_frame_clean.png"),
            ("last_clean", "last_frame_clean.png"),
        ]:
            fpath = job_dir / filename
            entry[key] = (
                _image_to_data_uri(fpath)
                if fpath.exists() and not fpath.is_symlink()
                and fpath.resolve().parent == job_dir.resolve()
                else None
            )

        jobs.append(entry)

    return jobs[:limit]


@router.get("/jobs")
async def list_recreate_jobs(
    project: str = Query(default="quick-test"),
    limit: int = Query(default=DEFAULT_JOBS_LIMIT, ge=1, le=200),
):
    """List recreate jobs for a project, newest first, at most ``limit``.

    The directory scan, frame reads and base64 encoding run in a worker thread
    (asyncio.to_thread), never on the event loop thread.
    """
    jobs = await asyncio.to_thread(_scan_recreate_jobs, project, limit)
    log.info("list jobs: project=%s, count=%d", project, len(jobs))
    return {"jobs": jobs}


def _has_unresolved_lama_receipt(job_dir: Path) -> bool:
    """A paid attempt remains durable until its output is downloaded."""
    for name, clean_name in (
        ("first_lama_receipt.json", "first_frame_clean.png"),
        ("last_lama_receipt.json", "last_frame_clean.png"),
    ):
        receipt = job_dir / name
        if not receipt.exists() and not receipt.is_symlink():
            continue
        try:
            if receipt.is_symlink():
                return True
            record = json.loads(receipt.read_text())
            if (not isinstance(record, dict) or record.get("state") != "complete"
                    or not record.get("predictionId") or not record.get("output")
                    or not (job_dir / clean_name).is_file()
                    or (job_dir / clean_name).is_symlink()):
                return True
        except (OSError, ValueError):
            return True
    return False


def _retire_paid_job(job_dir: Path) -> None:
    """Keep original paid identities before removing completed media assets."""
    receipts = {}
    for name in ("first_lama_receipt.json", "last_lama_receipt.json"):
        receipt = job_dir / name
        if receipt.exists():
            receipts[name] = json.loads(receipt.read_text())
    if receipts:
        tombstone = _retired_receipt_path(job_dir)
        if tombstone.is_symlink():
            raise OSError("Recreate tombstone path is a symlink")
        _persist_recreate_receipt(tombstone, {"jobId": job_dir.name, "receipts": receipts})


@router.delete("/jobs/{job_id}")
async def delete_recreate_job(
    job_id: str,
    project: str = Query(default="quick-test"),
):
    """Delete a recreate job and all its files."""
    try:
        job_dir = _safe_recreate_job_dir(project, job_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if not job_dir.exists() or not job_dir.is_dir():
        raise HTTPException(404, "Job not found")

    with runner_lock(job_dir.parent / ".recreate-lock-anchor", _job_lock_id(job_dir)) as acquired:
        if not acquired:
            raise HTTPException(409, "Recreate job is running")
        if _has_unresolved_lama_receipt(job_dir):
            raise HTTPException(409, "Recreate job has an unresolved LaMa attempt")
        try:
            _retire_paid_job(job_dir)
        except (OSError, ValueError) as exc:
            raise HTTPException(500, "Recreate paid receipt could not be retained") from exc
        if not safe_rmtree(job_dir):
            raise HTTPException(500, "Recreate job could not be deleted")
    log.info("deleted job %s", job_id[:8])
    return {"deleted": True, "job_id": job_id}
