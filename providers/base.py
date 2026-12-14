"""Shared utilities for generated video and still-backed video providers."""

import asyncio
import logging
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

log = logging.getLogger("providers")

load_dotenv()

OUTPUT_DIR = Path("output")
OUTPUT_DIR.mkdir(exist_ok=True)

# Provider artifacts are bounded in bytes and total wall time so a hostile or
# broken provider/CDN cannot occupy a job forever or fill the shared volume.
# Two generous defaults; operators may lower either to match their volume.
_DEFAULT_PROVIDER_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024
_DEFAULT_PROVIDER_DOWNLOAD_SECONDS = 30 * 60
# Media-like content types a provider artifact is expected to carry. Absent or
# octet-stream stays allowed (many providers omit or genericize MIME); HTML,
# JSON and plain text indicate an error page, not an artifact.
_PROVIDER_ARTIFACT_REJECT_CONTENT_TYPES = {
    "text/html", "application/json", "text/plain", "application/xml", "text/xml",
}


def _provider_download_limit() -> int:
    raw = os.getenv("CONTENT_LAB_PROVIDER_DOWNLOAD_BYTES", "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value > 0:
            return value
    return _DEFAULT_PROVIDER_DOWNLOAD_BYTES


def _provider_download_deadline() -> float:
    raw = os.getenv("CONTENT_LAB_PROVIDER_DOWNLOAD_SECONDS", "").strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = 0.0
        if math.isfinite(value) and value > 0:
            return value
    return _DEFAULT_PROVIDER_DOWNLOAD_SECONDS


def _reject_provider_artifact_mime(content_type: str) -> None:
    """Fail a provider response whose declared type cannot be a media artifact."""
    base = content_type.split(";", 1)[0].strip().lower()
    if base in _PROVIDER_ARTIFACT_REJECT_CONTENT_TYPES:
        raise RuntimeError("provider_artifact_not_media")


async def download_media(client: httpx.AsyncClient, url: str, dest: Path):
    """Download one provider artifact to a local file, bounded in bytes and time.

    Declared and observed byte ceilings, a monotonic whole-download deadline, a
    ``*.part`` write with fsync/rename, and unconditional partial cleanup mean a
    drip-fed or oversized response cannot outlive the job or leak partial bytes.
    """
    limit = _provider_download_limit()
    deadline = time.monotonic() + _provider_download_deadline()
    partial = dest.with_name(dest.name + ".part")
    partial.unlink(missing_ok=True)
    try:
        async with client.stream("GET", url, timeout=120) as resp:
            resp.raise_for_status()
            _reject_provider_artifact_mime(resp.headers.get("content-type", ""))
            declared = resp.headers.get("content-length")
            if declared is not None:
                try:
                    declared_bytes = int(declared)
                except ValueError:
                    raise RuntimeError("provider_artifact_content_length_invalid")
                if declared_bytes < 0 or declared_bytes > limit:
                    raise RuntimeError("provider_artifact_too_large")
            total = 0
            with partial.open("xb") as f:
                async for chunk in resp.aiter_bytes(8192):
                    if time.monotonic() > deadline:
                        raise RuntimeError("provider_artifact_download_timeout")
                    total += len(chunk)
                    if total > limit:
                        raise RuntimeError("provider_artifact_too_large")
                    f.write(chunk)
                f.flush()
                os.fsync(f.fileno())
        if declared is not None and total != declared_bytes:
            raise RuntimeError("provider_artifact_size_mismatch")
        os.replace(partial, dest)
    finally:
        partial.unlink(missing_ok=True)

# ---------------------------------------------------------------------------
# API keys (all optional -- only configured providers appear in /api/providers)
# ---------------------------------------------------------------------------
API_KEYS = {
    "xai": (os.getenv("XAI_API_KEY") or "").strip() or None,
    "replicate": (os.getenv("REPLICATE_API_TOKEN") or "").strip() or None,
    "openai": (os.getenv("OPENAI_API_KEY") or "").strip() or None,
    # Not a secret: the base URL of a local ComfyUI server enables local engines.
    # Without a reachable server, LOCAL_WORKER_KEY queues jobs for a worker.
    "comfyui": (os.getenv("COMFYUI_URL") or "").strip()
    or ("worker-queue" if (os.getenv("LOCAL_WORKER_KEY") or "").strip() else None),
}

# Providers that always output 16:9 regardless of aspect_ratio setting. Filled
# from the catalog (`landscape_master: True` in providers/__init__.py).
FORCE_LANDSCAPE: set[str] = set()


async def still_to_video(image: Path, dest: Path, duration: int) -> None:
    """Hold one portrait still without motion in a delivery-compatible MP4."""
    bounded_duration = max(1, min(int(duration), 30))
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-loop", "1", "-i", str(image),
        "-t", str(bounded_duration),
        "-vf",
        (
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,fps=30,setsar=1,format=yuv420p"
        ),
        "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-movflags", "+faststart", str(dest),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0 or not dest.is_file() or dest.stat().st_size <= 0:
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg still hold failed: {stderr.decode()[-200:]}")


async def crop_to_vertical(src: Path) -> None:
    """Center-crop a 16:9 video to 9:16 in-place using ffmpeg."""
    tmp = src.with_suffix(".tmp.mp4")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-i",
        str(src),
        "-vf",
        "crop=ih*9/16:ih",
        "-c:a",
        "copy",
        str(tmp),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg crop failed: {stderr.decode()[-200:]}")
    tmp.replace(src)


async def fit_to_vertical(src: Path) -> None:
    """Fit the complete landscape frame inside a vertical blurred canvas.

    Hailuo emits 16:9 only.  A center/left/right crop can never preserve the
    same wide subject in every 9:16 output, so dossier recipes that require a
    complete subject use this framing mode instead.  The foreground is scaled
    down without cropping and the remaining canvas is filled from a blurred
    cover copy of the same frame.
    """
    tmp = src.with_suffix(".tmp.mp4")
    probe = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=p=0",
        str(src),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await probe.communicate()
    if probe.returncode != 0:
        raise RuntimeError(f"ffprobe fit failed: {stderr.decode()[-200:]}")
    try:
        src_w, src_h = (int(part) for part in stdout.decode().strip().split(","))
    except (TypeError, ValueError) as error:
        raise RuntimeError("ffprobe fit returned invalid dimensions") from error
    if src_w <= 0 or src_h <= 0:
        raise RuntimeError("ffprobe fit returned invalid dimensions")

    canvas_w = max(2, int(src_h * 9 / 16))
    canvas_w -= canvas_w % 2
    canvas_h = src_h - (src_h % 2)
    filter_graph = (
        "[0:v]split=2[background][foreground];"
        f"[background]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=increase,"
        f"crop={canvas_w}:{canvas_h},gblur=sigma=24[blurred];"
        f"[foreground]scale={canvas_w}:{canvas_h}:force_original_aspect_ratio=decrease[contained];"
        "[blurred][contained]overlay=(W-w)/2:(H-h)/2,setsar=1[vertical]"
    )
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y",
        "-i", str(src),
        "-filter_complex", filter_graph,
        "-map", "[vertical]",
        "-map", "0:a?",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "copy",
        "-movflags", "+faststart",
        str(tmp),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg fit failed: {stderr.decode()[-200:]}")
    tmp.replace(src)


async def multi_crop_vertical(src: Path, mode: str) -> list[Path]:
    """Crop a 16:9 video into multiple 9:16 segments.

    Args:
        src: Source 16:9 video.
        mode: "dual" for 2 staggered crops, "triptych" for 3 even crops,
              "both" for dual + triptych combined (5 crops).

    Returns:
        List of output file Paths (does NOT delete the source).
    """
    # Probe source width
    probe = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=p=0",
        str(src),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    stdout, _ = await probe.communicate()
    parts = stdout.decode().strip().split(",")
    src_w, src_h = int(parts[0]), int(parts[1])

    crop_w = int(src_h * 9 / 16)  # 9:16 width from height
    crop_w -= crop_w % 2  # keep H.264/yuv420p output dimensions encodable
    margin = src_w - crop_w

    if mode == "both":
        # Dual (2 staggered) + Triptych (3 even) = 5 unique crops
        tri_spacing = margin / 2
        x_offsets = [
            # Dual crops
            int(margin * 0.15),
            int(margin * 0.85),
            # Triptych crops
            0,
            int(tri_spacing),
            margin,
        ]
    elif mode == "triptych":
        # 3 even crops: left, center, right
        spacing = margin / 2
        x_offsets = [0, int(spacing), margin]
    else:
        # dual: 2 staggered crops offset by 1/3 of remaining space
        x_offsets = [int(margin * 0.15), int(margin * 0.85)]

    outputs: list[Path] = []
    for i, x in enumerate(x_offsets):
        suffix = f"_crop{i}"
        out = src.with_stem(src.stem + suffix)
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y",
            "-i", str(src),
            "-vf", f"crop={crop_w}:{src_h}:{x}:0",
            "-c:a", "copy",
            str(out),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            out.unlink(missing_ok=True)
            raise RuntimeError(f"ffmpeg multi-crop failed: {stderr.decode()[-200:]}")
        outputs.append(out)

    return outputs


# Closed vocabulary for why a provider call produced no video. The first
# production classification (2026-09-24) found most failures were account
# credit exhaustion, which no retry can fix, mixed with transient provider
# trouble that a retry does fix; one generic label hid that difference.
_PROVIDER_FAILURE_RULES = (
    ("insufficient_credit", re.compile(r'"status":\s*402|insufficient credit', re.I)),
    # Provider HTTP 401/403: an account/token action, never retried (like 402).
    # "Error code: 401" is the shape a provider's own moderation dependency
    # raised in production (2026-09-25, "Moderation check failed: Error code:
    # 401 ... deactivated"); it must not fall through to the moderation class.
    ("provider_auth", re.compile(
        r'"status":\s*40[13]\b|error code:\s*40[13]\b|unauthenticated|invalid (api )?token', re.I)),
    ("rate_limited", re.compile(r'"status":\s*429|throttled', re.I)),
    ("provider_5xx", re.compile(r'"status":\s*5\d\d', re.I)),
    ("prediction_timeout", re.compile(r"timed out after", re.I)),
    ("prediction_interrupted", re.compile(r"\(code: PA\)")),
    ("moderation", re.compile(r"moderation|safety|nsfw|flagged", re.I)),
    ("poll_unavailable", re.compile(r"poll unavailable", re.I)),
    ("transport", re.compile(
        r"^(Connect|Read|Write|Pool)(Error|Timeout)\(|RemoteProtocolError|NetworkError",
    )),
)


def classify_provider_error(message: object) -> str:
    """Map a provider error message onto a small stable failure class."""
    text = str(message or "")
    for name, pattern in _PROVIDER_FAILURE_RULES:
        if pattern.search(text):
            return name
    return "other"


_PROVIDER_ERROR_CODE = re.compile(r"\((?:code:\s*)?(E\d{3,4}|PA)\)")
# The 401/403 a model's own moderation dependency raises inside a prediction
# (2026-09-25: "Moderation check failed: Error code: 401 ... deactivated") is
# not our Replicate token, so its detail names that dependency; our own token's
# 401/403 stays "HTTP 40x". Both fit the #175 detail charset.
_MODERATION_MODEL_AUTH = re.compile(r"moderation\b.*?\berror code:\s*(40[13])\b", re.I | re.S)
_PROVIDER_HTTP_STATUS = re.compile(r'"status":\s*(\d{3})|error code:\s*(\d{3})\b', re.I)


def provider_error_code(message: object) -> str | None:
    """Extract a short, non-secret provider code such as ``E005`` or ``HTTP 402``."""
    text = str(message or "")
    model_auth = _MODERATION_MODEL_AUTH.search(text)
    if model_auth:
        return f"moderation model HTTP {model_auth.group(1)}"
    code = _PROVIDER_ERROR_CODE.search(text)
    if code:
        return code.group(1)
    status = _PROVIDER_HTTP_STATUS.search(text)
    if status:
        return f"HTTP {status.group(1) or status.group(2)}"
    return None


def slugify(text: str, max_len: int = 40) -> str:
    """Turn a prompt into a filesystem-safe folder name."""
    s = text.lower().strip()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s[:max_len].strip("_") or "untitled"


def _strip_video_audio(path: Path) -> None:
    silent = path.with_suffix(".silent.mp4")
    try:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(path), "-map", "0:v:0", "-an", "-c:v", "copy",
             "-movflags", "+faststart", str(silent)],
            check=True, capture_output=True, timeout=60,
        )
        silent.replace(path)
    finally:
        silent.unlink(missing_ok=True)


