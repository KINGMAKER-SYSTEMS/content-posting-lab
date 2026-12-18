"""Coverage for the cached-sound audio route's digit guard and 404.

`serve_sound_audio` is the only route that maps a caller-supplied `sound_id`
onto a file on the volume: TikTok sound IDs are numeric, and the digit check
is what keeps `../`-style segments from reaching the global sounds directory.
"""

import asyncio

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import project_manager
from routers import slideshow


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(project_manager, "PROJECTS_DIR", tmp_path / "projects")
    sounds_dir = tmp_path / "projects" / "sounds"
    sounds_dir.mkdir(parents=True)
    (sounds_dir / "123456789.mp3").write_bytes(b"\x00ID3fake-audio-bytes")
    app = FastAPI()
    app.include_router(slideshow.router, prefix="/api/slideshow")
    with TestClient(app) as test_client:
        yield test_client


def test_serves_cached_sound_audio(client):
    response = client.get("/api/slideshow/sounds/123456789/audio")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert response.content == b"\x00ID3fake-audio-bytes"


def test_numeric_id_without_cache_entry_is_404(client):
    response = client.get("/api/slideshow/sounds/987654321/audio")
    assert response.status_code == 404
    assert response.json()["detail"] == "Sound not cached"


def test_mixed_alphanumeric_segment_hits_the_digit_guard(client):
    response = client.get("/api/slideshow/sounds/12ab/audio")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid sound_id"


def test_url_encoded_dot_dot_segment_hits_the_digit_guard(client):
    # %2e%2e stays one path segment, decodes to ".." inside the handler,
    # and is refused by the digit check before any file lookup.
    response = client.get("/api/slideshow/sounds/%2e%2e/audio")
    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid sound_id"


@pytest.mark.parametrize("bad", ["..", "%2e%2e%2f123"])
def test_dot_dot_segments_never_reach_a_file(client, bad):
    # The HTTP transport normalizes dot segments before routing, so these are
    # refused one layer earlier than the handler's guard (422 route-shape
    # mismatch for "..", 404 no matching route for the decoded "../123").
    response = client.get(f"/api/slideshow/sounds/{bad}/audio")
    assert response.status_code != 200


def test_handler_digit_guard_refuses_dot_dot_directly(tmp_path, monkeypatch):
    monkeypatch.setattr(project_manager, "PROJECTS_DIR", tmp_path / "projects")
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(slideshow.serve_sound_audio(".."))
    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid sound_id"
