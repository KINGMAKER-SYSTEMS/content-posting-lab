"""Agent-scoped local renders on the Studio's ComfyUI.

The HQ agent queues a shot through the same ``generate_one`` path the browser
uses. The call is local-only, so backend ordering cannot substitute a paid
provider when ComfyUI is down or the render fails. This module owns the token
check, the per-requester caps, the in-memory job record and the audit log. It
does not talk to ComfyUI itself.
"""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
import re
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_REQUESTER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_JOB_ID = re.compile(r"^ar_[0-9a-f]{32}$")
_PARAM_KEYS = {
    "num_frames", "frames_per_second", "sample_shift", "sample_steps",
    "go_fast", "interpolate_output", "optimize_prompt", "negative_prompt",
    "seed", "crop_mode",
}
_MAX_PROMPT = 8000
_MAX_REASON = 500
_MAX_NAME = 120
_MAX_IMAGE_BYTES = 25 * 1024 * 1024
_MAX_DATA_URI = 40_000_000
_MAX_BODY = 40_000_000
_LIST_LIMIT = 50
_ACTIVE = frozenset({"queued", "running"})

_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}
_tasks: set[asyncio.Task] = set()


class AgentError(Exception):
    """A refused agent-render call. ``result`` is the audit-log word."""

    def __init__(
        self,
        status: int,
        detail: str,
        result: str,
        *,
        requester: str | None = None,
        engine: str | None = None,
        reason: str | None = None,
    ):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.result = result
        self.requester = requester
        self.engine = engine
        self.reason = reason


def reset() -> None:
    """Drop in-memory jobs and cancel runners. Tests use this."""
    with _lock:
        tasks = list(_tasks)
        _tasks.clear()
        _jobs.clear()
    for task in tasks:
        task.cancel()


def log_path() -> Path:
    override = os.getenv("AGENT_RENDER_LOG", "").strip()
    return Path(override) if override else Path("logs") / "agent_renders.jsonl"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _tokens() -> dict[str, str] | None:
    """``requester -> token``, None when access is not configured.

    A set but malformed value fails closed (``AgentError`` 503) so a bad edit
    cannot leave a subset of the tokens live.
    """
    raw = os.getenv("AGENT_RENDER_TOKENS")
    if raw is None or not raw.strip():
        return None
    parsed: dict[str, str] = {}
    seen_tokens: set[str] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        name, sep, token = part.partition("=")
        name, token = name.strip(), token.strip()
        if not sep or not _REQUESTER.fullmatch(name) or not token:
            raise AgentError(503, "agent render tokens are misconfigured", "unconfigured")
        if name in parsed or token in seen_tokens:
            raise AgentError(503, "agent render tokens are misconfigured", "unconfigured")
        parsed[name] = token
        seen_tokens.add(token)
    if not parsed:
        return None
    return parsed


def _redact(value: str | None, tokens: dict[str, str] | None) -> str | None:
    if value is None or not tokens:
        return value
    for token in tokens.values():
        if token and token in value:
            value = value.replace(token, "[redacted]")
    return value


def _append_unlocked(requester: str | None, engine: str | None, reason: str | None,
                     job_id: str | None, result: str) -> None:
    try:
        tokens = _tokens()
    except AgentError:
        tokens = None
    record = {
        "ts": _now(),
        "requester": _redact(requester, tokens),
        "engine": _redact(engine, tokens),
        "reason": _redact(reason, tokens),
        "id": job_id,
        "result": result,
    }
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")


def audit(requester: str | None, engine: str | None, reason: str | None,
          job_id: str | None, result: str) -> None:
    """Append one JSON line. Callers pass only these fields, never the body."""
    with _lock:
        _append_unlocked(requester, engine, reason, job_id, result)


def authenticate(supplied: str | None) -> str:
    """Return the requester whose token matches, or raise 503 / 401."""
    tokens = _tokens()
    if tokens is None:
        raise AgentError(503, "agent render access is not configured", "unconfigured")
    supplied_text = supplied.strip() if isinstance(supplied, str) else ""
    supplied_bytes = supplied_text.encode("utf-8")
    matched: str | None = None
    for requester, token in tokens.items():
        if supplied_bytes and hmac.compare_digest(supplied_bytes, token.encode("utf-8")):
            matched = requester
            break
    if matched is None:
        raise AgentError(401, "invalid or missing agent token", "unauthorized")
    return matched