async def generate_one(
    job_id: str,
    index: int,
    provider: str,
    prompt: str,
    aspect_ratio: str,
    resolution: str,
    duration: int,
    image_data_uri: str | None,
    jobs: dict,
    output_dir: Path | None = None,
    url_prefix: str = "/output",
    on_complete=None,
    **extra,
):
    """Generate one delivery video, including a motionless still-backed video.

    Args:
        output_dir: Base directory for video files. Defaults to OUTPUT_DIR.
        url_prefix: URL path prefix for serving videos. Defaults to "/output".
    """
    from . import PROVIDERS

    base_dir = output_dir or OUTPUT_DIR
    entry = jobs[job_id]["videos"][index]
    try:
        # Organize: <base_dir>/<provider>/<prompt_slug>_<job_short>/
        # Each run gets its own folder so repeat prompts don't merge.
        slug = slugify(prompt)
        job_short = job_id[:8]
        folder = f"{slug}_{job_short}"
        sub_dir = base_dir / provider / folder
        sub_dir.mkdir(parents=True, exist_ok=True)
        rel_dir = f"{provider}/{folder}"

        async with httpx.AsyncClient() as client:
            entry["status"] = "generating"
            log.info("job=%s idx=%d provider=%s starting", job_id, index, provider)

            provider_info = PROVIDERS[provider]

            # One billable generation's estimated cost, pinned to the catalog.
            # The Control Plane executor passes its recipe-pinned cost explicitly;
            # the operator-UI path derives it from the requested provider/duration.
            cost_usd = extra.pop("cost_usd", None)
            # Popped before params and the price closure, so the flag never
            # becomes a provider field or a pricing parameter.
            local_only = bool(extra.pop("local_only", False))
            if cost_usd is None:
                from services import generation_budget
                cost_usd = generation_budget.per_gen_cost_usd(provider, duration, resolution=resolution,
                    parameters={**extra, "aspect_ratio": aspect_ratio, "image_data_uri": image_data_uri})

            params = {
                "aspect_ratio": aspect_ratio,
                "resolution": resolution,
                "duration": duration,
                "image_data_uri": image_data_uri,
                "entry": entry,
                "model_id": provider_info["models"][0],
                "variant": provider_info.get("variant"),
                # Scope the provider-facing job id per UI index: the operator-UI
                # route spawns several generate_one calls sharing one job_id, so
                # a per-index suffix keeps a PA resubmission debit id distinct
                # per index (each real paid prediction debits exactly once).
                "job_id": f"{job_id}#{index}",
                "cost_usd": cost_usd,
                **extra,
            }

            from . import backend_order
            from services import generation_budget

            def price(backend: str) -> float:
                return generation_budget.per_gen_cost_usd(backend, duration, resolution=resolution,
                    parameters={**extra, "aspect_ratio": aspect_ratio, "image_data_uri": image_data_uri})

            # Usually the requested provider; with CONTENT_LAB_BACKEND_ORDER on,
            # possibly its local twin or (after a local refusal) its hosted twin.
            # local_only keeps this one request on local engines: no hosted twin
            # and no paid reservation, including when paid fallback is on.
            media_url, served = await backend_order.generate(
                provider, prompt, params, client, price=price, local_only=local_only)
            provider_info = PROVIDERS[served]
            if local_only and provider_info.get("billing") != "local":
                raise RuntimeError(f"local-only request refused paid backend {served}")

            filename = f"{job_id}_{index}.mp4"
            dest = sub_dir / filename
            entry["status"] = "downloading"
            if provider_info.get("output_kind") == "image":
                output_format = str(params.get("output_format") or "jpg")
                image_name = f"{job_id}_{index}.{output_format}"
                image_dest = sub_dir / image_name
                await download_media(client, media_url, image_dest)
                entry["status"] = "holding"
                await still_to_video(image_dest, dest, duration)
                entry["provider_image_file"] = f"{rel_dir}/{image_name}"
                entry["provider_image_url"] = f"{url_prefix}/{rel_dir}/{image_name}"
            elif isinstance(media_url, Path):
                # A local worker already delivered the bytes to this machine.
                await asyncio.to_thread(shutil.move, str(media_url), str(dest))
            else:
                await download_media(client, media_url, dest)
                if provider_info.get("strip_audio") is True:
                    await asyncio.to_thread(_strip_video_audio, dest)

            # Multi-crop mode: split one 16:9 into multiple 9:16 crops.
            # Complete-subject dossier recipes instead use ``contain`` so a
            # landscape-only provider cannot amputate the required subject.
            crop_mode = extra.get("crop_mode")
            if crop_mode == "contain" and served in FORCE_LANDSCAPE:
                entry["status"] = "framing"
                await fit_to_vertical(dest)
                entry["status"] = "done"
                entry["file"] = f"{rel_dir}/{filename}"
                entry["url"] = f"{url_prefix}/{rel_dir}/{filename}"
            elif crop_mode in ("dual", "triptych", "both") and served in FORCE_LANDSCAPE:
                entry["status"] = "cropping"
                crop_paths = await multi_crop_vertical(dest, crop_mode)
                crop_probe = await asyncio.create_subprocess_exec(
                    "ffprobe", "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=width,height", "-of", "csv=p=0",
                    str(crop_paths[0]), stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                crop_stdout, _ = await crop_probe.communicate()
                crop_parts = crop_stdout.decode().strip().split(",")
                if crop_probe.returncode != 0 or len(crop_parts) != 2:
                    raise RuntimeError("ffprobe crop geometry failed")
                crop_width, crop_height = int(crop_parts[0]), int(crop_parts[1])
                # Store crop files in the entry
                entry["status"] = "done"
                entry["crops"] = []
                entry["provider_master_file"] = f"{rel_dir}/{filename}"
                entry["provider_master_url"] = f"{url_prefix}/{rel_dir}/{filename}"
                for crop_index, cp in enumerate(crop_paths):
                    crop_rel = f"{rel_dir}/{cp.name}"
                    entry["crops"].append({
                        "file": crop_rel,
                        "url": f"{url_prefix}/{crop_rel}",
                        "cropMode": crop_mode,
                        "cropIndex": crop_index,
                        "cropCount": len(crop_paths),
                        "width": crop_width,
                        "height": crop_height,
                    })
                # Use the first crop as the primary file
                entry["file"] = entry["crops"][0]["file"]
                entry["url"] = entry["crops"][0]["url"]
            elif aspect_ratio == "9:16" and served in FORCE_LANDSCAPE:
                # Auto-crop to 9:16 for providers that only output 16:9
                entry["status"] = "cropping"
                await crop_to_vertical(dest)
                entry["status"] = "done"
                entry["file"] = f"{rel_dir}/{filename}"
                entry["url"] = f"{url_prefix}/{rel_dir}/{filename}"
            else:
                entry["status"] = "done"
                entry["file"] = f"{rel_dir}/{filename}"
                entry["url"] = f"{url_prefix}/{rel_dir}/{filename}"
            log.info("job=%s idx=%d done: %s", job_id, index, entry['file'])
            if on_complete:
                on_complete(job_id)
    except Exception as e:
        err_msg = str(e) or repr(e)
        log.error("job=%s idx=%d provider=%s error: %s", job_id, index, provider, err_msg, exc_info=True)
        entry["status"] = "error"
        entry["error"] = err_msg
        if on_complete:
            on_complete(job_id)
