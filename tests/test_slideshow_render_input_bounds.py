"""Input bounds for POST /api/slideshow/render and cleanup of partial renders."""

import asyncio
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import slideshow


@pytest.fixture
def project_dirs(tmp_path, monkeypatch):
    images = tmp_path / "images"
    images.mkdir()
    (images / "a.png").write_bytes(b"png")
    out = tmp_path / "renders"
    out.mkdir()
    monkeypatch.setattr(slideshow, "get_project_slideshow_images_dir", lambda _p: images)
    monkeypatch.setattr(slideshow, "get_project_slideshow_dir", lambda _p: out)
    monkeypatch.setattr(slideshow, "jobs", {})
    return images, out


@pytest.fixture
def client(monkeypatch):
    queued = []
    monkeypatch.setattr(slideshow, "_run_render", lambda *args: queued.append(args))
    app = FastAPI()
    app.include_router(slideshow.router, prefix="/api/slideshow")
    test_client = TestClient(app)
    test_client.queued = queued
    return test_client


def _body(duration="2.0", fps=30, slides=None):
    if slides is None:
        slides = [{"image": "a.png", "duration": duration}]
    return {"project": "p", "slides": slides, "fps": fps}


@pytest.mark.parametrize("duration", [-1, 0, 1e9, 121])
def test_render_rejects_out_of_range_duration(client, duration):
    resp = client.post("/api/slideshow/render", json=_body(duration=duration))
    assert 400 <= resp.status_code < 500
    assert client.queued == []


def test_render_rejects_nan_duration_before_queuing(client):
    # Starlette's strict JSON parser may refuse a bare NaN with 400; either way it is a 4xx.
    resp = client.post(
        "/api/slideshow/render",
        content='{"project":"p","slides":[{"image":"a.png","duration":NaN}],"fps":30}',
        headers={"content-type": "application/json"},
    )
    assert resp.status_code == 422
    assert client.queued == []


@pytest.mark.parametrize("fps", [0, -5, 61, 100000])
def test_render_rejects_out_of_range_fps(client, fps):
    resp = client.post("/api/slideshow/render", json=_body(fps=fps))
    assert resp.status_code == 422
    assert client.queued == []


def test_render_rejects_too_many_slides(client):
    slides = [{"image": "a.png", "duration": 1.0}] * (slideshow.MAX_RENDER_SLIDES + 1)
    resp = client.post("/api/slideshow/render", json=_body(slides=slides))
    assert resp.status_code == 422
    assert client.queued == []


def test_render_accepts_valid_request(client):
    resp = client.post("/api/slideshow/render", json=_body(duration=2.5, fps=30))
    assert resp.status_code == 200
    assert "job_id" in resp.json()
    assert len(client.queued) == 1


def test_timed_out_render_removes_partial_output(project_dirs, monkeypatch):
    _images, out = project_dirs
    job_id = "abcdef12-0000-0000-0000-000000000000"
    partial = out / "slideshow_abcdef12.mp4"

    def fake_run(cmd, **kwargs):
        partial.write_bytes(b"half-written")
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))

    monkeypatch.setattr(slideshow.subprocess, "run", fake_run)
    slides = [slideshow.SlideConfig(image="a.png", duration=2.0)]

    slideshow._run_render(job_id, "p", slides, 30)

    assert not partial.exists()
    assert slideshow.jobs[job_id]["status"] == "error"
    listed = asyncio.run(slideshow.list_renders("p"))["renders"]
    assert listed == []


def test_failed_ffmpeg_removes_partial_output(project_dirs, monkeypatch):
    _images, out = project_dirs
    job_id = "11112222-0000-0000-0000-000000000000"
    partial = out / "slideshow_11112222.mp4"

    def fake_run(cmd, **kwargs):
        partial.write_bytes(b"half-written")
        return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"boom")

    monkeypatch.setattr(slideshow.subprocess, "run", fake_run)
    slides = [slideshow.SlideConfig(image="a.png", duration=2.0)]

    slideshow._run_render(job_id, "p", slides, 30)

    assert not partial.exists()
    assert slideshow.jobs[job_id]["status"] == "error"


def test_render_rejects_infinite_duration_with_422(client):
    # 1e999 parses to inf; the handler refuses it before queuing.
    resp = client.post(
        "/api/slideshow/render",
        content='{"project":"p","slides":[{"image":"a.png","duration":1e999}],"fps":30}',
        headers={"content-type": "application/json"},
    )
    assert resp.status_code == 422
    assert client.queued == []


@pytest.fixture
def render_client(monkeypatch):
    started = []
    monkeypatch.setattr(slideshow, "jobs", {})
    monkeypatch.setattr(slideshow, "_run_render_v2", lambda *args: started.append(args))
    monkeypatch.setattr(slideshow, "_run_meme_batch", lambda *args: started.append(args))
    app = FastAPI()
    app.include_router(slideshow.router, prefix="/api/slideshow")
    test_client = TestClient(app)
    test_client.started = started
    return test_client


def _v2_body(fps):
    return {
        "project": "p",
        "block1": {"images": ["a.jpg"], "duration": 2.0},
        "block2": {"source": "b.jpg", "source_type": "image", "duration": 2.0},
        "fps": fps,
    }


def _meme_body(fps):
    return {
        "project": "p",
        "images": ["a.jpg"],
        "batch_size": 1,
        "duration": 2.0,
        "fps": fps,
    }


@pytest.mark.parametrize("path,make_body", [
    ("/api/slideshow/render-v2", _v2_body),
    ("/api/slideshow/render-meme", _meme_body),
])
@pytest.mark.parametrize("fps", [0, -1, 61, 10000])
def test_v2_and_meme_reject_out_of_range_fps(render_client, path, make_body, fps):
    resp = render_client.post(path, json=make_body(fps))
    assert resp.status_code == 422
    assert "job_id" not in resp.json()
    assert slideshow.jobs == {}
    assert render_client.started == []