def _cap(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise AgentError(503, f"{name} is misconfigured", "unconfigured") from exc
    if value < 0:
        raise AgentError(503, f"{name} is misconfigured", "unconfigured")
    return value


def _accepted_today(requester: str) -> int:
    path = log_path()
    if not path.is_file():
        return 0
    day = _today()
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (record.get("requester") == requester and record.get("result") == "accepted"
                and str(record.get("ts", "")).startswith(day)):
            count += 1
    return count


def _active(requester: str) -> int:
    return sum(1 for job in _jobs.values()
               if job["requester"] == requester and job["state"] in _ACTIVE)


def output_root() -> Path:
    override = os.getenv("AGENT_RENDER_OUTPUT", "").strip()
    return Path(override) if override else Path("output") / "agent-renders"


def _defaults(engine: str) -> tuple[str, str, int]:
    from providers import PROVIDERS

    variant = (PROVIDERS.get(engine) or {}).get("variant")
    aspect = "9:16" if variant == "vertical" else "16:9"
    resolution = "480p" if "wan" in engine else "768p"
    return aspect, resolution, 5


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AgentError(400, f"{name} must be a whole number", "bad_request")
    if int(value) != value:
        raise AgentError(400, f"{name} must be a whole number", "bad_request")
    return int(value)


def _image_magic(raw: bytes) -> str:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(raw) >= 12 and raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return "image/webp"
    raise AgentError(400, "image must be png, jpeg or webp", "bad_request")


def _as_data_uri(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise AgentError(400, f"{label} must be an image data URI or an absolute file path", "bad_request")
    text = value.strip()
    if text.startswith("data:"):
        if not text.startswith("data:image/") or "," not in text:
            raise AgentError(400, f"{label} must be an image data URI or an absolute file path", "bad_request")
        if len(text) > _MAX_DATA_URI:
            raise AgentError(400, f"{label} is too large", "bad_request")
        return text
    path = Path(text)
    if not path.is_absolute():
        raise AgentError(400, f"{label} path must be absolute", "bad_request")
    real = path.resolve()
    if not real.is_file():
        raise AgentError(400, f"{label} path is not a file", "bad_request")
    size = real.stat().st_size
    if size <= 0 or size > _MAX_IMAGE_BYTES:
        raise AgentError(400, f"{label} is empty or too large", "bad_request")
    raw = real.read_bytes()
    mime = _image_magic(raw)
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _parse_shot(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise AgentError(400, "body must be a JSON object", "bad_request")
    allowed = {"engine", "prompt", "params", "start_image", "end_image", "name", "reason"}
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise AgentError(400, f"unknown field: {unknown[0]}", "bad_request")
    engine = payload.get("engine")
    prompt = payload.get("prompt")
    reason = payload.get("reason")
    if not isinstance(engine, str) or not engine.strip():
        raise AgentError(400, "engine is required", "bad_request")
    if not isinstance(prompt, str) or not prompt.strip():
        raise AgentError(400, "prompt is required", "bad_request")
    if not isinstance(reason, str) or not reason.strip():
        raise AgentError(400, "reason is required", "bad_request")
    engine, prompt, reason = engine.strip(), prompt.strip(), reason.strip()
    if len(prompt) > _MAX_PROMPT:
        raise AgentError(400, "prompt is too long", "bad_request")
    if len(reason) > _MAX_REASON:
        raise AgentError(400, "reason is too long", "bad_request")
    name = payload.get("name")
    if name is not None:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > _MAX_NAME:
            raise AgentError(400, "name must be a short string", "bad_request")
        if any(ord(ch) < 32 for ch in name):
            raise AgentError(400, "name must be a short string", "bad_request")
        name = name.strip()
    params = payload.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise AgentError(400, "params must be an object", "bad_request")
    unexpected = sorted(set(params) - _PARAM_KEYS - {"aspect_ratio", "resolution", "duration"})
    if unexpected:
        raise AgentError(400, f"unknown param: {unexpected[0]}", "bad_request")
    return {
        "engine": engine,
        "prompt": prompt,
        "reason": reason,
        "name": name,
        "params": params,
        "start_image": payload.get("start_image"),
        "end_image": payload.get("end_image"),
    }


def _local_engines() -> list[str]:
    from providers import PROVIDERS

    return sorted(pid for pid, info in PROVIDERS.items()
                  if isinstance(info, dict) and info.get("billing") == "local")


def _prepare(shot: dict[str, Any]) -> dict[str, Any]:
    from providers import PROVIDERS
    from services.generation_budget import is_local_provider

    engine = shot["engine"]
    if not is_local_provider(engine):
        names = ", ".join(_local_engines())
        raise AgentError(
            400,
            f"paid providers are refused: {engine} is not a local engine "
            f"(accepted: {names})",
            "refused_paid",
            engine=engine,
            reason=shot["reason"],
        )
    try:
        start = _as_data_uri(shot["start_image"], "start_image")
        end = _as_data_uri(shot["end_image"], "end_image")
    except AgentError as exc:
        exc.engine = engine
        exc.reason = shot["reason"]
        raise
    params = shot["params"]
    aspect, resolution, duration = _defaults(engine)
    if "aspect_ratio" in params:
        if not isinstance(params["aspect_ratio"], str):
            raise AgentError(400, "aspect_ratio must be a string", "bad_request",
                             engine=engine, reason=shot["reason"])
        aspect = params["aspect_ratio"]
    if "resolution" in params:
        if not isinstance(params["resolution"], str):
            raise AgentError(400, "resolution must be a string", "bad_request",
                             engine=engine, reason=shot["reason"])
        resolution = params["resolution"]
    if "duration" in params:
        try:
            duration = _as_int(params["duration"], "duration")
        except AgentError as exc:
            exc.engine = engine
            exc.reason = shot["reason"]
            raise
    extra = {key: params[key] for key in _PARAM_KEYS if key in params and params[key] is not None}
    info = PROVIDERS[engine]
    try:
        info["module"].build_workflow(shot["prompt"], {
            "aspect_ratio": aspect,
            "resolution": resolution,
            "duration": duration,
            "image_data_uri": start,
            "last_image_data_uri": end,
            "model_id": info["models"][0],
            "variant": info.get("variant"),
            **extra,
        })
    except ValueError as exc:
        raise AgentError(400, str(exc), "bad_request", engine=engine, reason=shot["reason"]) from exc
    return {
        "engine": engine,
        "prompt": shot["prompt"],
        "reason": shot["reason"],
        "name": shot["name"],
        "aspect_ratio": aspect,
        "resolution": resolution,
        "duration": duration,
        "extra": extra,
        "image_data_uri": start,
        "last_image_data_uri": end,
    }


def public_view(job: dict[str, Any]) -> dict[str, Any]:
    """Status shape the routes return. No prompt image and no token."""
    return {
        "id": job["id"],
        "state": job["state"],
        "error": job.get("error"),
        "output_path": job.get("output_path"),
        "started_at": job.get("started_at"),
        "finished_at": job.get("finished_at"),
        "engine": job["engine"],
        "reason": job["reason"],
        "name": job.get("name"),
    }


def _tag(exc: AgentError, payload: Any) -> AgentError:
    """Keep engine and reason on a refusal when the body named them."""
    if isinstance(payload, dict):
        engine, reason = payload.get("engine"), payload.get("reason")
        if exc.engine is None and isinstance(engine, str) and engine.strip():
            exc.engine = engine.strip()
        if exc.reason is None and isinstance(reason, str) and reason.strip():
            exc.reason = reason.strip()[:_MAX_REASON]
    return exc


def accept(requester: str, payload: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate, enforce caps and record one queued job.

    Returns ``(public job, private render snapshot)``. The snapshot carries
    image data URIs and is held only by the runner, never by the job record
    or the log. The accepted audit line is written under the same lock as the
    cap check so two concurrent calls cannot both pass the daily cap.
    """
    try:
        shot = _parse_shot(payload)
        prepared = _prepare(shot)
    except AgentError as exc:
        raise _tag(exc, payload) from exc
    engine, reason = prepared["engine"], prepared["reason"]
    try:
        limit_active = _cap("AGENT_RENDER_MAX_ACTIVE", 2)
        limit_daily = _cap("AGENT_RENDER_DAILY", 20)
    except AgentError as exc:
        exc.engine = engine
        exc.reason = reason
        exc.requester = requester
        raise
    with _lock:
        active = _active(requester)
        if active >= limit_active:
            raise AgentError(
                429,
                f"active render cap reached for {requester}: "
                f"{active} queued or running (limit {limit_active})",
                "rate_limited",
                requester=requester, engine=engine, reason=reason,
            )
        used = _accepted_today(requester)
        if used >= limit_daily:
            raise AgentError(
                429,
                f"daily render cap reached for {requester}: "
                f"{used} accepted today (limit {limit_daily})",
                "rate_limited",
                requester=requester, engine=engine, reason=reason,
            )
        job_id = f"ar_{uuid.uuid4().hex}"
        output_dir = output_root() / requester
        job = {
            "id": job_id,
            "requester": requester,
            "engine": engine,
            "reason": reason,
            "name": prepared["name"],
            "state": "queued",
            "error": None,
            "output_path": None,
            "started_at": None,
            "finished_at": None,
            "created_at": _now(),
        }
        snapshot = {
            "engine": engine,
            "prompt": prepared["prompt"],
            "aspect_ratio": prepared["aspect_ratio"],
            "resolution": prepared["resolution"],
            "duration": prepared["duration"],
            "extra": prepared["extra"],
            "image_data_uri": prepared["image_data_uri"],
            "last_image_data_uri": prepared["last_image_data_uri"],
            "output_dir": str(output_dir),
        }
        # Write the audit line before recording the job: a failed append must
        # not leave a queued job that no runner will ever start, holding an
        # active-cap slot and a daily-cap read nobody can see.
        _append_unlocked(requester, engine, reason, job_id, "accepted")
        _jobs[job_id] = job
    return job, snapshot


def schedule(job_id: str, snapshot: dict[str, Any]) -> None:
    task = asyncio.create_task(run_job(job_id, snapshot))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def get_job(requester: str, job_id: str) -> dict[str, Any]:
    if not _JOB_ID.fullmatch(job_id or ""):
        raise AgentError(404, "render job not found", "not_found", requester=requester)
    with _lock:
        job = _jobs.get(job_id)
        if job is None or job["requester"] != requester:
            raise AgentError(404, "render job not found", "not_found", requester=requester)
        return public_view(job)


def list_jobs(requester: str, requested: str | None) -> list[dict[str, Any]]:
    if requested is None or not str(requested).strip():
        raise AgentError(400, "requester is required", "bad_request", requester=requester)
    if requested != requester:
        raise AgentError(403, "requester does not match this token", "forbidden", requester=requester)
    with _lock:
        ordered = sorted(
            (job for job in _jobs.values() if job["requester"] == requester),
            key=lambda job: job["created_at"],
            reverse=True,
        )
        return [public_view(job) for job in ordered[:_LIST_LIMIT]]


def _finish(job_id: str, state: str, *, error: str | None = None, output_path: str | None = None) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        job["state"] = state
        job["error"] = error
        job["output_path"] = output_path
        job["finished_at"] = _now()


async def run_job(job_id: str, snapshot: dict[str, Any]) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None or job["state"] != "queued":
            return
        job["state"] = "running"
        job["started_at"] = _now()
    try:
        output = await _generate(job_id, snapshot)
    except asyncio.CancelledError:
        _finish(job_id, "failed", error="render was cancelled")
        raise
    except Exception as exc:  # noqa: BLE001 - the job record is the error channel
        message = str(exc) or exc.__class__.__name__
        _finish(job_id, "failed", error=message[:2000])
        return
    finally:
        snapshot["image_data_uri"] = None
        snapshot["last_image_data_uri"] = None
    _finish(job_id, "done", output_path=output)


async def _generate(job_id: str, snapshot: dict[str, Any]) -> str:
    from providers.base import generate_one

    holder = {job_id: {"videos": [{"index": 0, "status": "queued"}]}}
    output_dir = Path(snapshot["output_dir"])
    output_dir.mkdir(parents=True, exist_ok=True)
    await generate_one(
        job_id, 0, snapshot["engine"], snapshot["prompt"],
        snapshot["aspect_ratio"], snapshot["resolution"], snapshot["duration"],
        snapshot["image_data_uri"], holder,
        output_dir=output_dir,
        last_image_data_uri=snapshot["last_image_data_uri"],
        local_only=True,
        **snapshot["extra"],
    )
    entry = holder[job_id]["videos"][0]
    if entry.get("status") != "done" or not entry.get("file"):
        raise RuntimeError(entry.get("error") or "render failed")
    path = (output_dir / entry["file"]).resolve()
    if not path.is_file():
        raise RuntimeError("render finished without an output file")
    return str(path)


def _declared_length(content_length: str | None) -> int | None:
    """Parse a Content-Length header. Untrusted values are ignored."""
    if content_length is None:
        return None
    text = content_length.strip()
    if not text.isdigit():
        return None
    return int(text)


def _decode_body(raw: bytes | bytearray) -> Any:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AgentError(400, "body must be UTF-8 JSON", "bad_request") from exc
    try:
        return json.loads(text) if text.strip() else None
    except json.JSONDecodeError as exc:
        raise AgentError(400, "body must be JSON", "bad_request") from exc


def read_body(raw: bytes | bytearray) -> Any:
    if len(raw) > _MAX_BODY:
        raise AgentError(413, "request body is too large", "bad_request")
    return _decode_body(raw)


async def read_request_body(
    open_stream: Callable[[], AsyncIterator[bytes]],
    content_length: str | None = None,
) -> Any:
    """Read one JSON body, stopping once it passes ``_MAX_BODY``.

    A Content-Length over the limit is refused before ``open_stream`` is
    called. Otherwise each chunk is counted and the stream is not pulled
    again after the running total would pass the limit, so the rest of a
    large upload is never buffered. Cap checks run only after this returns.
    """
    announced = _declared_length(content_length)
    if announced is not None and announced > _MAX_BODY:
        raise AgentError(413, "request body is too large", "bad_request")
    buf = bytearray()
    async for chunk in open_stream():
        if not chunk:
            continue
        if len(chunk) > _MAX_BODY - len(buf):
            raise AgentError(413, "request body is too large", "bad_request")
        buf.extend(chunk)
    return read_body(buf)
