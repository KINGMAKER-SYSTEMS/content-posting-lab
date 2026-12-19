"""
TikTok upload engine router.
Manages upload job queue and cookie login sessions.
"""

import asyncio
import logging
import subprocess
import sys

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from services.upload import (
    UploadUnavailable,
    UploadReconciliationRequired,
    cancel_job,
    get_all_jobs,
    get_cookie_status,
    get_job,
    get_queue_stats,
    list_cookie_files,
    process_queue,
    require_upload_admission,
    require_upload_runtime,
    submit_job,
)

router = APIRouter()
logger = logging.getLogger(__name__)

# A task reserves its account before it starts the child and owns it until reaped.
_login_tasks: dict[str, asyncio.Task] = {}
# Strong references to in-flight queue wake tasks so the loop cannot GC them mid-run.
_queue_tasks: set[asyncio.Task] = set()


def _on_queue_task_done(task: asyncio.Task) -> None:
    _queue_tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("Upload queue wake task failed: %s", exc, exc_info=exc)


# ── Job submission ───────────────────────────────────────────────────────────


class SubmitRequest(BaseModel):
    video_path: str
    account_name: str
    description: str = ""
    hashtags: list[str] = []
    sound_name: str | None = None
    sound_aud_vol: str = "mix"
    schedule_time: str | None = None
    schedule_day: int | None = None
    copyrightcheck: bool = False
    headless: bool = True
    stealth: bool = True
    proxy: dict | None = None


@router.post("/submit")
async def submit_upload(req: SubmitRequest):
    """Queue a new upload job."""
    # Validate cookie exists
    cookie_status = get_cookie_status(req.account_name)
    if cookie_status == "missing":
        raise HTTPException(
            status_code=400,
            detail=f"No cookies for account '{req.account_name}'. Run login first.",
        )
    if cookie_status == "expired":
        raise HTTPException(
            status_code=400,
            detail=f"Cookies expired for account '{req.account_name}'. Re-login required.",
        )

    try:
        require_upload_admission()
    except UploadUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    try:
        submit_task = asyncio.create_task(asyncio.to_thread(
            submit_job,
            video_path=req.video_path,
            account_name=req.account_name,
            description=req.description,
            hashtags=req.hashtags,
            sound_name=req.sound_name,
            sound_aud_vol=req.sound_aud_vol,
            schedule_time=req.schedule_time,
            schedule_day=req.schedule_day,
            copyrightcheck=req.copyrightcheck,
            headless=req.headless,
            stealth=req.stealth,
            proxy=req.proxy,
        ))

        def wake_queued_job(done: asyncio.Task):
            if done.cancelled():
                return
            try:
                done.result()
            except Exception:
                return
            # The worker can finish after its request disconnects. Schedule
            # the durable queue once the job is actually persisted.
            task = asyncio.create_task(process_queue())
            _queue_tasks.add(task)
            task.add_done_callback(_on_queue_task_done)

        submit_task.add_done_callback(wake_queued_job)
        job = await asyncio.shield(submit_task)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UploadReconciliationRequired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except UploadUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="TikTok upload is unavailable: job storage write failed") from exc

    return {"job": job}


# ── Job listing + polling ────────────────────────────────────────────────────


@router.get("/jobs")
async def list_jobs():
    """List all upload jobs."""
    try:
        jobs = get_all_jobs()
        stats = get_queue_stats()
    except UploadUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"jobs": jobs, "stats": stats}


@router.get("/jobs/{job_id}")
async def poll_job(job_id: str):
    """Get status of a specific upload job."""
    try:
        job = get_job(job_id)
    except UploadUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job": job}


@router.post("/jobs/{job_id}/cancel")
async def cancel_upload(job_id: str):
    """Cancel a queued upload job."""
    try:
        job = cancel_job(job_id)
    except UploadUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=503, detail="TikTok upload is unavailable: job storage write failed") from exc
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job["status"] != "cancelled":
        raise HTTPException(
            status_code=409,
            detail=f"Cannot cancel job in '{job['status']}' state",
        )
    return {"job": job}


# ── Cookie management ────────────────────────────────────────────────────────


@router.get("/cookies")
async def list_cookies():
    """List all TikTok cookie files and their status."""
    cookies = list_cookie_files()
    return {"cookies": cookies}


@router.get("/cookies/{account_name}")
async def check_cookie(account_name: str):
    """Check cookie status for a specific account."""
    status = get_cookie_status(account_name)
    return {"account": account_name, "status": status}


async def _run_login(account_name: str, started: asyncio.Future):
    """Own the subprocess through exit, including after request cancellation."""
    try:
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                """
import sys
from tiktokautouploader import upload_tiktok
# Trigger login flow by attempting upload with headless=False
# This will open browser for manual login, save cookies, then we can cancel
try:
    upload_tiktok(
        video='__login_trigger__',
        description='',
        accountname=sys.argv[1],
        headless=False,
        stealth=True,
    )
except Exception:
    pass  # Expected — we just need the login/cookie save
""",
                account_name,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            started.set_exception(exc)
            return

        started.set_result(proc.pid)
        exit_code = await proc.wait()
        logger.info(
            "TikTok login for account %s (pid %s) exited with code %s",
            account_name, proc.pid, exit_code,
        )
    finally:
        if _login_tasks.get(account_name) is asyncio.current_task():
            del _login_tasks[account_name]


@router.post("/login/{account_name}")
async def trigger_login(account_name: str):
    """Open a visible browser for manual TikTok cookie acquisition."""
    try:
        require_upload_runtime()
    except UploadUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    if account_name in _login_tasks:
        raise HTTPException(status_code=409, detail="Login already in progress for this account")

    started = asyncio.get_running_loop().create_future()
    # Consume a launch exception even if the requesting client disconnects.
    started.add_done_callback(lambda result: result.exception() if not result.cancelled() else None)
    _login_tasks[account_name] = asyncio.create_task(_run_login(account_name, started))
    try:
        pid = await asyncio.shield(started)
        return {
            "status": "login_started",
            "account": account_name,
            "message": "Browser window opened. Complete the TikTok login manually.",
            "pid": pid,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to start login: {e}") from e


# ── Queue stats ──────────────────────────────────────────────────────────────


@router.get("/stats")
async def queue_stats():
    """Get upload queue statistics."""
    try:
        return get_queue_stats()
    except UploadUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
