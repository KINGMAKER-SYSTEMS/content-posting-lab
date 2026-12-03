"""Agent-facing local render routes (see services/agent_renders).

Every route requires ``X-Agent-Token`` matching one entry of
``AGENT_RENDER_TOKENS``. When that variable is unset the routes answer 503,
so a deployment that never configured an agent exposes nothing. The browser
API key neither grants nor blocks access.
"""

from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request

from services import agent_renders as renders

router = APIRouter()


def _http(exc: renders.AgentError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail)


@router.post("/renders", status_code=202)
async def create_render(
    request: Request,
    x_agent_token: str | None = Header(default=None),
):
    requester = None
    try:
        requester = renders.authenticate(x_agent_token)
    except renders.AgentError as exc:
        renders.audit(None, None, None, None, exc.result)
        raise _http(exc) from exc
    try:
        payload = await renders.read_request_body(
            request.stream,
            request.headers.get("content-length"),
        )
        job, snapshot = renders.accept(requester, payload)
    except renders.AgentError as exc:
        renders.audit(
            exc.requester or requester,
            exc.engine,
            exc.reason,
            None,
            exc.result,
        )
        raise _http(exc) from exc
    renders.schedule(job["id"], snapshot)
    return renders.public_view(job)


@router.get("/renders/{job_id}")
async def read_render(
    job_id: str,
    x_agent_token: str | None = Header(default=None),
):
    requester = None
    try:
        requester = renders.authenticate(x_agent_token)
        view = renders.get_job(requester, job_id)
    except renders.AgentError as exc:
        renders.audit(exc.requester or requester, exc.engine, exc.reason, None, exc.result)
        raise _http(exc) from exc
    renders.audit(requester, view["engine"], view["reason"], view["id"], "status")
    return view


@router.get("/renders")
async def list_renders(
    requester: str | None = None,
    x_agent_token: str | None = Header(default=None),
):
    owner = None
    try:
        owner = renders.authenticate(x_agent_token)
        jobs = renders.list_jobs(owner, requester)
    except renders.AgentError as exc:
        renders.audit(exc.requester or owner, None, None, None, exc.result)
        raise _http(exc) from exc
    renders.audit(owner, None, None, None, "list")
    return {"jobs": jobs}
