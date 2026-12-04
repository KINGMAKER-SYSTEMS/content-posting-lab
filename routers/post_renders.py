"""Authenticated durable final-render preparation; independent of phone leases."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import logging
import threading
from pathlib import Path

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse

from routers.control_plane_recipes import require_control_plane_bearer
from services.post_render import PageCrop, good_boy_crop_enabled, source_duration_repair_enabled
from services.post_render_jobs import PostRenderJobs, RenderJobError, RenderJobSubmission
from services.post_render_timed import TimedPostRenderRequest
from services.slot_source_regeneration import SourceAckRequest, SourceRegenerationRequest

router = APIRouter()
_service = None
_service_lock = threading.Lock()
_startup_failure: str | None = None
_started_service: PostRenderJobs | None = None
_READINESS_QUEUE_TIMEOUT_SECONDS = 2.0


def service() -> PostRenderJobs:
    global _service
    root = os.getenv("CONTENT_LAB_POST_RENDER_ROOT", "")
    if not root or not Path(root).is_absolute():
        raise HTTPException(503, "Persistent post-render root is not configured")
    with _service_lock:
        if _service is None or _service.root != Path(root):
            _service = PostRenderJobs(Path(root))
        return _service


def start_workers() -> PostRenderJobs | None:
    global _startup_failure, _started_service
    if not os.getenv("CONTENT_LAB_POST_RENDER_ROOT"):
        return None
    try:
        jobs = service()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Legacy sync boot has no running loop; the source lane then fails
            # closed instead of spinning a private asyncio.run loop.
            loop = None
        set_source_loop = getattr(jobs, "set_source_loop", None)
        if set_source_loop is not None:
            set_source_loop(loop)
        jobs.start()
        _started_service = jobs
        _startup_failure = None
        return jobs
    except Exception as error:
        _startup_failure = str(error) or error.__class__.__name__
        logging.getLogger("content_lab.post_render_jobs").exception("post render worker startup failed")
        return None


async def readiness() -> tuple[bool, dict]:
    """Readiness for the configured post-render lane.

    Returns ``(ready, detail)``. An unconfigured lane is simply disabled (ready
    and inert); a configured lane that failed to start, or whose workers have
    all died, is NOT ready and reports a latched reason plus queue age.
    """
    if not os.getenv("CONTENT_LAB_POST_RENDER_ROOT"):
        return True, {"post_render": {"state": "disabled"}}
    if _startup_failure is not None:
        return False, {"post_render": {"state": "startup_failed", "reason": _startup_failure}}
    jobs = _started_service
    if jobs is None:
        return False, {"post_render": {"state": "not_started"}}
    alive = jobs.workers_alive()
    try:
        queue_age_ms = await asyncio.wait_for(
            asyncio.to_thread(jobs.queue_age_ms),
            timeout=_READINESS_QUEUE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        return False, {"post_render": {
            "state": "queue_check_failed",
            "reason": "queue_age_timeout",
            "workers": alive,
            "worker_count": jobs.worker_count,
        }}
    except Exception:
        logging.getLogger("content_lab.post_render_jobs").exception(
            "post render readiness queue check failed",
        )
        return False, {"post_render": {
            "state": "queue_check_failed",
            "reason": "queue_age_unavailable",
            "workers": alive,
            "worker_count": jobs.worker_count,
        }}
    detail = {
        "post_render": {
            "state": "healthy",
            "workers": alive,
            "worker_count": jobs.worker_count,
            "queue_age_ms": queue_age_ms,
        },
    }
    if jobs.worker_count and alive == 0:
        detail["post_render"]["state"] = "workers_died"
        detail["post_render"]["reason"] = "no_post_render_workers_alive"
        return False, detail
    return True, detail


def _authorize(authorization: str | None, page_id: str | None, *, expected: str | None = None):
    require_control_plane_bearer(authorization)
    if not page_id or len(page_id) > 512 or page_id.strip() != page_id:
        raise HTTPException(400, "X-RT-Page-Id header is required")
    if expected is not None and page_id != expected:
        raise HTTPException(404, "job not found")


def _http_error(error: RenderJobError):
    status = 404 if error.code in {"job_not_found", "artifact_not_found"} else 409
    if error.code in {"invalid_idempotency_key", "request_future_dated"}:
        status = 400
    raise HTTPException(status, error.code) from error


@router.post("/v1/post-renders", status_code=202)
def submit(body: RenderJobSubmission, authorization: str | None = Header(default=None),
           idempotency_key: str = Header(default=""), x_rt_page_id: str | None = Header(default=None)):
    _authorize(authorization, x_rt_page_id, expected=body.request.page_id)
    repair = body.request.source_duration_repair
    if repair is not None:
        if isinstance(body.request, TimedPostRenderRequest):
            code = "TIMED_REPAIR_UNSUPPORTED"
            logging.getLogger("content_lab.post_render_jobs").warning(
                "post render submit refused page=%s code=%s", body.request.page_id, code)
            raise HTTPException(422, code)
        if not source_duration_repair_enabled():
            code = "SOURCE_DURATION_REPAIR_UNSUPPORTED"
            logging.getLogger("content_lab.post_render_jobs").warning(
                "post render submit refused page=%s code=%s", body.request.page_id, code)
            raise HTTPException(422, code)
    try:
        return service().enqueue(body, idempotency_key)
    except RenderJobError as error:
        _http_error(error)


@router.get("/v1/post-renders/{job_id}")
def status(job_id: str, authorization: str | None = Header(default=None), x_rt_page_id: str | None = Header(default=None)):
    _authorize(authorization, x_rt_page_id)
    try:
        service().require_page(job_id, x_rt_page_id)
        return service().status(job_id)
    except RenderJobError as error:
        _http_error(error)


@router.post("/v1/post-renders/{job_id}/retry", status_code=202)
def retry(job_id: str, authorization: str | None = Header(default=None), x_rt_page_id: str | None = Header(default=None)):
    _authorize(authorization, x_rt_page_id)
    try:
        service().require_page(job_id, x_rt_page_id)
        return service().retry(job_id)
    except RenderJobError as error:
        _http_error(error)


@router.post("/v1/post-renders/{job_id}/regenerate-source", status_code=202)
def regenerate_source(job_id: str, body: SourceRegenerationRequest,
                      authorization: str | None = Header(default=None),
                      idempotency_key: str = Header(default=""),
                      x_rt_page_id: str | None = Header(default=None)):
    """Queue the original-master repair for one source-mismatched prepared job."""
    _authorize(authorization, x_rt_page_id)
    try:
        service().require_page(job_id, x_rt_page_id)
        return service().request_source_regeneration(job_id, x_rt_page_id, body, idempotency_key)
    except RenderJobError as error:
        _http_error(error)


@router.post("/v1/post-renders/{job_id}/provenance", status_code=202)
def provenance(job_id: str, body: RenderJobSubmission, authorization: str | None = Header(default=None),
               x_rt_page_id: str | None = Header(default=None)):
    _authorize(authorization, x_rt_page_id, expected=body.request.page_id)
    try:
        service().require_page(job_id, x_rt_page_id)
        return service().provide_provenance(job_id, body)
    except RenderJobError as error:
        _http_error(error)


@router.post("/v1/post-renders/{job_id}/acknowledge", status_code=202)
def acknowledge(job_id: str, authorization: str | None = Header(default=None), x_rt_page_id: str | None = Header(default=None),
               body: SourceAckRequest | None = Body(default=None)):
    _authorize(authorization, x_rt_page_id)
    try:
        service().require_page(job_id, x_rt_page_id)
        return service().acknowledge(job_id, source_ack=body)
    except RenderJobError as error:
        _http_error(error)


@router.post("/v1/post-renders/{job_id}/retire", status_code=202)
def retire(job_id: str, authorization: str | None = Header(default=None), x_rt_page_id: str | None = Header(default=None)):
    _authorize(authorization, x_rt_page_id)
    try:
        service().require_page(job_id, x_rt_page_id)
        return service().retire(job_id)
    except RenderJobError as error:
        _http_error(error)


@router.get("/v1/post-renders/{job_id}/artifacts/{kind}")
def artifact(job_id: str, kind: str, authorization: str | None = Header(default=None), x_rt_page_id: str | None = Header(default=None)):
    _authorize(authorization, x_rt_page_id)
    try:
        service().require_page(job_id, x_rt_page_id)
        path = service().artifact(job_id, kind)
    except RenderJobError as error:
        _http_error(error)
    media_type = {"final": "video/mp4", "qa": "image/jpeg", "receipt": "application/json",
                  "source": "video/mp4", "burned_final": "video/mp4", "burned_qa": "image/jpeg"}[kind]
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-store"})


def _crop_route_scope(request: Request):
    page_id = request.path_params["page_id"]
    _authorize(request.headers.get("authorization"), request.headers.get("x-rt-page-id"), expected=page_id)
    _crop_identity(request.headers.get("x-rt-crop-token"), request.path_params["client_id"], page_id)


# #179's middleware discovers this header-only dependency before parsing bodies.
_crop_route_scope.route_auth_before_body = True


@router.get("/v1/clients/{client_id}/pages/{page_id}/crop-image", dependencies=[Depends(_crop_route_scope)])
def crop_image(client_id: str, page_id: str):
    """Only a configured tenant/page principal may read this private source still."""
    try:
        return FileResponse(service().crop_image(client_id, page_id), media_type="image/jpeg",
                            headers={"Cache-Control": "private, no-store"})
    except RenderJobError as error:
        _http_error(error)


def _crop_identity(token, client_id, page_id):
    if not good_boy_crop_enabled():
        raise HTTPException(503, "Good Boy crop is disabled")
    # Separate scoped service identities: the shared Worker bearer alone grants
    # no tenant membership. Never accept client/page claims from URL or headers.
    try:
        principals = json.loads(os.environ["CONTENT_LAB_CROP_IDENTITIES"])
        if not isinstance(principals, list) or not principals:
            raise ValueError()
        tokens = set()
        for item in principals:
            if (not isinstance(item, dict) or set(item) != {"token", "client_id", "page_ids"}
                    or not isinstance(item["token"], str) or not item["token"]
                    or not isinstance(item["client_id"], str) or not item["client_id"]
                    or not isinstance(item["page_ids"], list) or not item["page_ids"]
                    or any(not isinstance(p, str) or not p for p in item["page_ids"])
                    or item["token"] in tokens):
                raise ValueError()
            tokens.add(item["token"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(503, "Crop identities are not configured") from None
    principal = next((item for item in principals if token and
        hmac.compare_digest(token.encode(), item["token"].encode())), None)
    if principal is None:
        raise HTTPException(401, "Invalid or missing crop identity")
    if principal["client_id"] != client_id or page_id not in principal["page_ids"]:
        raise HTTPException(404, "image not found")


@router.put("/v1/clients/{client_id}/pages/{page_id}/crop-target", dependencies=[Depends(_crop_route_scope)])
def crop_target(client_id: str, page_id: str, body: PageCrop):
    try:
        return service().set_crop_target(page_id, body)
    except RenderJobError as error:
        _http_error(error)
