"""Agent render API: token, caps, local-only engines, log, CLI and ssh gate."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shlex
import shutil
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


async def _assert_refused(
    client,
    response: httpx.Response,
    expected_detail: str,
    *,
    expected_engine: str | None = "local-wan-t2v",
    expected_reason: str | None = "hq queue",
    forbidden_in_log: tuple[str, ...] = (),
) -> None:
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == expected_detail
    lines = _log_lines()
    assert len(lines) == 1
    line = lines[0]
    assert set(line) == {"ts", "requester", "engine", "reason", "id", "result"}
    assert line["result"] == "bad_request"
    assert line["requester"] == "rt-ops"
    assert line["engine"] == expected_engine
    assert line["reason"] == expected_reason
    assert line["id"] is None
    log_text = renders.log_path().read_text(encoding="utf-8")
    assert TOKEN not in log_text
    for secret in forbidden_in_log:
        assert secret not in log_text
    assert renders._jobs == {}
    assert renders._active("rt-ops") == 0
    assert renders._accepted_today("rt-ops") == 0
    listed = await client.get("/api/agent/renders", headers=AUTH, params={"requester": "rt-ops"})
    assert listed.status_code == 200, listed.text
    assert listed.json()["jobs"] == []


@pytest.mark.parametrize(
    ("body", "expected_detail", "expected_engine", "expected_reason"),
    [
        pytest.param([], "body must be a JSON object", None, None, id="body-list"),
        pytest.param("not-an-object", "body must be a JSON object", None, None, id="body-str"),
        pytest.param(_shot(bogus=1), "unknown field: bogus", "local-wan-t2v", "hq queue", id="unknown-field"),
        pytest.param(
            _shot(z_extra=1, a_extra=2),
            "unknown field: a_extra",
            "local-wan-t2v",
            "hq queue",
            id="unknown-field-sorted",
        ),
        pytest.param(
            {"prompt": "a quiet harbor at dawn", "reason": "hq queue"},
            "engine is required",
            None,
            "hq queue",
            id="missing-engine",
        ),
        pytest.param(_shot(engine=""), "engine is required", None, "hq queue", id="empty-engine"),
        pytest.param(_shot(engine="   "), "engine is required", None, "hq queue", id="blank-engine"),
        pytest.param(_shot(engine=123), "engine is required", None, "hq queue", id="non-str-engine"),
        pytest.param(
            {"engine": "local-wan-t2v", "reason": "hq queue"},
            "prompt is required",
            "local-wan-t2v",
            "hq queue",
            id="missing-prompt",
        ),
        pytest.param(_shot(prompt=""), "prompt is required", "local-wan-t2v", "hq queue", id="empty-prompt"),
        pytest.param(_shot(prompt="   "), "prompt is required", "local-wan-t2v", "hq queue", id="blank-prompt"),
        pytest.param(_shot(prompt=123), "prompt is required", "local-wan-t2v", "hq queue", id="non-str-prompt"),
        pytest.param(
            {"engine": "local-wan-t2v", "prompt": "a quiet harbor at dawn"},
            "reason is required",
            "local-wan-t2v",
            None,
            id="missing-reason",
        ),
        pytest.param(_shot(reason=""), "reason is required", "local-wan-t2v", None, id="empty-reason"),
        pytest.param(_shot(reason="   "), "reason is required", "local-wan-t2v", None, id="blank-reason"),
        pytest.param(_shot(reason=123), "reason is required", "local-wan-t2v", None, id="non-str-reason"),
        pytest.param(
            _shot(prompt="p" * (renders._MAX_PROMPT + 1)),
            "prompt is too long",
            "local-wan-t2v",
            "hq queue",
            id="overlong-prompt",
        ),
        pytest.param(
            _shot(reason="r" * (renders._MAX_REASON + 1)),
            "reason is too long",
            "local-wan-t2v",
            "r" * renders._MAX_REASON,
            id="overlong-reason",
        ),
        pytest.param(
            _shot(name="n" * (renders._MAX_NAME + 1)),
            "name must be a short string",
            "local-wan-t2v",
            "hq queue",
            id="overlong-name",
        ),
        pytest.param(_shot(name=""), "name must be a short string", "local-wan-t2v", "hq queue", id="empty-name"),
        pytest.param(_shot(name="   "), "name must be a short string", "local-wan-t2v", "hq queue", id="blank-name"),
        pytest.param(_shot(name=42), "name must be a short string", "local-wan-t2v", "hq queue", id="non-str-name"),
        pytest.param(
            _shot(name="shot\n1"),
            "name must be a short string",
            "local-wan-t2v",
            "hq queue",
            id="name-newline",
        ),
        pytest.param(
            _shot(name="shot\x001"),
            "name must be a short string",
            "local-wan-t2v",
            "hq queue",
            id="name-nul",
        ),
        pytest.param(
            _shot(name="shot\t1"),
            "name must be a short string",
            "local-wan-t2v",
            "hq queue",
            id="name-tab",
        ),
        pytest.param(
            _shot(params=["fast"]),
            "params must be an object",
            "local-wan-t2v",
            "hq queue",
            id="params-list",
        ),
        pytest.param(
            _shot(params="fast"),
            "params must be an object",
            "local-wan-t2v",
            "hq queue",
            id="params-str",
        ),
        pytest.param(
            _shot(params={"bogus": 1}),
            "unknown param: bogus",
            "local-wan-t2v",
            "hq queue",
            id="unknown-param",
        ),
        pytest.param(
            _shot(params={"aspect_ratio": 16}),
            "aspect_ratio must be a string",
            "local-wan-t2v",
            "hq queue",
            id="aspect-ratio-int",
        ),
        pytest.param(
            _shot(params={"aspect_ratio": ["16:9"]}),
            "aspect_ratio must be a string",
            "local-wan-t2v",
            "hq queue",
            id="aspect-ratio-list",
        ),
        pytest.param(
            _shot(params={"resolution": 480}),
            "resolution must be a string",
            "local-wan-t2v",
            "hq queue",
            id="resolution-int",
        ),
        pytest.param(
            _shot(params={"resolution": None}),
            "resolution must be a string",
            "local-wan-t2v",
            "hq queue",
            id="resolution-null",
        ),
        pytest.param(
            _shot(params={"duration": True}),
            "duration must be a whole number",
            "local-wan-t2v",
            "hq queue",
            id="duration-true",
        ),
        pytest.param(
            _shot(params={"duration": False}),
            "duration must be a whole number",
            "local-wan-t2v",
            "hq queue",
            id="duration-false",
        ),
        pytest.param(
            _shot(params={"duration": 5.5}),
            "duration must be a whole number",
            "local-wan-t2v",
            "hq queue",
            id="duration-fractional",
        ),
        pytest.param(
            _shot(params={"duration": "5"}),
            "duration must be a whole number",
            "local-wan-t2v",
            "hq queue",
            id="duration-string",
        ),
        pytest.param(
            _shot(params={"duration": None}),
            "duration must be a whole number",
            "local-wan-t2v",
            "hq queue",
            id="duration-null",
        ),
    ],
)
async def test_shot_and_param_validation_refuses_bad_requests(
    client, body, expected_detail, expected_engine, expected_reason,
):
    sentinel = "SENTINEL_SHOT_IMAGE_BYTES"
    sentinel_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + sentinel.encode()).decode("ascii")
    payload = (
        {**body, "start_image": f"data:image/png;base64,{sentinel_b64}"}
        if isinstance(body, dict)
        else body
    )
    response = await client.post("/api/agent/renders", headers=AUTH, json=payload)
    await _assert_refused(
        client,
        response,
        expected_detail,
        expected_engine=expected_engine,
        expected_reason=expected_reason,
        forbidden_in_log=(sentinel, sentinel_b64),
    )


@pytest.mark.parametrize(
    ("case", "expected_detail"),
    [
        ("non-string", "start_image must be an image data URI or an absolute file path"),
        ("blank-string", "start_image must be an image data URI or an absolute file path"),
        ("relative-path", "start_image path must be absolute"),
        ("directory", "start_image path is not a file"),
        ("missing-file", "start_image path is not a file"),
        ("empty-file", "start_image is empty or too large"),
        ("oversized-file", "start_image is empty or too large"),
        ("text-renamed-png", "image must be png, jpeg or webp"),
        ("riff-not-webp", "image must be png, jpeg or webp"),
        ("non-image-data-uri", "start_image must be an image data URI or an absolute file path"),
        ("data-uri-without-comma", "start_image must be an image data URI or an absolute file path"),
        ("data-uri-over-limit", "start_image is too large"),
        ("end-image-relative-path", "end_image path must be absolute"),
        ("end-image-bad-bytes", "image must be png, jpeg or webp"),
    ],
)
async def test_image_validation_refuses_bad_paths_bytes_and_data_uris(
    client, tmp_path, monkeypatch, case, expected_detail,
):
    sentinel = "SENTINEL_BAD_IMAGE_BYTES"
    sentinel_b64 = base64.b64encode(sentinel.encode()).decode("ascii")
    field = "start_image"
    value: object
    if case == "non-string":
        value = 123
    elif case == "blank-string":
        value = "   "
    elif case == "relative-path":
        value = "relative/start.png"
    elif case == "directory":
        value = str(tmp_path)
    elif case == "missing-file":
        value = str(tmp_path / "does-not-exist.png")
    elif case == "empty-file":
        empty = tmp_path / "empty.png"
        empty.write_bytes(b"")
        value = str(empty.resolve())
    elif case == "oversized-file":
        monkeypatch.setattr(renders, "_MAX_IMAGE_BYTES", 32)
        huge = tmp_path / "huge.png"
        huge.write_bytes(b"\x89PNG\r\n\x1a\n" + (sentinel.encode() * 3))
        value = str(huge.resolve())
    elif case == "text-renamed-png":
        fake = tmp_path / "notes.png"
        fake.write_bytes(f"plain text {sentinel}".encode())
        value = str(fake.resolve())
    elif case == "riff-not-webp":
        fake = tmp_path / "clip.webp"
        fake.write_bytes(b"RIFF\x20\x00\x00\x00AVI " + sentinel.encode())
        value = str(fake.resolve())
    elif case == "non-image-data-uri":
        value = f"data:text/plain;base64,{sentinel_b64}"
    elif case == "data-uri-without-comma":
        value = f"data:image/png;base64{sentinel}"
    elif case == "data-uri-over-limit":
        monkeypatch.setattr(renders, "_MAX_DATA_URI", 32)
        raw = b"\x89PNG\r\n\x1a\n" + sentinel.encode()
        value = f"data:image/png;base64,{base64.b64encode(raw).decode('ascii')}"
    elif case == "end-image-relative-path":
        field = "end_image"
        value = "relative/end.png"
    elif case == "end-image-bad-bytes":
        field = "end_image"
        fake = tmp_path / "end.png"
        fake.write_bytes(f"not an image {sentinel}".encode())
        value = str(fake.resolve())
    else:
        raise AssertionError(f"unhandled case: {case}")

    response = await client.post(
        "/api/agent/renders",
        headers=AUTH,
        json=_shot(reason="image check", **{field: value}),
    )
    await _assert_refused(
        client,
        response,
        expected_detail,
        expected_engine="local-wan-t2v",
        expected_reason="image check",
        forbidden_in_log=(sentinel, sentinel_b64),
    )


@pytest.mark.parametrize(
    ("filename", "raw", "expected_mime"),
    [
        pytest.param("misnamed.jpg", b"\x89PNG\r\n\x1a\nSENTINEL_PNG_FILE", "image/png", id="png-as-jpg"),
        pytest.param("misnamed.png", b"\xff\xd8\xff\xe0SENTINEL_JPEG_FILE", "image/jpeg", id="jpeg-as-png"),
        pytest.param(
            "misnamed.png",
            b"RIFF\x24\x00\x00\x00WEBPSENTINEL_WEBP_FILE",
            "image/webp",
            id="webp-as-png",
        ),
    ],
)
async def test_valid_image_file_path_sniffs_mime_from_bytes_not_extension(
    client, tmp_path, monkeypatch, filename, raw, expected_mime,
):
    calls = _stub_file(tmp_path, monkeypatch)
    image = tmp_path / filename
    image.write_bytes(raw)
    response = await client.post(
        "/api/agent/renders",
        headers=AUTH,
        json=_shot(reason="mime sniff", start_image=str(image.resolve())),
    )
    assert response.status_code == 202, response.text
    done = await _until(client, response.json()["id"])
    assert done["state"] == "done"
    encoded = base64.b64encode(raw).decode("ascii")
    assert calls and calls[0]["image"] == f"data:{expected_mime};base64,{encoded}"
    log_text = renders.log_path().read_text(encoding="utf-8")
    assert "SENTINEL_" not in log_text
    assert encoded not in log_text


@pytest.mark.parametrize(
    ("body", "expected_engine", "expected_detail"),
    [
        pytest.param(
            _shot(reason="workflow check", params={"resolution": "1080p"}),
            "local-wan-t2v",
            "resolution must be 480p or 720p",
            id="invalid-resolution",
        ),
        pytest.param(
            _shot(reason="workflow check", params={"aspect_ratio": "4:3"}),
            "local-wan-t2v",
            "aspect ratio must be 16:9, 9:16 or 1:1",
            id="invalid-aspect-ratio",
        ),
        pytest.param(
            _shot(reason="workflow check", params={"go_fast": "yes"}),
            "local-wan-t2v",
            "go_fast must be a boolean",
            id="invalid-bool-param",
        ),
        pytest.param(
            _shot(engine="local-wan-i2v", reason="workflow check"),
            "local-wan-i2v",
            "Wan I2V requires an image — upload one before generating.",
            id="i2v-missing-image",
        ),
    ],
)
async def test_build_workflow_value_error_becomes_400(
    client, body, expected_engine, expected_detail,
):
    sentinel = "SENTINEL_WORKFLOW_IMAGE"
    sentinel_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + sentinel.encode()).decode("ascii")
    payload = dict(body)
    if expected_engine == "local-wan-t2v":
        payload["start_image"] = f"data:image/png;base64,{sentinel_b64}"
    response = await client.post("/api/agent/renders", headers=AUTH, json=payload)
    await _assert_refused(
        client,
        response,
        expected_detail,
        expected_engine=expected_engine,
        expected_reason="workflow check",
        forbidden_in_log=(sentinel, sentinel_b64),
    )


async def test_refusals_do_not_consume_active_or_daily_caps(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_RENDER_MAX_ACTIVE", "1")
    monkeypatch.setenv("AGENT_RENDER_DAILY", "1")
    _stub_file(tmp_path, monkeypatch)
    for bad in (
        _shot(extra="nope"),
        _shot(start_image="relative/start.png"),
        _shot(params={"resolution": "1080p"}),
    ):
        refused = await client.post("/api/agent/renders", headers=AUTH, json=bad)
        assert refused.status_code == 400, refused.text
    assert renders._active("rt-ops") == 0
    assert renders._accepted_today("rt-ops") == 0
    accepted = await client.post("/api/agent/renders", headers=AUTH, json=_shot())
    assert accepted.status_code == 202, accepted.text
    done = await _until(client, accepted.json()["id"])
    assert done["state"] == "done"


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


async def test_invalid_utf8_body_is_refused(client):
    raw = b"\xff\xfe{\x00bad"
    refused = await client.post(
        "/api/agent/renders",
        headers={**AUTH, "content-type": "application/json"},
        content=raw,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == "body must be UTF-8 JSON"
    lines = _log_lines()
    assert len(lines) == 1 and lines[0]["result"] == "bad_request"
    log = renders.log_path().read_bytes()
    assert raw not in log and TOKEN.encode() not in log


async def test_non_json_body_is_refused(client):
    raw = b"{not json"
    refused = await client.post(
        "/api/agent/renders",
        headers={**AUTH, "content-type": "application/json"},
        content=raw,
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"] == "body must be JSON"
    lines = _log_lines()
    assert len(lines) == 1 and lines[0]["result"] == "bad_request"
    log = renders.log_path().read_text(encoding="utf-8")
    assert raw.decode() not in log and TOKEN not in log


def test_declared_length_ignores_non_numeric_and_negative_headers():
    assert renders._declared_length("abc") is None
    assert renders._declared_length("-1") is None
    assert renders._declared_length(None) is None
    assert renders._declared_length(" 12 ") == 12


async def test_non_numeric_declared_length_still_accepts_a_small_body(tmp_path, monkeypatch):
    _stub_file(tmp_path, monkeypatch)
    raw = json.dumps(_shot()).encode("utf-8")
    status, body, received = await _post_chunks(
        [raw],
        content_length=b"abc",
    )
    assert status == 202
    assert body["state"] == "queued"
    assert received == [raw]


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


def _gate_tree(root: Path) -> tuple[Path, Path, Path]:
    scripts_dir = root / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    gate_script = scripts_dir / "ocean_gate.sh"
    shutil.copy2(ROOT / "scripts" / "ocean_gate.sh", gate_script)
    stub = scripts_dir / "agent_render.py"
    stub.write_text(
        "import json, sys\nprint(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    return gate_script, stub, root / "logs" / "ocean_gate.jsonl"


def _gate(gate_script: Path, command: str | None, **extra_env: str) -> subprocess.CompletedProcess:
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "")}
    if command is not None:
        env["SSH_ORIGINAL_COMMAND"] = command
    env.update(extra_env)
    return subprocess.run(
        ["bash", str(gate_script)],
        env=env, capture_output=True, text=True, timeout=20, check=False,
    )


def test_ocean_gate_refuses_a_command_that_is_not_allowlisted(tmp_path):
    gate_script, script, log_path = _gate_tree(tmp_path)
    refused = _gate(gate_script, "rm -rf /")
    assert refused.returncode == 126
    assert refused.stderr.startswith("refused:")
    sneaky = _gate(gate_script, "python3 /tmp/agent_render.py submit --reason hi")
    assert sneaky.returncode == 126
    assert "refused:" in sneaky.stderr
    other_uid = _gate(gate_script, "launchctl kickstart -k gui/999999/com.risingtides.comfyui")
    assert other_uid.returncode == 126
    assert "refused:" in other_uid.stderr
    injected = _gate(
        gate_script,
        "python3 -c 'import os; os.system(\"id\")' gate-token-not-logged",
        AGENT_RENDER_TOKEN="gate-token-not-logged",
    )
    assert injected.returncode == 126
    assert injected.stderr.startswith("refused:")
    image_cmd = _gate(gate_script, "echo data:image/png;base64,SENTINELGATEIMAGE")
    assert image_cmd.returncode == 126
    log_text = log_path.read_text(encoding="utf-8")
    lines = [json.loads(line) for line in log_text.splitlines()]
    assert [line["result"] for line in lines] == ["refused", "refused", "refused", "refused", "refused"]
    assert "SENTINELGATEIMAGE" not in log_text
    assert "data:[redacted]" in lines[-1]["command"]
    assert "gate-token-not-logged" not in log_text
    assert "[redacted]" in lines[3]["command"]

    allowed = _gate(
        gate_script,
        f"python3 {shlex.quote(str(script))} status ar_doesnotexist --json",
        AGENT_RENDER_TOKEN="gate-token-not-logged",
        AGENT_RENDER_URL="http://127.0.0.1:1",
    )
    assert allowed.returncode == 0, allowed.stderr
    assert "refused:" not in allowed.stderr
    assert json.loads(allowed.stdout) == ["status", "ar_doesnotexist", "--json"]
    final_log = log_path.read_text(encoding="utf-8")
    assert "gate-token-not-logged" not in final_log
    last = json.loads(final_log.splitlines()[-1])
    assert last["result"] == "allowed" and last["reason"] == "status"


@pytest.mark.parametrize(
    ("case", "expected_reason"),
    [
        pytest.param("unset", "empty command", id="unset-command"),
        pytest.param("empty", "empty command", id="empty-command"),
        pytest.param("whitespace", "empty command", id="whitespace-command"),
        pytest.param("newline", "command contains a newline", id="newline"),
        pytest.param("carriage-return", "command contains a newline", id="carriage-return"),
        pytest.param("unparsable-quote", "could not parse the command", id="unparsable-quote"),
        pytest.param("bogus-subcommand", "command is not allowlisted", id="bogus-subcommand"),
        pytest.param("python-flag", "command is not allowlisted", id="python-flag"),
        pytest.param("symlink-with-python", "command is not allowlisted", id="symlink-with-python"),
        pytest.param("symlink-direct", "command is not allowlisted", id="symlink-direct"),
    ],
)
def test_ocean_gate_refuses_malformed_and_disallowed_commands(tmp_path, case, expected_reason):
    gate_script, script, log_path = _gate_tree(tmp_path)
    quoted_script = shlex.quote(str(script))

    decoy = tmp_path / "decoy.py"
    decoy.write_text("print('DECOY_EXECUTED')\n", encoding="utf-8")
    fake_dir = tmp_path / "elsewhere"
    fake_dir.mkdir()
    fake_link = fake_dir / "agent_render.py"
    fake_link.symlink_to(decoy)
    quoted_link = shlex.quote(str(fake_link))

    commands: dict[str, str | None] = {
        "unset": None,
        "empty": "",
        "whitespace": "   \t  ",
        "newline": f"python3 {quoted_script} list\nid",
        "carriage-return": f"python3 {quoted_script} list\rid",
        "unparsable-quote": f"python3 {quoted_script} submit --reason 'unterminated",
        "bogus-subcommand": f"python3 {quoted_script} bogus-subcommand",
        "python-flag": f"python3 -I {quoted_script} submit --reason hi",
        "symlink-with-python": f"python3 {quoted_link} submit --reason hi",
        "symlink-direct": f"{quoted_link} status ar_1",
    }

    result = _gate(gate_script, commands[case])
    assert result.returncode == 126
    assert f"refused: {expected_reason}" in result.stderr
    assert "DECOY_EXECUTED" not in result.stdout
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1
    assert lines[0]["result"] == "refused"
    assert lines[0]["reason"] == expected_reason


def test_ocean_gate_allows_no_interpreter_form(tmp_path):
    gate_script, script, log_path = _gate_tree(tmp_path)
    allowed = _gate(
        gate_script,
        f"{shlex.quote(str(script))} status ar_123 --json",
    )
    assert allowed.returncode == 0, allowed.stderr
    assert "refused:" not in allowed.stderr
    assert json.loads(allowed.stdout) == ["status", "ar_123", "--json"]
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1
    assert lines[0]["result"] == "allowed"
    assert lines[0]["reason"] == "status"


def test_ocean_gate_exits_126_when_log_dir_is_unwritable(tmp_path):
    # Case 1: logs path blocked by a regular file (fails os.makedirs even as root).
    file_root = tmp_path / "blocked-file"
    gate_script, script, _ = _gate_tree(file_root)
    (file_root / "logs").write_text("not a directory", encoding="utf-8")

    for cmd in ("rm -rf /", f"{shlex.quote(str(script))} status ar_1"):
        res = _gate(gate_script, cmd)
        assert res.returncode == 126
        assert "could not write the gate log" in res.stderr
        assert res.stdout == ""

    # Case 2: read-only logs directory (when not running as root).
    if os.geteuid() != 0:
        ro_root = tmp_path / "readonly-dir"
        ro_gate, ro_script, _ = _gate_tree(ro_root)
        ro_logs = ro_root / "logs"
        ro_logs.mkdir()
        ro_logs.chmod(0o500)
        try:
            for cmd in ("rm -rf /", f"{shlex.quote(str(ro_script))} status ar_1"):
                res = _gate(ro_gate, cmd)
                assert res.returncode == 126
                assert "could not write the gate log" in res.stderr
                assert res.stdout == ""
        finally:
            ro_logs.chmod(0o700)
