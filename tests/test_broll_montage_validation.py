"""Input validation for POST /api/slideshow/broll-montage.

The endpoint must refuse non-finite numbers, out-of-range fps/crf/broll_start
and a cut cadence that would build an unbounded ffmpeg input/filter graph,
answering 400 before any job is queued.
"""

import pytest
from fastapi.testclient import TestClient

import app as app_module
from routers import slideshow


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(slideshow, "jobs", {})
    return TestClient(app_module.app)


BASE = {"project": "p", "broll_filename": "base.mp4"}


@pytest.mark.parametrize(
    "field,value",
    [
        ("duration", "NaN"),
        ("duration", "Infinity"),
        ("opacity", "NaN"),
        ("opacity", "Infinity"),
        ("photo_fps", "NaN"),
        ("photo_fps", "Infinity"),
        ("shuffle_speed", "NaN"),
        ("shuffle_speed", "Infinity"),
        ("broll_start", "NaN"),
        ("broll_start", "Infinity"),
        ("broll_start", "-1"),
        ("output_fps", 0),
        ("output_fps", slideshow.MAX_RENDER_FPS + 1),
        ("crf", -1),
        ("crf", 52),
        ("duration", 120),
        ("photo_fps", 50),
        ("shuffle_speed", 0.02),
    ],
)
def test_broll_montage_refuses_unbounded_or_non_finite_inputs(client, field, value):
    payload = {**BASE, field: value}
    if field in {"photo_fps", "shuffle_speed"}:
        payload["duration"] = 120
    # Raw JSON so NaN/Infinity tokens reach the endpoint.
    import json

    body = json.dumps(payload)
    response = client.post(
        "/api/slideshow/broll-montage",
        content=body,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400, response.text
    assert slideshow.jobs == {}


def test_broll_montage_accepts_bounded_request(client, monkeypatch):
    monkeypatch.setattr(slideshow, "_run_broll_montage", lambda *a: None)
    response = client.post(
        "/api/slideshow/broll-montage",
        json={**BASE, "duration": 8, "photo_fps": 5.5, "output_fps": 30, "crf": 18},
    )
    assert response.status_code == 200, response.text
    assert "job_id" in response.json()
    assert len(slideshow.jobs) == 1
