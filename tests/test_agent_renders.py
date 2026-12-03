"""Agent render API: token, caps, local-only engines, log, CLI and ssh gate."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from providers import comfyui, replicate
from providers import backend_order
from routers.agent_renders import router as agent_router
from services import agent_renders as renders
from services import generation_budget

TOKEN = "tok-rt-ops-secret"
OTHER = "tok-ocean-secret"
AUTH = {"X-Agent-Token": TOKEN}
ROOT = Path(__file__).resolve().parents[1]
MP4 = b"agent-render-bytes"


def _shot(**overrides) -> dict:
    body = {
        "engine": "local-wan-t2v",
        "prompt": "a quiet harbor at dawn",
        "reason": "hq queue",
    }
    body.update(overrides)
    return body


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RENDER_TOKENS", f"rt-ops={TOKEN},ocean={OTHER}")
    monkeypatch.setenv("AGENT_RENDER_LOG", str(tmp_path / "agent_renders.jsonl"))
    monkeypatch.setenv("AGENT_RENDER_OUTPUT", str(tmp_path / "out"))
    monkeypatch.delenv("CONTENT_LAB_BACKEND_ORDER", raising=False)
    backend_order.reset()
    renders.reset()
    yield
    renders.reset()
    backend_order.reset()


@pytest.fixture
async def client():
    application = FastAPI()
    application.include_router(agent_router, prefix="/api/agent")
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


def _log_lines() -> list[dict]:
    path = renders.log_path()
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _stub_file(tmp_path: Path, monkeypatch, body: bytes = MP4):
    calls: list[dict] = []

    async def fake(prompt, params, client):
        dest = tmp_path / f"clip-{len(calls)}.mp4"
        dest.write_bytes(body)
        calls.append({"prompt": prompt, "image": params.get("image_data_uri")})
        return dest

    monkeypatch.setattr(comfyui, "generate", fake)
    return calls


async def _until(client, job_id: str) -> dict:
    body: dict = {}
    for _ in range(50):
        response = await client.get(f"/api/agent/renders/{job_id}", headers=AUTH)
        assert response.status_code == 200, response.text
        body = response.json()
        if body["state"] in {"done", "failed"}:
            return body
        await asyncio.sleep(0.02)
    raise AssertionError(f"job stayed {body.get('state')}: {body.get('error')}")


@pytest.mark.parametrize("headers", [{}, {"X-Agent-Token": "not-the-real-token"}])
async def test_missing_or_invalid_token_is_rejected(client, headers):
    response = await client.post("/api/agent/renders", headers=headers, json=_shot())
    assert response.status_code == 401
    assert response.json()["detail"] == "invalid or missing agent token"
    assert _log_lines()[-1]["result"] == "unauthorized"
    assert "not-the-real-token" not in renders.log_path().read_text(encoding="utf-8")


@pytest.mark.parametrize("value", [None, "", "   ", "not-a-pair", "rt-ops=same,ocean=same"])
async def test_unset_or_malformed_tokens_answer_503(client, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("AGENT_RENDER_TOKENS")
    else:
        monkeypatch.setenv("AGENT_RENDER_TOKENS", value)
    response = await client.post("/api/agent/renders", headers=AUTH, json=_shot())
    assert response.status_code == 503, response.text
    assert _log_lines()[-1]["result"] == "unconfigured"
    assert TOKEN not in renders.log_path().read_text(encoding="utf-8")


async def test_paid_engine_is_refused(client):
    response = await client.post("/api/agent/renders", headers=AUTH, json=_shot(engine="wan-t2v"))
    assert response.status_code == 400, response.text
    assert "paid providers are refused" in response.json()["detail"]
    line = _log_lines()[-1]
    assert line["result"] == "refused_paid"
    assert line["engine"] == "wan-t2v"
    assert line["requester"] == "rt-ops"
    assert line["id"] is None


async def test_active_cap_rejects_the_next_job(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RENDER_MAX_ACTIVE", "1")
    started = asyncio.Event()
    release = asyncio.Event()

    async def fake(prompt, params, client):
        started.set()
        await release.wait()
        dest = tmp_path / "clip.mp4"
        dest.write_bytes(MP4)
        return dest

    monkeypatch.setattr(comfyui, "generate", fake)
    first = await client.post("/api/agent/renders", headers=AUTH, json=_shot())
    assert first.status_code == 202, first.text
    await asyncio.wait_for(started.wait(), 2)
    second = await client.post("/api/agent/renders", headers=AUTH, json=_shot(reason="one more"))
    assert second.status_code == 429, second.text
    assert "active render cap reached" in second.json()["detail"]
    assert _log_lines()[-1]["result"] == "rate_limited"
    release.set()
    done = await _until(client, first.json()["id"])
    assert done["state"] == "done"


async def test_daily_cap_rejects_after_the_day_is_full(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RENDER_DAILY", "1")
    _stub_file(tmp_path, monkeypatch)
    first = await client.post("/api/agent/renders", headers=AUTH, json=_shot())
    assert first.status_code == 202, first.text
    await _until(client, first.json()["id"])
    second = await client.post("/api/agent/renders", headers=AUTH, json=_shot(reason="tomorrow"))
    assert second.status_code == 429, second.text
    assert "daily render cap reached" in second.json()["detail"]
    assert _log_lines()[-1]["result"] == "rate_limited"


_UNREAD = b"SENTINEL_UNREAD_BODY"


async def _post_chunks(
    chunks: list[bytes],
    *,
    token: bytes | None = TOKEN.encode(),
    content_length: bytes | None = None,
) -> tuple[int, dict, list[bytes]]:
    """POST chunked bytes through the production app and record each chunk it pulls."""
    from app import app

    received: list[bytes] = []
    index = 0

    async def receive():
        nonlocal index
        if index >= len(chunks):
            return {"type": "http.request", "body": b"", "more_body": False}
        body = chunks[index]
        index += 1
        received.append(body)
        return {"type": "http.request", "body": body, "more_body": index < len(chunks)}

    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"x-agent-token", token))
    if content_length is not None:
        headers.append((b"content-length", content_length))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/agent/renders",
        "raw_path": b"/api/agent/renders",
        "query_string": b"",
        "headers": headers,
        "client": ("127.0.0.1", 9),
        "server": ("test", 80),
    }
    messages: list[dict] = []

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    status = next(message["status"] for message in messages if message["type"] == "http.response.start")
    raw = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
    return status, json.loads(raw), received


async def test_an_oversized_body_is_refused_before_the_rest_is_read(monkeypatch):
    monkeypatch.setattr(renders, "_MAX_BODY", 10)
    status, body, received = await _post_chunks([b"0123456789", b"X", _UNREAD])
    assert status == 413
    assert body["detail"] == "request body is too large"
    assert received == [b"0123456789", b"X"]
    assert _log_lines()[-1]["result"] == "bad_request"
    assert _UNREAD.decode() not in renders.log_path().read_text(encoding="utf-8")


async def test_a_declared_oversize_is_refused_before_any_byte_is_read(monkeypatch):
    monkeypatch.setattr(renders, "_MAX_BODY", 10)
    status, body, received = await _post_chunks(
        [_UNREAD],
        content_length=b"11",
    )
    assert status == 413
    assert body["detail"] == "request body is too large"
    assert received == []
    assert _log_lines()[-1]["result"] == "bad_request"
    assert _UNREAD.decode() not in renders.log_path().read_text(encoding="utf-8")


async def test_an_over_cap_requester_still_stops_at_the_body_limit(monkeypatch):
    monkeypatch.setenv("AGENT_RENDER_MAX_ACTIVE", "0")
    monkeypatch.setattr(renders, "_MAX_BODY", 10)
    status, body, received = await _post_chunks([b"0123456789", b"X", _UNREAD])
    assert status == 413
    assert body["detail"] == "request body is too large"
    assert received == [b"0123456789", b"X"]
    assert _log_lines()[-1]["result"] == "bad_request"
    assert _UNREAD.decode() not in renders.log_path().read_text(encoding="utf-8")


async def test_missing_token_does_not_read_the_body():
    status, body, received = await _post_chunks([_UNREAD, b"more"], token=None)
    assert status == 401
    assert body["detail"] == "invalid or missing agent token"
    assert received == []
    assert _log_lines()[-1]["result"] == "unauthorized"
    assert _UNREAD.decode() not in renders.log_path().read_text(encoding="utf-8")


async def test_a_body_at_the_limit_is_accepted_and_one_byte_over_is_refused(client, tmp_path, monkeypatch):
    _stub_file(tmp_path, monkeypatch)
    raw = json.dumps(_shot()).encode("utf-8")
    monkeypatch.setattr(renders, "_MAX_BODY", len(raw))
    accepted = await client.post(
        "/api/agent/renders",
        headers={**AUTH, "content-type": "application/json"},
        content=raw,
    )
    assert accepted.status_code == 202, accepted.text
    monkeypatch.setattr(renders, "_MAX_BODY", len(raw) - 1)
    refused = await client.post(
        "/api/agent/renders",
        headers={**AUTH, "content-type": "application/json"},
        content=raw,
    )
    assert refused.status_code == 413, refused.text
    assert refused.json()["detail"] == "request body is too large"
    assert _log_lines()[-1]["result"] == "bad_request"


async def test_accepted_job_reaches_done_with_an_absolute_output(client, tmp_path, monkeypatch):
    calls = _stub_file(tmp_path, monkeypatch)
    image = tmp_path / "start.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"pixels")
    response = await client.post("/api/agent/renders", headers=AUTH, json=_shot(
        name="harbor", start_image=str(image.resolve()),
    ))
    assert response.status_code == 202, response.text
    assert response.json()["state"] == "queued"
    done = await _until(client, response.json()["id"])
    assert done["state"] == "done"
    assert done["error"] is None
    assert done["started_at"] and done["finished_at"]
    output = Path(done["output_path"])
    assert output.is_absolute() and output.is_file()
    assert output.read_bytes() == MP4
    assert calls and calls[0]["prompt"] == "a quiet harbor at dawn"
    assert calls[0]["image"].startswith("data:image/png;base64,")


@pytest.mark.parametrize("studio", ["down", "failed"])
async def test_backend_order_cannot_buy_a_paid_render(client, tmp_path, monkeypatch, studio):
    """The shipped order file maps local-wan-t2v to hosted wan-t2v and leaves paid fallback on."""
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", "50")
    backend_order.reset()
    store = tmp_path / "generation-budget.sqlite"
    monkeypatch.setattr(generation_budget, "jobs_store_path", lambda: store)
    hosted_calls: list[str] = []

    async def hosted(prompt, params, client):
        hosted_calls.append(params.get("model_id") or "")
        dest = tmp_path / "paid.mp4"
        dest.write_bytes(b"paid-bytes")
        return dest

    async def local(prompt, params, client):
        raise RuntimeError("ComfyUI unreachable" if studio == "down" else "ComfyUI render failed")

    async def readiness(client):
        if studio == "down":
            return False, "unreachable"
        return True, "ok"

    monkeypatch.setattr(replicate, "generate", hosted)
    monkeypatch.setattr(comfyui, "generate", local)
    monkeypatch.setattr(backend_order, "local_ready", readiness)
    response = await client.post("/api/agent/renders", headers=AUTH, json=_shot())
    assert response.status_code == 202, response.text
    failed = await _until(client, response.json()["id"])
    assert failed["state"] == "failed"
    assert "ComfyUI" in failed["error"]
    assert failed["output_path"] is None
    assert hosted_calls == []
    assert generation_budget.spent_usd_at(store) == 0


async def test_backend_order_still_serves_a_local_engine(client, tmp_path, monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    backend_order.reset()
    hosted_calls: list[str] = []

    async def hosted(prompt, params, client):
        hosted_calls.append("called")
        raise AssertionError("agent render called a hosted provider")

    async def down(client):
        return False, "unreachable"

    monkeypatch.setattr(replicate, "generate", hosted)
    monkeypatch.setattr(backend_order, "local_ready", down)
    _stub_file(tmp_path, monkeypatch)
    response = await client.post("/api/agent/renders", headers=AUTH, json=_shot())
    assert response.status_code == 202, response.text
    done = await _until(client, response.json()["id"])
    assert done["state"] == "done"
    assert Path(done["output_path"]).read_bytes() == MP4
    assert hosted_calls == []


async def test_a_failed_render_reports_the_error(client, monkeypatch):
    async def fake(prompt, params, client):
        raise RuntimeError("unet missing")

    monkeypatch.setattr(comfyui, "generate", fake)
    response = await client.post("/api/agent/renders", headers=AUTH, json=_shot())
    assert response.status_code == 202, response.text
    failed = await _until(client, response.json()["id"])
    assert failed["state"] == "failed"
    assert "unet missing" in failed["error"]
    assert failed["output_path"] is None


async def test_each_call_is_one_log_line_and_the_secret_stays_out(client, tmp_path, monkeypatch):
    _stub_file(tmp_path, monkeypatch)
    sentinel = "SENTINEL_IMAGE_BYTES"
    raw = b"\x89PNG\r\n\x1a\n" + sentinel.encode()
    encoded = base64.b64encode(raw).decode("ascii")
    await client.post("/api/agent/renders", json=_shot())
    await client.post("/api/agent/renders", headers={"X-Agent-Token": "not-the-real-token"}, json=_shot())
    await client.post("/api/agent/renders", headers=AUTH, json=_shot(engine="wan-t2v"))
    accepted = await client.post("/api/agent/renders", headers=AUTH, json=_shot(
        reason="log check", start_image=f"data:image/png;base64,{encoded}",
    ))
    assert accepted.status_code == 202, accepted.text
    lines = _log_lines()
    assert [line["result"] for line in lines] == [
        "unauthorized", "unauthorized", "refused_paid", "accepted",
    ]
    assert lines[-1]["id"] == accepted.json()["id"]
    assert lines[-1]["requester"] == "rt-ops"
    assert lines[-1]["engine"] == "local-wan-t2v"
    assert lines[-1]["reason"] == "log check"
    text = renders.log_path().read_text(encoding="utf-8")
    assert TOKEN not in text
    assert "not-the-real-token" not in text
    assert sentinel not in text
    assert encoded not in text
    assert all(set(line) == {"ts", "requester", "engine", "reason", "id", "result"} for line in lines)


async def test_list_returns_only_this_requesters_jobs(client, tmp_path, monkeypatch):
    _stub_file(tmp_path, monkeypatch)
    created = await client.post("/api/agent/renders", headers=AUTH, json=_shot(name="mine"))
    assert created.status_code == 202, created.text
    other = await client.post(
        "/api/agent/renders",
        headers={"X-Agent-Token": OTHER},
        json=_shot(reason="ocean's own"),
    )
    assert other.status_code == 202, other.text
    hidden = await client.get(f"/api/agent/renders/{other.json()['id']}", headers=AUTH)
    assert hidden.status_code == 404
    missing = await client.get("/api/agent/renders", headers=AUTH)
    assert missing.status_code == 400
    wrong = await client.get("/api/agent/renders", headers=AUTH, params={"requester": "ocean"})
    assert wrong.status_code == 403
    listed = await client.get("/api/agent/renders", headers=AUTH, params={"requester": "rt-ops"})
    assert listed.status_code == 200, listed.text
    ids = [job["id"] for job in listed.json()["jobs"]]
    assert ids == [created.json()["id"]]


def test_browser_api_key_neither_grants_nor_blocks(sync_client, tmp_path, monkeypatch):
    import app as app_module

    monkeypatch.setattr(app_module, "_APP_API_KEY", "browser-key")
    _stub_file(tmp_path, monkeypatch)
    browser = sync_client.post(
        "/api/agent/renders",
        headers={"X-API-Key": "browser-key"},
        json=_shot(),
    )
    assert browser.status_code == 401
    assert browser.json()["detail"] == "invalid or missing agent token"

    accepted = sync_client.post("/api/agent/renders", headers=AUTH, json=_shot())
    assert accepted.status_code == 202, accepted.text

    assert sync_client.get("/api/video/providers", headers=AUTH).status_code == 401
    assert sync_client.get(
        "/api/video/providers", headers={"X-API-Key": "browser-key"}
    ).status_code == 200


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_cli_submit_and_status_round_trip(tmp_path, monkeypatch):
    _stub_file(tmp_path, monkeypatch)
    application = FastAPI()
    application.include_router(agent_router, prefix="/api/agent")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        application, host="127.0.0.1", port=port, log_level="error", access_log=False,
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("test app did not start")
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "AGENT_RENDER_TOKEN": TOKEN,
            "AGENT_RENDER_REQUESTER": "rt-ops",
            "AGENT_RENDER_URL": f"http://127.0.0.1:{port}",
        }
        script = ROOT / "scripts" / "agent_render.py"

        def run(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(
                [sys.executable, str(script), *args],
                env=env, capture_output=True, text=True, timeout=30, check=False,
            )

        submitted = run(
            "submit", "--engine", "local-wan-t2v", "--prompt", "a quiet harbor at dawn",
            "--reason", "cli round trip", "--json",
        )
        assert submitted.returncode == 0, submitted.stderr
        job_id = json.loads(submitted.stdout)["id"]
        status = {}
        for _ in range(30):
            polled = run("status", job_id, "--json")
            assert polled.returncode == 0, polled.stderr
            status = json.loads(polled.stdout)
            if status["state"] in {"done", "failed"}:
                break
            time.sleep(0.05)
        assert status["state"] == "done", status
        assert Path(status["output_path"]).read_bytes() == MP4
        listed = run("list", "--json")
        assert listed.returncode == 0, listed.stderr
        assert job_id in [job["id"] for job in json.loads(listed.stdout)["jobs"]]
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def _gate(command: str, **extra_env: str) -> subprocess.CompletedProcess:
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", ""), "SSH_ORIGINAL_COMMAND": command}
    env.update(extra_env)
    return subprocess.run(
        ["bash", str(ROOT / "scripts" / "ocean_gate.sh")],
        env=env, capture_output=True, text=True, timeout=20, check=False,
    )


def test_ocean_gate_refuses_a_command_that_is_not_allowlisted():
    log_path = ROOT / "logs" / "ocean_gate.jsonl"
    if log_path.exists():
        log_path.unlink()
    refused = _gate("rm -rf /")
    assert refused.returncode == 126
    assert refused.stderr.startswith("refused:")
    sneaky = _gate("python3 /tmp/agent_render.py submit --reason hi")
    assert sneaky.returncode == 126
    assert "refused:" in sneaky.stderr
    other_uid = _gate("launchctl kickstart -k gui/999999/com.risingtides.comfyui")
    assert other_uid.returncode == 126
    assert "refused:" in other_uid.stderr
    injected = _gate(
        "python3 -c 'import os; os.system(\"id\")' gate-token-not-logged",
        AGENT_RENDER_TOKEN="gate-token-not-logged",
    )
    assert injected.returncode == 126
    assert injected.stderr.startswith("refused:")
    image_cmd = _gate("echo data:image/png;base64,SENTINELGATEIMAGE")
    assert image_cmd.returncode == 126
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert [line["result"] for line in lines] == ["refused", "refused", "refused", "refused", "refused"]
    assert "SENTINELGATEIMAGE" not in log_path.read_text(encoding="utf-8")
    assert "data:[redacted]" in lines[-1]["command"]
    assert "gate-token-not-logged" not in log_path.read_text(encoding="utf-8")
    assert "[redacted]" in lines[-1]["command"]

    script = ROOT / "scripts" / "agent_render.py"
    allowed = _gate(
        f"python3 {script} status ar_doesnotexist --json",
        AGENT_RENDER_TOKEN="gate-token-not-logged",
        AGENT_RENDER_URL="http://127.0.0.1:1",
    )
    assert allowed.returncode != 126
    assert "refused:" not in allowed.stderr
    assert "gate-token-not-logged" not in log_path.read_text(encoding="utf-8")
    last = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    assert last["result"] == "allowed" and last["reason"] == "status"
    log_path.unlink()
