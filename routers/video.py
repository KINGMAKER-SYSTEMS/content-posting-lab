"""Video generation router — migrated from server.py with project-scoped paths."""

import asyncio
import base64
import hashlib
import io
import json
import logging
import os
import re
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from project_manager import PROJECTS_DIR, get_project_video_dir, is_reserved_volume_dir
from providers import PROVIDERS
from providers.backend_order import DEFAULT_GENERATE_PROVIDER
from providers.base import API_KEYS, generate_one
from services import generation_budget
from services.content_disposition import attachment_content_disposition
from services.ffmpeg import is_default_cc, run_color_correct
from services.fsutil import is_within as _contained_in, safe_unlink
from services.json_store import atomic_save

log = logging.getLogger("video")

router = APIRouter()

jobs: dict[str, dict] = {}

MAX_PROMPT_HISTORY = 200

# Limit concurrent video generation tasks to prevent resource exhaustion
_gen_semaphore = asyncio.Semaphore(10)


def _local_gen_limit() -> int:
    try:
        return max(1, int(os.getenv("LOCAL_GEN_MAX_PENDING", "60")))
    except ValueError:
        return 60


# Local engines render one at a time on one machine, so most of their tasks sit
# in that machine's queue for minutes or hours. Holding the shared slots above
# while they wait would block every paid provider and hide the backlog from the
# local scheduler's batching, so they get their own, larger bound.
_local_gen_semaphore = asyncio.Semaphore(_local_gen_limit())

# Cap concurrent color-correct ffmpeg encodes so a big bulk request can't
# exhaust the host's CPU/IO. 4 is conservative and matches the burn router's
# tolerance for parallel ffmpeg work.
_cc_semaphore = asyncio.Semaphore(4)

# Hard ceiling on a single bulk color-correct request — prevents a runaway
# client from queueing thousands of encodes.
_CC_BULK_MAX_ITEMS = 50


def _safe_project(project) -> str:
    """Return ``project`` if it is one safe directory name under PROJECTS_DIR.

    ``project`` is joined onto PROJECTS_DIR for prompts.json / jobs.json, so a
    value such as ``..`` or ``a/b`` would reach files outside the projects root.
    Raises ValueError otherwise.
    """
    if (
        not isinstance(project, str)
        or not project
        or project.startswith(".")
        or any(ch in project for ch in ("/", "\\", "\x00"))
        or is_reserved_volume_dir(project)
    ):
        raise ValueError("Invalid project")
    root = Path(os.path.realpath(PROJECTS_DIR))
    if Path(os.path.realpath(root / project)).parent != root:
        raise ValueError("Invalid project")
    return project


def _require_project(project) -> str:
    """_safe_project for request input: HTTP 400 instead of ValueError."""
    try:
        return _safe_project(project)
    except ValueError:
        raise HTTPException(400, "Invalid project")


def _resolve_safe_video_path(project: str, path: str) -> Path:
    """Resolve a user-supplied video path against the project's video dir.

    Mirrors the containment check used by delete_video_file. Raises
    HTTPException(400) on traversal, HTTPException(404) if the file is missing.
    """
    if not project:
        raise HTTPException(400, "project is required")
    project = _require_project(project)
    if not path:
        raise HTTPException(400, "path is required")
    video_dir = get_project_video_dir(project)
    target = (video_dir / path).resolve()
    if not _contained_in(target, video_dir):
        raise HTTPException(400, "Invalid path")
    if not target.exists() or not target.is_file():
        raise HTTPException(404, "File not found")
    return target


def _make_job_id(provider: str, prompt: str) -> str:
    """Generate a readable job ID: {provider}-{words}-{MMDDHHmm}-{uuid}.

    Example: "grok-stars-and-gal-04011430-a1b20000000040008000000000000001"
    """
    # Extract first 3 words from prompt, slugified
    words = re.sub(r"[^a-z0-9 ]", "", prompt.lower()).split()[:3]
    slug = "-".join(words)[:20] if words else "gen"
    ts = datetime.now().strftime("%m%d%H%M")
    short = uuid.uuid4().hex
    return f"{provider}-{slug}-{ts}-{short}"


def _prompts_path(project: str) -> Path:
    return PROJECTS_DIR / _safe_project(project) / "prompts.json"


def _jobs_path(project: str) -> Path:
    return PROJECTS_DIR / _safe_project(project) / "jobs.json"


_COMPLETION_SCHEMA = "content-lab.video-completion.v1"


def _completion_path(project: str, job_id: str, index: int) -> Path:
    name = hashlib.sha256(f"{job_id}\0{index}".encode()).hexdigest()
    return _jobs_path(project).parent / ".video-completions" / f"{name}.json"


def _checked_completion_path(project: str, job_id: str, index: int, *, create: bool = False) -> Path:
    path = _completion_path(project, job_id, index)
    project_root = _jobs_path(project).parent.resolve(strict=True)
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    if (path.parent.is_symlink() or path.is_symlink()
            or path.parent.resolve(strict=True) != project_root / ".video-completions"):
        raise ValueError("Completion receipt path leaves project")
    return path


