"""Signed media routes must not serve outside their job's artifact directory."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.control_plane as cp
from services.json_store import atomic_save

JOB_ID = "cpl-" + "a" * 16
TOKEN = "fixture-artifact-token"
CLIP_BYTES = b"fixture video bytes"
THUMB_BYTES = b"fixture jpeg bytes"


@pytest.fixture
def artifacts(tmp_path: Path, monkeypatch):
    root = tmp_path / "artifacts"
    root.mkdir()
    (root / "clip.mp4").write_bytes(CLIP_BYTES)
    (root / "thumb.jpg").write_bytes(THUMB_BYTES)
    job = {
        "jobId": JOB_ID,
        "status": "completed",
        "token": TOKEN,
        "recipeId": "fixture-recipe",
        "artifactRoot": str(root),
        "clips": [{
            "path": "clip.mp4",
            "name": "clip.mp4",
            "thumbnail": {"path": "thumb.jpg", "name": "thumb.jpg"},
        }],
    }
    store = tmp_path / "jobs.json"
    monkeypatch.setattr(cp, "_jobs_path", lambda: store)
    monkeypatch.setattr(cp, "_jobs_snapshot", None)
    monkeypatch.setattr(cp, "PROJECTS_DIR", tmp_path / "projects")

    def save():
        atomic_save(store, {
            "version": 1, "jobs": {JOB_ID: job},
            "byIdempotency": {}, "served": {},
        })

    save()
    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    with TestClient(app) as client:
        yield client, job, root, save


def url(artifact, index=0):
    return f"/api/control-plane/v1/jobs/{JOB_ID}/{artifact}/{index}"


@pytest.mark.parametrize("artifact,expected,media_type", [
    ("download", CLIP_BYTES, "video/mp4"),
    ("thumbnail", THUMB_BYTES, "image/jpeg"),
])
def test_signed_artifact_returns_exact_bytes(artifacts, artifact, expected, media_type):
    client, _, _, _ = artifacts
    response = client.get(url(artifact), params={"token": TOKEN})
    assert response.status_code == 200
    assert response.content == expected
    assert response.headers["content-type"] == media_type


@pytest.mark.parametrize("artifact", ["download", "thumbnail"])
@pytest.mark.parametrize("params", [{}, {"token": ""}])
def test_missing_or_empty_token_is_forbidden(artifacts, artifact, params):
    client, _, _, _ = artifacts
    assert client.get(url(artifact), params=params).status_code == 403


@pytest.mark.parametrize("artifact", ["download", "thumbnail"])
@pytest.mark.parametrize("index", [-1, 1, 100])
def test_index_outside_clip_list_is_not_found(artifacts, artifact, index):
    client, _, _, _ = artifacts
    assert client.get(url(artifact, index), params={"token": TOKEN}).status_code == 404


@pytest.mark.parametrize("artifact", ["download", "thumbnail"])
@pytest.mark.parametrize("path_kind", ["parent", "absolute", "symlink", "missing"])
def test_unsafe_or_missing_artifact_is_not_found(artifacts, artifact, path_kind):
    client, job, root, save = artifacts
    # The sibling shares the root's string prefix, but is not contained in it.
    outside = root.with_name("artifacts-outside")
    outside.mkdir()
    target = outside / "private.mp4"
    target.write_bytes(b"must not be served")
    if path_kind == "parent":
        path = "../artifacts-outside/private.mp4"
    elif path_kind == "absolute":
        path = str(target)
    elif path_kind == "symlink":
        (root / "linked.mp4").symlink_to(target)
        path = "linked.mp4"
    else:
        path = "missing.mp4"
    row = job["clips"][0]
    if artifact == "thumbnail":
        row = row["thumbnail"]
    row["path"] = path
    save()
    assert client.get(url(artifact), params={"token": TOKEN}).status_code == 404


@pytest.mark.parametrize("shape", ["absent", None, "not-a-dict", [], "no-root"])
def test_thumbnail_requires_descriptor_and_artifact_root(artifacts, shape):
    client, job, _, save = artifacts
    if shape == "absent":
        job["clips"][0].pop("thumbnail")
    elif shape == "no-root":
        job.pop("artifactRoot")
    else:
        job["clips"][0]["thumbnail"] = shape
    save()
    assert client.get(url("thumbnail"), params={"token": TOKEN}).status_code == 404
