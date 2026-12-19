"""Debug API router — real-time log access for agents and debugging.

Endpoints:
  GET  /api/debug/logs          — query recent logs (filtered)
  GET  /api/debug/stream        — SSE stream of live log events
  GET  /api/debug/jobs/{job_id} — full trace for a specific job
  GET  /api/debug/errors        — recent errors with tracebacks
  GET  /api/debug/health        — system state snapshot
  POST /api/debug/clear         — clear the log buffer
"""

import asyncio
import hmac
import json
import logging
import os
import time

from fastapi import APIRouter, Query, Request, Header, HTTPException, Depends
from fastapi.responses import StreamingResponse

import debug_logger

log = logging.getLogger("debug")


def _is_deployed() -> bool:
    """True on Railway (any deployed env). Same signal clipper.py uses to detect prod."""
    return bool(os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_SERVICE_ID"))


def _gate_debug(x_agent_key: str | None = Header(default=None)) -> None:
    """Gate ALL debug endpoints behind MINIAPP_AGENT_KEY. These expose internal
    logs/errors/health/the ring buffer — they must not be public in prod (the ring buffer also
    carried recoverable API-key fragments before the app.py logging was scrubbed).

    Posture:
      - key set   → require a matching X-Agent-Key (everywhere).
      - key unset + deployed (Railway) → fail closed: deny. Never expose debug in prod unguarded.
      - key unset + local dev → open, for convenience.
    """
    expected = os.getenv("MINIAPP_AGENT_KEY", "").strip()
    if not expected:
        if _is_deployed():
            raise HTTPException(status_code=503, detail="debug endpoints disabled (set MINIAPP_AGENT_KEY)")
        return
    # Constant-time compare on UTF-8 bytes, the same check miniapp and telegram apply to this
    # key: a short-circuit string compare would leak it, and non-ASCII input must be refused
    # rather than raise (a TypeError here would answer 500).
    supplied = x_agent_key.strip() if isinstance(x_agent_key, str) else ""
    if not supplied or not hmac.compare_digest(
        supplied.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="invalid or missing agent key")


# router-level dependency → applies to every debug route (logs, stream, jobs, errors, health, clear)
router = APIRouter(dependencies=[Depends(_gate_debug)])


@router.get("/logs")
async def get_logs(
    level: str | None = Query(None, description="Min level: DEBUG, INFO, WARNING, ERROR"),
    module: str | None = Query(None, description="Module name prefix filter"),
    job_id: str | None = Query(None, description="Exact job_id filter"),
    since: float | None = Query(None, description="Unix epoch — entries after this time"),
    limit: int = Query(200, ge=1, le=5000, description="Max entries (newest first)"),
    search: str | None = Query(None, description="Substring search in message"),
):
    """Query recent logs with optional filters. Returns newest first."""
    entries = debug_logger.query(
        level=level,
        module=module,
        job_id=job_id,
        since=since,
        limit=limit,
        search=search,
    )
    return {"count": len(entries), "entries": entries}


def _serialize_sse_entry(entry: dict) -> str:
    """Serialize a log entry for SSE without letting odd extra_data kill the stream."""
    try:
        return json.dumps(entry, default=str)
    except TypeError:
        safe = {k: v for k, v in entry.items() if k != "extra"}
        if "extra" in entry:
            safe["extra"] = str(entry["extra"])
        return json.dumps(safe, default=str)


@router.get("/stream")
async def stream_logs(
    request: Request,
    level: str | None = Query(None, description="Min level filter for stream"),
    module: str | None = Query(None, description="Module prefix filter for stream"),
    job_id: str | None = Query(None, description="Job ID filter for stream"),
):
    """SSE stream of live log events. Agents subscribe here for real-time monitoring.

    Sends `data: {json}` lines. Each event is a structured log entry.
    Connection stays open until client disconnects.

    Supports optional filters so agents can subscribe to only relevant events.
    """
    level_order = {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3, "CRITICAL": 4}
    min_level = level_order.get((level or "").upper(), 0)

    async def event_generator():
        q = debug_logger.subscribe()
        try:
            # Send initial keepalive
            yield f"data: {json.dumps({'event': 'connected', 'ts': time.time()})}\n\n"

            while True:
                # Check if client disconnected
                if await request.is_disconnected():
                    break

                try:
                    entry = await asyncio.wait_for(q.get(), timeout=30.0)

                    # Apply filters
                    if min_level > 0 and level_order.get(entry["level"], 0) < min_level:
                        continue
                    if module and not entry["module"].startswith(module):
                        continue
                    if job_id and entry.get("job_id") != job_id:
                        continue

                    yield f"data: {_serialize_sse_entry(entry)}\n\n"

                except asyncio.TimeoutError:
                    # Send keepalive ping every 30s
                    yield f"data: {json.dumps({'event': 'ping', 'ts': time.time()})}\n\n"

        finally:
            debug_logger.unsubscribe(q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/jobs/{job_id}")
async def get_job_logs(job_id: str):
    """Get all log entries for a specific job in chronological order.

    Useful for tracing the full lifecycle of a video generation,
    caption scrape, clip batch, or burn operation.
    """
    entries = debug_logger.query_job(job_id)
    return {
        "job_id": job_id,
        "count": len(entries),
        "entries": entries,
    }


@router.get("/errors")
async def get_errors(
    limit: int = Query(50, ge=1, le=500, description="Max errors to return"),
):
    """Get recent errors with full tracebacks. No truncation."""
    entries = debug_logger.query_errors(limit=limit)
    return {"count": len(entries), "entries": entries}


def _collect_active(rows, build) -> dict:
    """Apply ``build(row)`` to each (id, row); None or a malformed row is omitted."""
    out: dict = {}
    for jid, row in rows:
        try:
            entry = build(row)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if entry is not None:
            out[jid] = entry
    return out


def _video_entry(job):
    videos = job.get("videos", [])
    statuses = []
    for video in videos:
        # A missing status is a shape change, not an in-progress job.
        if not isinstance(video, dict) or "status" not in video:
            raise TypeError("malformed video row")
        statuses.append(video["status"])
    if not any(status not in ("done", "error") for status in statuses):
        return None
    return {
        "provider": job.get("provider"),
        "project": job.get("project"),
        "status": statuses,
    }


def _clip_entry(job):
    if job.get("status") != "running":
        return None
    return {"status": job.get("status"), "clip": job.get("clip"), "total": job.get("total")}


def _burn_entry(items):
    if not any(v.get("status") in ("queued", "burning") for v in items.values()):
        return None
    return {
        "total": len(items),
        "done": sum(1 for v in items.values() if v.get("status") in ("done", "error")),
    }


@router.get("/health")
async def debug_health():
    """System state snapshot — buffer stats, active subscribers, module breakdown."""
    stats = debug_logger.get_stats()

    # Also report active jobs from video/clipper/burn routers. A row whose shape
    # drifted (missing key, non-dict value) is skipped instead of failing the probe.
    active_jobs: dict = {}
    try:
        from routers.video import jobs as video_jobs
        active_video = _collect_active(list(video_jobs.items()), _video_entry)
        if active_video:
            active_jobs["video"] = active_video
    except ImportError:
        pass

    try:
        from routers.clipper import _batch_jobs
        active_clip = _collect_active(list(_batch_jobs.items()), _clip_entry)
        if active_clip:
            active_jobs["clipper"] = active_clip
    except ImportError:
        pass

    try:
        from routers.burn import _burn_jobs
        active_burn = _collect_active(list(_burn_jobs.items()), _burn_entry)
        if active_burn:
            active_jobs["burn"] = active_burn
    except ImportError:
        pass

    return {
        "buffer": stats,
        "active_jobs": active_jobs,
    }


@router.post("/clear")
async def clear_logs():
    """Clear the log buffer."""
    debug_logger.clear()
    log.info("Log buffer cleared via API")
    return {"ok": True}