def _completion_artifacts(project: str, entry: dict) -> list[dict]:
    """Bind every retained output to exact bytes under this project's video dir."""
    files = [entry.get("file"), entry.get("provider_master_file"),
             entry.get("provider_image_file")]
    crops = entry.get("crops") or []
    if not isinstance(crops, list):
        raise ValueError("Invalid completion crops")
    for crop in crops:
        if not isinstance(crop, dict) or not crop.get("file"):
            raise ValueError("Incomplete completion crop")
        files.append(crop["file"])
    if entry.get("status") != "done" or not files[0] or not entry.get("url"):
        raise ValueError("Video has no completed file")
    root = get_project_video_dir(project).resolve()
    artifacts = []
    for rel in dict.fromkeys(path for path in files if path is not None):
        if not isinstance(rel, str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
            raise ValueError("Invalid completion path")
        path = root / rel
        resolved = path.resolve(strict=True)
        if path.is_symlink() or resolved == root or not resolved.is_relative_to(root) or not resolved.is_file():
            raise ValueError("Completion path leaves project videos")
        size = resolved.stat().st_size
        if size <= 0:
            raise ValueError("Empty completion artifact")
        with resolved.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        artifacts.append({"file": rel, "bytes": size, "sha256": digest})
    return artifacts


def _write_completion(project: str, job_id: str, index: int, entry: dict) -> bool:
    try:
        path = _checked_completion_path(project, job_id, index, create=True)
        receipt = {"schema": _COMPLETION_SCHEMA, "job_id": job_id, "index": index,
                   "entry": entry, "artifacts": _completion_artifacts(project, entry)}
        atomic_save(path, receipt)
        return True
    except (OSError, ValueError, TypeError) as error:
        log.error("Failed to save video completion job=%s index=%d: %s", job_id, index, error)
        return False


def _read_completion(project: str, job_id: str, index: int) -> dict | None:
    try:
        path = _checked_completion_path(project, job_id, index)
        receipt = json.loads(path.read_text(encoding="utf-8"))
        entry = receipt.get("entry")
        if (receipt.get("schema") != _COMPLETION_SCHEMA or receipt.get("job_id") != job_id
                or receipt.get("index") != index or not isinstance(entry, dict)
                or entry.get("index") != index or entry.get("status") != "done"
                or receipt.get("artifacts") != _completion_artifacts(project, entry)):
            return None
        return entry
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _remove_completion(project: str, job_id: str, index: int) -> None:
    try:
        safe_unlink(_checked_completion_path(project, job_id, index))
    except (OSError, ValueError):
        log.warning("Refused unsafe completion receipt cleanup job=%s index=%d", job_id, index)


def _save_jobs(project: str) -> bool:
    """Persist active jobs for this project; report whether the write landed."""
    project_jobs = {jid: j for jid, j in jobs.items() if j.get("project") == project}
    try:
        p = _jobs_path(project)
        # Keep never-used projects file-free, but an existing file must be
        # rewritten when its last job is removed or restart will resurrect it.
        if not project_jobs and not p.exists():
            return True
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_save(p, project_jobs)
        return True
    except (OSError, ValueError) as e:
        log.error("Failed to save jobs for project %r: %s", project, e)
        return False


_TERMINAL_STATUSES = {"done", "error"}


def _mark_entry_error(job_id: str, index: int, message: str) -> None:
    """Flip a video entry to 'error' if it hasn't already reached a terminal state.

    Used as a safety net for tasks that crash before generate_one's own
    exception handler can run. Idempotent — safe to call multiple times.
    """
    job = jobs.get(job_id)
    if not job:
        return
    videos = job.get("videos") or []
    if index < 0 or index >= len(videos):
        return
    entry = videos[index]
    if entry.get("status") in _TERMINAL_STATUSES:
        return
    entry["status"] = "error"
    entry["error"] = message
    try:
        _save_jobs(job.get("project", "quick-test"))
    except Exception:  # noqa: BLE001 - best-effort persistence
        log.exception("failed to persist job after marking error job=%s idx=%d", job_id, index)


def _load_jobs(project: str) -> None:
    """Load persisted jobs from disk into the in-memory dict.

    New jobs require a verified completion receipt before a non-terminal entry
    can become done. Older jobs retain their file-based recovery behavior.
    """
    try:
        p = _jobs_path(project)
    except ValueError:
        return
    if not p.exists():
        return
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        log.error("Failed to load jobs from %s: %s", p, e)
        return
    if not isinstance(data, dict):
        log.error("Failed to load jobs from %s: expected a JSON object of job entries", p)
        return
    for jid, job in data.items():
        if not isinstance(jid, str) or not isinstance(job, dict):
            log.error("Ignoring invalid job entry %r in %s", jid, p)
            continue
        videos = job.get("videos", [])
        if not isinstance(videos, list) or any(not isinstance(v, dict) for v in videos):
            log.error("Ignoring invalid job entry %r in %s", jid, p)
            continue
        if jid not in jobs:
            # Fix stuck videos from previous server session
            for index, v in enumerate(videos):
                if v.get("status") not in _TERMINAL_STATUSES:
                    completed = _read_completion(project, jid, index)
                    if completed:
                        videos[index] = completed
                    elif _completion_path(project, jid, index).exists():
                        v["status"] = "error"
                        v["error"] = "Completion receipt or artifact changed after restart"
                    elif job.get("completion_receipts_v1"):
                        v["status"] = "error"
                        v["error"] = "Server restarted before video completion was recorded"
                    elif v.get("crops"):
                        v["status"] = "done"
                    elif v.get("file"):
                        v["status"] = "done"
                    else:
                        v["status"] = "error"
                        v["error"] = "Server restarted during processing"
            jobs[jid] = job


def _persist_job(job_id: str, index: int) -> None:
    """Expose a completed video only after its job receipt is on disk."""
    job = jobs.get(job_id)
    if not job:
        return
    project = job.get("project", "quick-test")
    entry = job["videos"][index]
    receipt_saved = entry.get("status") == "done" and _write_completion(project, job_id, index, entry)
    job_saved = _save_jobs(project)
    if job_saved and receipt_saved:
        _remove_completion(project, job_id, index)
    elif not job_saved and not receipt_saved and entry.get("status") == "done":
        # Retain paid bytes in memory, but do not expose a result with no
        # durable record of its completed state.
        entry["status"] = "processing"


def _retry_completed_persistence(job: dict) -> None:
    """A downloaded file waiting on its jobs.json write may become ready on poll."""
    pending = [(index, entry) for index, entry in enumerate(job.get("videos", []))
               if entry.get("status") == "processing" and entry.get("file") and entry.get("url")]
    if not pending:
        return
    project = job.get("project", "quick-test")
    job_id = job["id"]
    for _, entry in pending:
        entry["status"] = "done"
    receipts = {index: _write_completion(project, job_id, index, entry) for index, entry in pending}
    job_saved = _save_jobs(project)
    for index, entry in pending:
        if job_saved and receipts[index]:
            _remove_completion(project, job_id, index)
        elif not job_saved and not receipts[index]:
            entry["status"] = "processing"


def _read_prompts(project: str) -> list[dict]:
    p = _prompts_path(project)
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []


def _save_prompt(project: str, entry: dict) -> None:
    prompts = _read_prompts(project)
    prompts.insert(0, entry)
    prompts = prompts[:MAX_PROMPT_HISTORY]
    p = _prompts_path(project)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_save(p, prompts)


@router.get("/providers")
async def list_providers():
    available = []
    for pid, info in PROVIDERS.items():
        if API_KEYS.get(info["key_id"]):
            available.append(
                {
                    "id": pid,
                    **{k: v for k, v in info.items() if k != "module"},
                }
            )
    return available


PROVIDER_SCHEMAS: dict[str, dict] = {
    "grok": {
        "duration": {"type": "range", "min": 1, "max": 15, "default": 10, "label": "Duration (seconds)"},
        "aspect_ratio": {
            "type": "select",
            "options": ["16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3"],
            "default": "16:9",
            "label": "Aspect Ratio",
        },
        "resolution": {"type": "select", "options": ["480p", "720p"], "default": "480p", "label": "Resolution"},
    },
    "hailuo": {
        "duration": {"type": "select", "options": [6, 10], "default": 6, "label": "Duration (seconds)", "note": "10s only at 768p"},
        "resolution": {"type": "select", "options": ["768p", "1080p"], "default": "768p", "label": "Resolution", "note": "1080p locks duration to 6s"},
        "crop_mode": {"type": "select", "options": ["none", "dual", "triptych", "both"], "default": "both", "label": "Multi-Crop", "note": "dual=2, triptych=3, both=5 crops from one 16:9"},
        "optimize_prompt": {"type": "toggle", "default": True, "label": "Prompt Optimizer"},
    },
    "wan-t2v": {
        "aspect_ratio": {"type": "select", "options": ["16:9", "9:16"], "default": "16:9", "label": "Aspect Ratio"},
        "resolution": {"type": "select", "options": ["480p", "720p"], "default": "480p", "label": "Resolution"},
        "num_frames": {"type": "range", "min": 81, "max": 121, "default": 81, "step": 4, "label": "Frames", "note": "81 = ~5s, 121 = ~7.5s at 16fps"},
        "_advanced": {
            "sample_shift": {"type": "range", "min": 1, "max": 20, "default": 12, "step": 1, "label": "Sample Shift"},
            "frames_per_second": {"type": "range", "min": 5, "max": 30, "default": 16, "step": 1, "label": "FPS"},
            "go_fast": {"type": "toggle", "default": True, "label": "Go Fast"},
            "interpolate_output": {"type": "toggle", "default": True, "label": "Interpolate to 30fps"},
            "negative_prompt": {"type": "text", "default": "", "label": "Negative Prompt", "placeholder": "motion, morphing, text, extra vehicles..."},
            "lora_weights_transformer": {"type": "text", "default": "", "label": "LoRA Weights URL", "placeholder": "https://huggingface.co/.../lora.safetensors"},
            "lora_scale_transformer": {"type": "range", "min": 0, "max": 2, "default": 1, "step": 0.1, "label": "LoRA Scale"},
        },
    },
    "wan-i2v": {
        "resolution": {"type": "select", "options": ["480p", "720p"], "default": "480p", "label": "Resolution"},
        "num_frames": {"type": "range", "min": 81, "max": 100, "default": 81, "step": 1, "label": "Frames", "note": "81 = ~5s, 100 = ~6.25s at 16fps"},
        "image_required": True,
        "_advanced": {
            "sample_steps": {"type": "range", "min": 1, "max": 50, "default": 40, "step": 1, "label": "Sample Steps"},
            "sample_shift": {"type": "range", "min": 1, "max": 20, "default": 5, "step": 1, "label": "Sample Shift"},
            "frames_per_second": {"type": "range", "min": 5, "max": 24, "default": 16, "step": 1, "label": "FPS"},
            "go_fast": {"type": "toggle", "default": False, "label": "Go Fast"},
            "negative_prompt": {"type": "text", "default": "", "label": "Negative Prompt", "placeholder": "motion, morphing, text, extra vehicles..."},
        },
    },
    "pruna-pvideo": {
        "duration": {"type": "range", "min": 1, "max": 10, "default": 6, "label": "Duration (seconds)"},
        "resolution": {"type": "select", "options": ["720p", "1080p"], "default": "720p", "label": "Resolution"},
        "crop_mode": {"type": "select", "options": ["none", "dual", "triptych", "both"], "default": "both", "label": "Multi-Crop", "note": "dual=2, triptych=3, both=5 crops from one 16:9"},
        "optimize_prompt": {"type": "toggle", "default": True, "label": "Prompt Optimizer"},
    },
    "pruna-pvideo-vertical": {
        "duration": {"type": "range", "min": 1, "max": 10, "default": 6, "label": "Duration (seconds)"},
        "resolution": {"type": "select", "options": ["720p", "1080p"], "default": "720p", "label": "Resolution"},
        "optimize_prompt": {"type": "toggle", "default": True, "label": "Prompt Optimizer"},
    },
    "local-h3": {
        "duration": {"type": "range", "min": 2, "max": 15, "default": 6, "step": 1, "label": "Duration (seconds)"},
        "crop_mode": {"type": "select", "options": ["none", "dual", "triptych", "both"], "default": "both", "label": "Multi-Crop", "note": "dual=2, triptych=3, both=5 crops from one 16:9"},
        "last_image_supported": True,
        "_advanced": {
            "go_fast": {"type": "toggle", "default": True, "label": "Go Fast (8-step LoRA)"},
            "sample_steps": {"type": "range", "min": 2, "max": 50, "default": 20, "step": 2, "label": "Sample Steps", "note": "Used when Go Fast is off"},
        },
    },
    "local-h3-vertical": {
        "duration": {"type": "range", "min": 2, "max": 15, "default": 6, "step": 1, "label": "Duration (seconds)", "note": "With a start image, output keeps the image's shape"},
        "last_image_supported": True,
        "_advanced": {
            "go_fast": {"type": "toggle", "default": True, "label": "Go Fast (8-step LoRA)"},
            "sample_steps": {"type": "range", "min": 2, "max": 50, "default": 20, "step": 2, "label": "Sample Steps", "note": "Used when Go Fast is off"},
        },
    },
    "local-ltx": {
        "duration": {"type": "range", "min": 2, "max": 15, "default": 6, "step": 1, "label": "Duration (seconds)"},
        "crop_mode": {"type": "select", "options": ["none", "dual", "triptych", "both"], "default": "both", "label": "Multi-Crop", "note": "dual=2, triptych=3, both=5 crops from one 16:9"},
        "_advanced": {
            "negative_prompt": {"type": "text", "default": "", "label": "Negative Prompt", "placeholder": "cartoon, video game..."},
        },
    },
    "local-ltx-vertical": {
        "duration": {"type": "range", "min": 2, "max": 15, "default": 8, "step": 1, "label": "Duration (seconds)", "note": "With a start image, output keeps the image's shape"},
        "_advanced": {
            "negative_prompt": {"type": "text", "default": "", "label": "Negative Prompt", "placeholder": "cartoon, video game..."},
        },
    },
    "local-wan-t2v": {
        "aspect_ratio": {"type": "select", "options": ["9:16", "16:9", "1:1"], "default": "9:16", "label": "Aspect Ratio"},
        "resolution": {"type": "select", "options": ["480p", "720p"], "default": "480p", "label": "Resolution"},
        "num_frames": {"type": "range", "min": 49, "max": 121, "default": 81, "step": 4, "label": "Frames", "note": "81 = ~5s, 121 = ~7.5s at 16fps"},
        "_advanced": {
            "go_fast": {"type": "toggle", "default": True, "label": "Go Fast (4-step LoRA)"},
            "sample_steps": {"type": "range", "min": 2, "max": 50, "default": 20, "step": 2, "label": "Sample Steps", "note": "Used when Go Fast is off"},
            "sample_shift": {"type": "range", "min": 1, "max": 20, "default": 5, "step": 1, "label": "Sample Shift"},
            "frames_per_second": {"type": "range", "min": 5, "max": 30, "default": 16, "step": 1, "label": "FPS"},
            "negative_prompt": {"type": "text", "default": "", "label": "Negative Prompt", "placeholder": "motion, morphing, text, extra vehicles..."},
        },
    },
    "local-wan-i2v": {
        "resolution": {"type": "select", "options": ["480p", "720p"], "default": "480p", "label": "Resolution", "note": "Output keeps the image's shape"},
        "num_frames": {"type": "range", "min": 49, "max": 121, "default": 81, "step": 4, "label": "Frames", "note": "81 = ~5s, 121 = ~7.5s at 16fps"},
        "image_required": True,
        "_advanced": {
            "go_fast": {"type": "toggle", "default": True, "label": "Go Fast (4-step LoRA)"},
            "sample_steps": {"type": "range", "min": 2, "max": 50, "default": 20, "step": 2, "label": "Sample Steps", "note": "Used when Go Fast is off"},
            "sample_shift": {"type": "range", "min": 1, "max": 20, "default": 5, "step": 1, "label": "Sample Shift"},
            "frames_per_second": {"type": "range", "min": 5, "max": 30, "default": 16, "step": 1, "label": "FPS"},
            "negative_prompt": {"type": "text", "default": "", "label": "Negative Prompt", "placeholder": "motion, morphing, text, extra vehicles..."},
        },
    },
    "wan-i2v-fast": {
        "resolution": {"type": "select", "options": ["480p", "720p"], "default": "480p", "label": "Resolution"},
        "num_frames": {"type": "range", "min": 81, "max": 121, "default": 81, "step": 4, "label": "Frames", "note": "81 = ~5s, 121 = ~7.5s at 16fps"},
        "image_required": True,
        "last_image_supported": True,
        "_advanced": {
            "sample_shift": {"type": "range", "min": 1, "max": 20, "default": 12, "step": 1, "label": "Sample Shift"},
            "frames_per_second": {"type": "range", "min": 5, "max": 30, "default": 16, "step": 1, "label": "FPS"},
            "go_fast": {"type": "toggle", "default": True, "label": "Go Fast"},
            "interpolate_output": {"type": "toggle", "default": False, "label": "Interpolate to 30fps"},
            "negative_prompt": {"type": "text", "default": "", "label": "Negative Prompt", "placeholder": "motion, morphing, text, extra vehicles..."},
            "lora_weights_transformer": {"type": "text", "default": "", "label": "LoRA Weights URL", "placeholder": "https://huggingface.co/.../lora.safetensors"},
            "lora_scale_transformer": {"type": "range", "min": 0, "max": 2, "default": 1, "step": 0.1, "label": "LoRA Scale"},
        },
    },
}


@router.get("/provider-schemas")
async def get_provider_schemas():
    return PROVIDER_SCHEMAS


@router.get("/prompts")
async def list_prompts(project: str = "quick-test"):
    return _read_prompts(_require_project(project))


@router.delete("/prompts")
async def clear_prompts(project: str = "quick-test"):
    p = _prompts_path(_require_project(project))
    safe_unlink(p)
    return {"ok": True}


@router.delete("/file")
async def delete_video_file(project: str = "quick-test", path: str = ""):
    """Delete a single video file from a project's videos directory."""
    if not path:
        raise HTTPException(400, "path is required")
    project = _require_project(project)
    video_dir = get_project_video_dir(project)
    target = video_dir / path
    # Prevent path traversal: real-path containment, not a string prefix
    # (`videos-evil/` starts with `videos`), with symlinks resolved.
    if not _contained_in(target, video_dir):
        raise HTTPException(400, "Invalid path")
    target = Path(os.path.realpath(target))
    if not target.exists():
        raise HTTPException(404, "File not found")
    safe_unlink(target)
    return {"deleted": True, "path": path}


@router.post("/generate")
async def generate_video(
    prompt: str = Form(...),
    provider: str = Form(DEFAULT_GENERATE_PROVIDER),
    count: int = Form(1),
    duration: int = Form(10),
    aspect_ratio: str = Form("9:16"),
    resolution: str = Form("720p"),
    media: UploadFile | None = File(None),
    last_image: UploadFile | None = File(None),
    project: str = Form("quick-test"),
    # Model-specific optional params (passed through to provider)
    num_frames: int | None = Form(None),
    frames_per_second: int | None = Form(None),
    sample_shift: float | None = Form(None),
    sample_steps: int | None = Form(None),
    go_fast: bool | None = Form(None),
    interpolate_output: bool | None = Form(None),
    optimize_prompt: bool | None = Form(None),
    lora_weights_transformer: str | None = Form(None),
    lora_scale_transformer: float | None = Form(None),
    lora_weights_transformer_2: str | None = Form(None),
    lora_scale_transformer_2: float | None = Form(None),
    negative_prompt: str | None = Form(None),
    crop_mode: str | None = Form(None),
):
    project = _require_project(project)
    if provider not in PROVIDERS:
        raise HTTPException(status_code=400, detail=f"Unknown provider: {provider}")
    is_local = generation_budget.is_local_provider(provider)
    key_id = PROVIDERS[provider]["key_id"]
    if not is_local and not API_KEYS.get(key_id):
        raise HTTPException(
            status_code=400, detail=f"API key not configured for {provider}"
        )

    count = max(1, min(count, 20))
    duration = max(1, min(duration, 15))

    image_data_uri = None
    if media and media.size and media.size > 0:
        raw = await media.read()
        b64 = base64.b64encode(raw).decode()
        ct = media.content_type or "image/jpeg"
        image_data_uri = f"data:{ct};base64,{b64}"

    last_image_data_uri = None
    if last_image and last_image.size and last_image.size > 0:
        raw = await last_image.read()
        b64 = base64.b64encode(raw).decode()
        ct = last_image.content_type or "image/jpeg"
        last_image_data_uri = f"data:{ct};base64,{b64}"

    extra: dict = {}
    if last_image_data_uri:
        extra["last_image_data_uri"] = last_image_data_uri
    for key, val in [
        ("num_frames", num_frames),
        ("frames_per_second", frames_per_second),
        ("sample_shift", sample_shift),
        ("sample_steps", sample_steps),
        ("go_fast", go_fast),
        ("interpolate_output", interpolate_output),
        ("optimize_prompt", optimize_prompt),
        ("lora_weights_transformer", lora_weights_transformer),
        ("lora_scale_transformer", lora_scale_transformer),
        ("lora_weights_transformer_2", lora_weights_transformer_2),
        ("lora_scale_transformer_2", lora_scale_transformer_2),
        ("negative_prompt", negative_prompt.strip() if negative_prompt else None),
        ("crop_mode", crop_mode),
    ]:
        if val is not None:
            extra[key] = val

    output_dir = get_project_video_dir(project)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Pricing may use a WAN anchor placeholder; only the real input builder
    # can validate that this operator request actually has its required image.
    if provider in {"wan-i2v", "wan-i2v-fast"}:
        info = PROVIDERS[provider]
        builder = info["module"]._INPUT_BUILDERS[info["models"][0]]
        try:
            builder(prompt, {"aspect_ratio": aspect_ratio, "resolution": resolution,
                             "duration": duration, "image_data_uri": image_data_uri, **extra})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # A local engine has no paid admission step, so its workflow builder is the
    # one place a bad request (missing image, unsupported size) is refused.
    if is_local:
        info = PROVIDERS[provider]
        try:
            info["module"].build_workflow(prompt, {
                "aspect_ratio": aspect_ratio, "resolution": resolution, "duration": duration,
                "image_data_uri": image_data_uri, "model_id": info["models"][0],
                "variant": info.get("variant"), **extra})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # Check affordability before creating job/prompt state. Queued indices debit
    # only after acquiring the generation permit, on their execution UTC day.
    # Cost follows the unchanged provider payload; an unpriced provider
    # or unsupported pricing input fails closed before any paid request.
    # The admission decision, body and Retry-After share one UTC sample.
    try:
        cost_per_gen = generation_budget.per_gen_cost_usd(provider, duration, resolution=resolution,
                    parameters={**extra, "aspect_ratio": aspect_ratio, "image_data_uri": image_data_uri})
    except ValueError as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": "generation_pricing_unavailable", "detail": str(exc)},
        )
    planned_usd = count * cost_per_gen
    now = datetime.now(timezone.utc)
    # With backend ordering on, a paid request whose chain starts with a Studio
    # engine is admitted like a local one: the paid budget is checked and
    # charged only if the job actually falls back to the paid provider.
    from providers import backend_order

    studio_first = not is_local and backend_order.studio_first(provider)
    if not is_local and not studio_first and not generation_budget.can_reserve_at(
        generation_budget.jobs_store_path(), planned_usd, now=now,
    ):
        resets_at = generation_budget.next_reset_iso(now)
        raise HTTPException(
            status_code=429,
            detail={
                "error": "generation_daily_budget_reached",
                "resets_at": resets_at,
                "message": (
                    "Daily paid-generation budget reached; retries will be "
                    f"accepted after {resets_at}."
                ),
            },
            headers={
                "Retry-After": str(generation_budget.retry_after_seconds(now)),
            },
        )

    job_id = _make_job_id(provider, prompt)
    log.info(
        "generate job=%s provider=%s count=%d project=%s prompt=%s",
        job_id, provider, count, project, prompt[:80],
    )
    _save_prompt(
        project,
        {
            "prompt": prompt,
            "provider": provider,
            "count": count,
            "duration": duration,
            "aspect_ratio": aspect_ratio,
            "resolution": resolution,
            "negative_prompt": extra.get("negative_prompt"),
            "has_media": image_data_uri is not None,
            "job_id": job_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )

    jobs[job_id] = {
        "id": job_id,
        "prompt": prompt,
        "provider": provider,
        "count": count,
        "crop_mode": crop_mode if crop_mode and crop_mode != "none" else None,
        "negative_prompt": extra.get("negative_prompt"),
        "project": project,
        "completion_receipts_v1": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "videos": [{"index": i, "status": "queued"} for i in range(count)],
    }

    # Do not debit or call a provider for a job that cannot survive a restart.
    if not _save_jobs(project):
        del jobs[job_id]
        raise HTTPException(status_code=503, detail="Could not save video job; generation was not started")

    url_prefix = f"/projects/{project}/videos"

    async def _throttled_generate(index: int) -> None:
        # Defensive wrapper: if anything raises *outside* generate_one's own
        # try/except (e.g. semaphore cancellation, httpx init, import-time
        # provider errors), this ensures the corresponding video entry is
        # flipped to "error" instead of silently sticking on "queued" forever.
        try:
            local_admitted = is_local or studio_first
            permits = _local_gen_semaphore if local_admitted else _gen_semaphore
            if local_admitted:
                # A hosted fallback of this local job takes a paid slot then,
                # and reserves its own paid budget then (never before).
                backend_order.paid_permits.set(_gen_semaphore)
                backend_order.paid_reserved.set(False)
            async with permits:
                if local_admitted and jobs[job_id]["videos"][index]["status"] != "queued":
                    return
                # Local engines send no paid request: nothing to debit.
                if not local_admitted and not await asyncio.to_thread(
                    generation_budget.debit_generation_spend_at,
                    generation_budget.jobs_store_path(), cost_per_gen, f"{job_id}#{index}:s0",
                ):
                    _mark_entry_error(job_id, index, "generation_daily_budget_reached")
                    return
                await generate_one(
                    job_id, index, provider, prompt,
                    aspect_ratio, resolution, duration, image_data_uri,
                    jobs, output_dir, url_prefix,
                    on_complete=lambda completed_job_id: _persist_job(completed_job_id, index),
                    cost_usd=cost_per_gen,
                    **extra,
                )
        except asyncio.CancelledError:
            _mark_entry_error(job_id, index, "Task cancelled")
            raise
        except Exception as exc:  # noqa: BLE001 - last-resort safety net
            log.error(
                "job=%s idx=%d provider=%s unhandled task error: %s",
                job_id, index, provider, exc, exc_info=True,
            )
            _mark_entry_error(job_id, index, f"Unhandled error: {exc}")

    def _on_task_done(index: int):
        def _cb(task: asyncio.Task) -> None:
            # Backstop for anything that slipped past the wrapper above.
            if task.cancelled():
                _mark_entry_error(job_id, index, "Task cancelled")
                return
            exc = task.exception()
            if exc is not None:
                log.error(
                    "job=%s idx=%d task ended with exception: %s",
                    job_id, index, exc, exc_info=exc,
                )
                _mark_entry_error(job_id, index, f"Task crashed: {exc}")
        return _cb

    for i in range(count):
        t = asyncio.create_task(_throttled_generate(i))
        t.add_done_callback(_on_task_done(i))

    return {"job_id": job_id, "count": count}


# Max wall-clock time an individual video is allowed to stay in a non-terminal
# state before the watchdog flips it to "error". Generous — real providers
# finish within 3-5 minutes even at 1080p, so 20 minutes means the task is
# almost certainly wedged (crashed before hitting generate_one's except block,
# or a provider poll loop gave up without raising).
_STUCK_JOB_TIMEOUT_SECS = 20 * 60


def _sweep_stuck_entries(job: dict) -> None:
    """Flip non-terminal video entries to 'error' if the job is old enough.

    Runs on every /jobs and /jobs/{id} poll. Idempotent — only touches entries
    still in a non-terminal state past the timeout.
    """
    created = job.get("created_at")
    if not created:
        return
    try:
        created_dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError:
        return
    age = (datetime.now(timezone.utc) - created_dt).total_seconds()
    # Local engines queue on one machine and may legitimately run far longer.
    # With backend ordering on and a local engine configured, a job may be
    # served by any engine in its chain.
    from providers import backend_order

    provider = job.get("provider") or ""
    chain = backend_order.chain_for(provider) if API_KEYS.get("comfyui") else (provider,)
    timeout = max(
        (PROVIDERS.get(backend) or {}).get("stuck_timeout_secs", _STUCK_JOB_TIMEOUT_SECS)
        for backend in chain
    )
    if age < timeout:
        return
    swept = False
    for entry in job.get("videos", []):
        if entry.get("status") in _TERMINAL_STATUSES:
            continue
        if entry.get("status") == "processing" and entry.get("file"):
            continue  # Completed bytes are waiting for their durable receipt.
        entry["status"] = "error"
        entry["error"] = (
            f"Stuck in '{entry.get('status', 'queued')}' for over "
            f"{timeout // 60} minutes — task likely crashed"
        )
        swept = True
    if swept:
        try:
            _save_jobs(job.get("project", "quick-test"))
        except Exception:  # noqa: BLE001 - best-effort persistence
            log.exception("failed to persist job after sweep job=%s", job.get("id"))


@router.get("/jobs")
async def list_jobs(project: str = "quick-test"):
    project = _require_project(project)
    _load_jobs(project)
    project_jobs = [j for j in jobs.values() if j.get("project") == project]
    for j in project_jobs:
        _retry_completed_persistence(j)
        _sweep_stuck_entries(j)
    return project_jobs


@router.get("/jobs/{job_id}")
async def get_job(job_id: str):
    if job_id not in jobs:
        # Try loading from all projects
        for proj_dir in PROJECTS_DIR.iterdir():
            if proj_dir.is_dir():
                _load_jobs(proj_dir.name)
        if job_id not in jobs:
            raise HTTPException(status_code=404, detail="Job not found")
    _retry_completed_persistence(jobs[job_id])
    _sweep_stuck_entries(jobs[job_id])
    return jobs[job_id]


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: str, project: str = "quick-test"):
    """Delete a job and all its video files from disk."""
    project = _require_project(project)
    if job_id not in jobs:
        _load_jobs(project)
    job = jobs.get(job_id)
    if not job or job.get("project", project) != project:
        raise HTTPException(status_code=404, detail="Job not found")

    proj = job.get("project", project)
    try:
        video_dir = get_project_video_dir(_safe_project(proj))
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid project")

    # Resolve files first, but do not unlink them until the job removal is
    # durable. If persistence fails, the existing files remain recoverable.
    files_to_delete = []
    for v in job.get("videos", []):
        # Delete main file
        if v.get("file"):
            target = (video_dir / v["file"]).resolve()
            if _contained_in(target, video_dir):
                files_to_delete.append(target)
        # Delete crop files
        for crop in v.get("crops", []):
            if crop.get("file"):
                target = (video_dir / crop["file"]).resolve()
                if _contained_in(target, video_dir):
                    files_to_delete.append(target)

    del jobs[job_id]
    if not _save_jobs(proj):
        jobs[job_id] = job
        raise HTTPException(status_code=503, detail="Failed to persist job deletion")

    deleted_files = sum(1 for target in files_to_delete if safe_unlink(target))

    return {"deleted": True, "job_id": job_id, "files_removed": deleted_files}


