"""Recreate downloads may only target public http(s) hosts."""

import asyncio
import socket
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import clipper, recreate
from scraper import frame_extractor as fe


def _fake_getaddrinfo(host, port, *args, **kwargs):
    if host == "private.example":
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]
    if host == "cdn.example":
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
    raise OSError("unexpected host in test resolver")


NON_PUBLIC_URLS = [
    "http://127.0.0.1:8000/projects/p/videos/x.mp4",
    "http://localhost:8000/video.mp4",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5/internal.mp4",
    "https://private.example/clip.mp4",
]


@pytest.mark.parametrize("url", NON_PUBLIC_URLS)
def test_recreate_websocket_rejects_non_public_video_url(monkeypatch, url):
    downloads = []

    async def fake_download(*args, **kwargs):
        downloads.append(args)

    async def forbidden_pipeline(*args, **kwargs):
        pytest.fail("non-public video_url launched a pipeline")

    def forbidden_subprocess(*args, **kwargs):
        pytest.fail("non-public video_url reached a subprocess")

    monkeypatch.setattr(recreate, "_run_pipeline", forbidden_pipeline)
    monkeypatch.setattr(recreate, "_safe_recreate_job_dir", lambda *args: None)
    monkeypatch.setattr(fe, "download_video", fake_download)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden_subprocess)
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)

    app = FastAPI()
    app.include_router(recreate.router)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/safe-job") as ws:
            ws.send_json({"action": "start", "video_url": url})
            assert ws.receive_json() == {
                "event": "error",
                "error": "video_url must be a public http(s) URL",
            }
    assert downloads == []


def test_recreate_websocket_accepts_public_video_url(monkeypatch):
    launches = []

    async def fake_pipeline(job_id, video_url, project):
        launches.append((video_url, project))

    monkeypatch.setattr(recreate, "_run_pipeline", fake_pipeline)
    monkeypatch.setattr(recreate, "_safe_recreate_job_dir", lambda *args: None)
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)

    app = FastAPI()
    app.include_router(recreate.router)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/public-job") as ws:
            ws.send_json({
                "action": "start",
                "video_url": "https://cdn.example/clip.mp4",
                "project": "p",
            })
            ws.send_json({"action": "ping"})
            assert ws.receive_json() == {"event": "pong"}

    deadline = time.monotonic() + 2
    while not launches and time.monotonic() < deadline:
        time.sleep(0.01)
    assert launches == [("https://cdn.example/clip.mp4", "p")]


@pytest.mark.parametrize("url", NON_PUBLIC_URLS)
def test_clipper_download_url_rejects_non_public_video_url(monkeypatch, url):
    def forbidden(*args, **kwargs):
        pytest.fail("non-public video_url reached filesystem or subprocess work")

    monkeypatch.setattr(clipper, "_get_clipper_dir", forbidden)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)

    app = FastAPI()
    app.include_router(clipper.router)
    with TestClient(app) as client:
        response = client.post("/download-url", json={"video_url": url})
    assert response.status_code == 400
    assert response.json()["detail"] == "video_url must be a public http(s) URL"