@router.get("/jobs/{job_id}/download-all")
async def download_all(job_id: str):
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    job = jobs[job_id]
    _retry_completed_persistence(job)
    done_videos = [
        v for v in job["videos"] if v.get("status") == "done" and v.get("file")
    ]
    if not done_videos:
        raise HTTPException(status_code=400, detail="No completed videos to download")

    project = job.get("project", "quick-test")
    base_dir = get_project_video_dir(project)

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".zip")
    os.close(tmp_fd)
    try:
        written: set[str] = set()
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_STORED) as zf:
            for v in done_videos:
                # Prefer crops when present — each crop is a separate deliverable
                # file, and v["file"] is just an alias for the first crop in
                # multi-crop mode (set in providers/base.py). If we only zipped
                # v["file"] we'd silently drop crops 2..N.
                crops = v.get("crops") or []
                if crops:
                    for crop in crops:
                        rel = crop.get("file")
                        if not rel or rel in written:
                            continue
                        filepath = base_dir / rel
                        if filepath.exists():
                            zf.write(filepath, rel)
                            written.add(rel)
                else:
                    rel = v["file"]
                    if rel in written:
                        continue
                    filepath = base_dir / rel
                    if filepath.exists():
                        zf.write(filepath, rel)
                        written.add(rel)
    except Exception:
        safe_unlink(tmp_path)
        raise

    zip_size = os.path.getsize(tmp_path)
    zip_stem = f"videolab_{job_id}"

    async def _stream():
        try:
            with open(tmp_path, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    yield chunk
        finally:
            safe_unlink(tmp_path)

    return StreamingResponse(
        _stream(),
        media_type="application/zip",
        headers={
            "Content-Disposition": attachment_content_disposition(zip_stem, "videolab"),
            "Content-Length": str(zip_size),
        },
    )


@router.post("/bulk-download")
async def bulk_download(body: dict):
    """Download all completed videos from multiple jobs as a single ZIP.

    Body: {"job_ids": ["id1", "id2", ...], "project": "..."}
    """
    job_ids = body.get("job_ids", [])
    project = body.get("project", "quick-test")
    if not job_ids:
        raise HTTPException(status_code=400, detail="No job IDs provided")
    project = _require_project(project)

    _load_jobs(project)
    base_dir = get_project_video_dir(project)

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".zip")
    os.close(tmp_fd)
    file_count = 0
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_STORED) as zf:
            for jid in job_ids:
                job = jobs.get(jid)
                if not job:
                    continue
                for v in job.get("videos", []):
                    if v.get("status") != "done":
                        continue
                    if v.get("file"):
                        fp = base_dir / v["file"]
                        if fp.exists():
                            zf.write(fp, f"{jid}/{v['file']}")
                            file_count += 1
                    for crop in v.get("crops", []):
                        if crop.get("file"):
                            fp = base_dir / crop["file"]
                            if fp.exists():
                                zf.write(fp, f"{jid}/{crop['file']}")
                                file_count += 1
    except Exception:
        safe_unlink(tmp_path)
        raise

    if file_count == 0:
        safe_unlink(tmp_path)
        raise HTTPException(status_code=400, detail="No completed videos found in the selected jobs")

    zip_size = os.path.getsize(tmp_path)
    today = datetime.now().strftime("%Y-%m-%d")
    zip_stem = f"videolab_{today}_{file_count}videos"

    async def _stream():
        try:
            with open(tmp_path, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    yield chunk
        finally:
            safe_unlink(tmp_path)

    return StreamingResponse(
        _stream(),
        media_type="application/zip",
        headers={
            "Content-Disposition": attachment_content_disposition(zip_stem, "videolab"),
            "Content-Length": str(zip_size),
        },
    )


@router.post("/bulk-delete")
async def bulk_delete(body: dict):
    """Delete multiple jobs and their video files.

    Body: {"job_ids": ["id1", "id2", ...], "project": "..."}
    """
    job_ids = body.get("job_ids", [])
    project = body.get("project", "quick-test")
    if not job_ids:
        raise HTTPException(status_code=400, detail="No job IDs provided")
    project = _require_project(project)

    _load_jobs(project)
    removed_jobs = {}
    files_to_delete = []

    for jid in job_ids:
        job = jobs.get(jid)
        if not job or job.get("project", project) != project:
            continue
        proj = job.get("project", project)
        try:
            vdir = get_project_video_dir(_safe_project(proj))
        except ValueError:
            continue
        for v in job.get("videos", []):
            if v.get("file"):
                target = (vdir / v["file"]).resolve()
                if _contained_in(target, vdir):
                    files_to_delete.append(target)
            for crop in v.get("crops", []):
                if crop.get("file"):
                    target = (vdir / crop["file"]).resolve()
                    if _contained_in(target, vdir):
                        files_to_delete.append(target)
        removed_jobs[jid] = jobs.pop(jid)

    if removed_jobs and not _save_jobs(project):
        jobs.update(removed_jobs)
        raise HTTPException(status_code=503, detail="Failed to persist job deletion")

    deleted_files = sum(1 for target in files_to_delete if safe_unlink(target))
    deleted_jobs = len(removed_jobs)
    return {"deleted_jobs": deleted_jobs, "deleted_files": deleted_files}


@router.post("/color-correct")
async def color_correct_one(body: dict):
    """Return a color-corrected copy of a single video.

    Body: {"project": "...", "path": "...", "color_correction": {...} | null}

    Preserves source dimensions (no scale filter) so arbitrary aspect ratios
    survive round-trip. When the CC dict is null/empty/all-zero, streams the
    original file bytes unchanged (zero re-encode cost).
    """
    project = body.get("project") or ""
    path = body.get("path") or ""
    cc = body.get("color_correction")

    src = _resolve_safe_video_path(project, path)
    src_stem = src.stem
    out_stem = f"{src_stem}_cc"

    # Zero-CC fast path — stream the original file untouched.
    if is_default_cc(cc):
        file_size = src.stat().st_size

        async def _stream_src():
            with open(src, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    yield chunk

        return StreamingResponse(
            _stream_src(),
            media_type="video/mp4",
            headers={
                "Content-Disposition": attachment_content_disposition(out_stem, "clip", extension=".mp4"),
                "Content-Length": str(file_size),
            },
        )

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".mp4")
    os.close(tmp_fd)
    try:
        async with _cc_semaphore:
            await run_color_correct(str(src), tmp_path, cc, scale=None)
        out_size = os.path.getsize(tmp_path)
    except Exception as e:
        safe_unlink(tmp_path)
        log.error("color-correct failed project=%s path=%s: %s", project, path, e)
        raise HTTPException(status_code=500, detail=f"ffmpeg failed: {str(e)[-500:]}")

    async def _stream():
        try:
            with open(tmp_path, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    yield chunk
        finally:
            safe_unlink(tmp_path)

    return StreamingResponse(
        _stream(),
        media_type="video/mp4",
        headers={
            "Content-Disposition": attachment_content_disposition(out_stem, "clip", extension=".mp4"),
            "Content-Length": str(out_size),
        },
    )


async def _cc_bulk_worker(
    src: Path,
    dst: Path,
    cc: dict | None,
) -> tuple[bool, str]:
    """Run one color-correct under the semaphore. Returns (ok, error_message)."""
    async with _cc_semaphore:
        try:
            await run_color_correct(str(src), str(dst), cc, scale=None)
            return True, ""
        except Exception as e:  # noqa: BLE001 - any ffmpeg failure is recorded, not raised
            return False, str(e)[-500:]


@router.post("/color-correct/bulk")
async def color_correct_bulk(body: dict):
    """Stream a ZIP of color-corrected videos.

    Body: {
        "project": "...",
        "items": [{"path": "...", "color_correction": {...}|null}, ...]
    }

    Items with null/empty CC are copied raw (no re-encode) to match the fast
    path in /bulk-download. Per-item ffmpeg failures are written to an
    _errors.txt entry in the ZIP rather than aborting the batch.
    """
    project = body.get("project") or ""
    items = body.get("items") or []
    if not project:
        raise HTTPException(400, "project is required")
    project = _require_project(project)
    if not items:
        raise HTTPException(400, "items is required")
    if len(items) > _CC_BULK_MAX_ITEMS:
        raise HTTPException(
            400,
            f"Too many items (max {_CC_BULK_MAX_ITEMS})",
        )

    # Resolve+validate all input paths up front so a single bad path fails
    # the whole request rather than silently skipping.
    resolved: list[tuple[Path, dict | None]] = []
    for item in items:
        if not isinstance(item, dict):
            raise HTTPException(400, "Each item must be an object")
        src = _resolve_safe_video_path(project, item.get("path") or "")
        cc = item.get("color_correction")
        resolved.append((src, cc))

    # Split into fast-path copies and ffmpeg encodes. Only encodes need a temp
    # file + subprocess; copies are just source reads.
    tmpfiles: list[str] = []
    encode_tasks: list[tuple[int, asyncio.Task]] = []
    try:
        for idx, (src, cc) in enumerate(resolved):
            if is_default_cc(cc):
                continue
            tmp_fd, tmp_path = tempfile.mkstemp(suffix=".mp4")
            os.close(tmp_fd)
            tmpfiles.append(tmp_path)
            task = asyncio.create_task(_cc_bulk_worker(src, Path(tmp_path), cc))
            encode_tasks.append((idx, task))

        # Wait for all encodes (semaphore inside _cc_bulk_worker caps concurrency).
        encode_results: dict[int, tuple[bool, str]] = {}
        if encode_tasks:
            results = await asyncio.gather(*(t for _, t in encode_tasks))
            for (idx, _), res in zip(encode_tasks, results):
                encode_results[idx] = res

        # Build the ZIP: one entry per item, dedupe basename collisions with
        # a numeric counter. Record errors in _errors.txt.
        tmp_fd, zip_path = tempfile.mkstemp(suffix=".zip")
        os.close(tmp_fd)
        used_names: set[str] = set()
        errors: list[str] = []

        def _pick_name(stem: str, has_cc: bool) -> str:
            suffix = "_cc" if has_cc else ""
            base = f"{stem}{suffix}.mp4"
            if base not in used_names:
                used_names.add(base)
                return base
            n = 2
            while f"{stem}{suffix}_{n}.mp4" in used_names:
                n += 1
            name = f"{stem}{suffix}_{n}.mp4"
            used_names.add(name)
            return name

        tmp_by_idx = {idx: tmpfiles[tmpfiles_i] for tmpfiles_i, (idx, _) in enumerate(encode_tasks)}

        try:
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
                for idx, (src, cc) in enumerate(resolved):
                    has_cc = not is_default_cc(cc)
                    arcname = _pick_name(src.stem, has_cc)
                    if not has_cc:
                        zf.write(src, arcname)
                        continue
                    ok, err = encode_results.get(idx, (False, "unknown encode failure"))
                    if not ok:
                        errors.append(f"{src.name}: {err}")
                        continue
                    tmp_path = tmp_by_idx.get(idx)
                    if not tmp_path or not os.path.exists(tmp_path):
                        errors.append(f"{src.name}: output missing after encode")
                        continue
                    zf.write(tmp_path, arcname)
                if errors:
                    zf.writestr("_errors.txt", "\n".join(errors) + "\n")
        except Exception:
            safe_unlink(zip_path)
            raise

        zip_size = os.path.getsize(zip_path)
        today = datetime.now().strftime("%Y-%m-%d")
        ok_count = sum(1 for idx, _ in enumerate(resolved) if idx not in encode_results or encode_results[idx][0])
        zip_stem = f"videolab_cc_{today}_{ok_count}videos"

        async def _stream():
            try:
                with open(zip_path, "rb") as f:
                    while chunk := f.read(1024 * 1024):
                        yield chunk
            finally:
                safe_unlink(zip_path)
                # temp per-item encodes also get cleaned up here
                for p in tmpfiles:
                    safe_unlink(p)

        return StreamingResponse(
            _stream(),
            media_type="application/zip",
            headers={
                "Content-Disposition": attachment_content_disposition(zip_stem, "videolab"),
                "Content-Length": str(zip_size),
            },
        )
    except HTTPException:
        for p in tmpfiles:
            safe_unlink(p)
        raise
    except Exception:
        for p in tmpfiles:
            safe_unlink(p)
        raise
