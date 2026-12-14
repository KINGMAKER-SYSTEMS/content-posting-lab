"""Path containment for the caption rename, export and scrape routes.

Every caption batch is one real, non-symlinked directory directly under the
project's ``captions/`` dir. These tests drive the three routes that used to
join caller-controlled names onto that directory without a containment check
(``POST /api/captions/rename-batch``, ``GET /api/captions/export/{username}``
and the WebSocket scrape pipeline) and assert that:

* traversal, absolute paths, dot segments, hidden names and symlinks are
  refused with HTTP 400, and
* files outside ``captions/`` (a sentinel in the projects volume root) stay
  exactly as they were, with nothing new written into the project root.
"""

import asyncio
from pathlib import Path

import pytest

from project_manager import get_project_caption_dir
from routers import captions as captions_router

SENTINEL_TEXT = '{"pages": []}'


def _guarded_project(sync_client, name="Safety Suite"):
    """Create a project plus a sentinel file in the projects volume root."""
    assert sync_client.post("/api/projects", json={"name": name}).status_code == 201
    slug = name.lower().replace(" ", "-")
    captions = get_project_caption_dir(slug)
    volume_root = captions.parent.parent  # projects/
    protected = volume_root / "page_roster.json"
    protected.write_text(SENTINEL_TEXT, encoding="utf-8")
    return slug, captions, protected


def _symlink_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):  # pragma: no cover - platform dependent
        pytest.skip("symlinks unavailable on this platform")


def _batch(captions: Path, name: str, text: str = "video_id,caption\n1,hello\n") -> Path:
    path = captions / name
    path.mkdir(parents=True, exist_ok=True)
    (path / "captions.csv").write_text(text, encoding="utf-8")
    return path


# ── POST /api/captions/rename-batch ───────────────────────────────────────


def test_rename_batch_rejects_traversal_old_name(sync_client):
    slug, captions, protected = _guarded_project(sync_client)

    resp = sync_client.post(
        "/api/captions/rename-batch",
        json={
            "project": slug,
            "old_name": "../../page_roster.json",
            "new_name": "stolen",
        },
    )
    assert resp.status_code == 400
    assert protected.read_text(encoding="utf-8") == SENTINEL_TEXT
    assert not (captions / "stolen").exists()


def test_rename_batch_rejects_absolute_old_name(sync_client):
    slug, captions, protected = _guarded_project(sync_client)

    resp = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": slug, "old_name": str(protected), "new_name": "stolen"},
    )
    assert resp.status_code == 400
    assert protected.read_text(encoding="utf-8") == SENTINEL_TEXT
    assert not (captions / "stolen").exists()


@pytest.mark.parametrize("old_name", ["..", ".", ".hidden", "sub/child", "a..b"])
def test_rename_batch_rejects_unsafe_old_name(sync_client, old_name):
    slug, captions, protected = _guarded_project(sync_client)
    _batch(captions, "artistA")

    resp = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": slug, "old_name": old_name, "new_name": "renamed"},
    )
    assert resp.status_code == 400
    assert (captions / "artistA" / "captions.csv").exists()
    assert not (captions / "renamed").exists()
    assert protected.read_text(encoding="utf-8") == SENTINEL_TEXT


@pytest.mark.parametrize(
    "new_name",
    ["", "..", ".", "../", ".hidden", ".hidden/..", "a/b", "a\\b", "x..y", "/tmp/stolen"],
)
def test_rename_batch_rejects_unsafe_new_name(sync_client, new_name):
    slug, captions, protected = _guarded_project(sync_client)
    _batch(captions, "artistA")

    resp = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": slug, "old_name": "artistA", "new_name": new_name},
    )
    assert resp.status_code == 400
    assert (captions / "artistA" / "captions.csv").exists()
    assert protected.read_text(encoding="utf-8") == SENTINEL_TEXT
    # Nothing new appeared beside the batch inside captions/
    assert [p.name for p in captions.iterdir()] == ["artistA"]


def test_rename_batch_rejects_symlinked_old_name(sync_client, tmp_path):
    slug, captions, protected = _guarded_project(sync_client)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "captions.csv").write_text("video_id,caption\n1,secret\n", encoding="utf-8")
    _symlink_or_skip(captions / "linked", outside)

    resp = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": slug, "old_name": "linked", "new_name": "moved"},
    )
    assert resp.status_code == 400
    assert (outside / "captions.csv").read_text(encoding="utf-8").endswith("1,secret\n")
    assert not (captions / "moved").exists()
    assert (captions / "linked").is_symlink()


def test_rename_batch_rejects_symlinked_new_name(sync_client, tmp_path):
    slug, captions, protected = _guarded_project(sync_client)
    _batch(captions, "artistA")
    dangling_target = tmp_path / "escape" / "artistA"
    _symlink_or_skip(captions / "escape_link", dangling_target)

    resp = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": slug, "old_name": "artistA", "new_name": "escape_link"},
    )
    assert resp.status_code == 400
    assert not dangling_target.exists()
    assert (captions / "artistA" / "captions.csv").exists()


def test_rename_batch_rejects_invalid_project(sync_client):
    _guarded_project(sync_client)

    resp = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": "../..", "old_name": "artistA", "new_name": "renamed"},
    )
    assert resp.status_code == 400


def test_rename_batch_still_renames_plain_names(sync_client):
    slug, captions, protected = _guarded_project(sync_client)
    _batch(captions, "artistA")

    resp = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": slug, "old_name": "artistA", "new_name": "artist.b"},
    )
    assert resp.status_code == 200
    assert resp.json()["new_name"] == "artist.b"
    assert not (captions / "artistA").exists()
    assert (captions / "artist.b" / "captions.csv").exists()
    assert protected.read_text(encoding="utf-8") == SENTINEL_TEXT


# ── GET /api/captions/export/{username} ───────────────────────────────────


@pytest.mark.parametrize("username", ["%2E%2E", ".%2E", "%2Ehidden", "%2E%2E%2E"])
def test_export_rejects_unsafe_username(sync_client, username):
    slug, captions, protected = _guarded_project(sync_client)
    _batch(captions, "artistA")

    resp = sync_client.get(f"/api/captions/export/{username}", params={"project": slug})
    assert resp.status_code == 400
    assert SENTINEL_TEXT not in resp.text
    assert protected.read_text(encoding="utf-8") == SENTINEL_TEXT


def test_export_rejects_invalid_project(sync_client):
    _guarded_project(sync_client)

    resp = sync_client.get(
        "/api/captions/export/artistA", params={"project": "../.."}
    )
    assert resp.status_code == 400


def test_export_refuses_symlinked_batch_dir(sync_client, tmp_path):
    slug, captions, protected = _guarded_project(sync_client)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "captions.csv").write_text("video_id,caption\n1,leaked\n", encoding="utf-8")
    _symlink_or_skip(captions / "linked", outside)

    resp = sync_client.get("/api/captions/export/linked", params={"project": slug})
    assert resp.status_code == 400
    assert "leaked" not in resp.text


def test_export_refuses_symlinked_csv(sync_client):
    slug, captions, protected = _guarded_project(sync_client)
    _batch(captions, "artistB")
    (captions / "artistB" / "captions.csv").unlink()
    _symlink_or_skip(captions / "artistB" / "captions.csv", protected)

    resp = sync_client.get("/api/captions/export/artistB", params={"project": slug})
    assert resp.status_code == 404
    assert SENTINEL_TEXT not in resp.text


def test_export_still_serves_a_plain_batch(sync_client):
    slug, captions, protected = _guarded_project(sync_client)
    _batch(captions, "artistA", "video_id,caption\n1,my caption\n")

    resp = sync_client.get("/api/captions/export/artistA", params={"project": slug})
    assert resp.status_code == 200
    assert "my caption" in resp.text


# ── WebSocket scrape pipeline (_run_pipeline) ─────────────────────────────


def _drive_pipeline(monkeypatch, profile_url: str, project: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []

    async def fake_broadcast(job_id, event, data):
        events.append((event, data))

    monkeypatch.setattr(captions_router, "_broadcast", fake_broadcast)
    asyncio.run(
        captions_router._run_pipeline("job-guard-0", profile_url, 20, "latest", project)
    )
    return events


@pytest.mark.parametrize(
    "profile_url", ["@..", "@.", "@..hidden", "https://www.tiktok.com/@..", "@a..b"]
)
def test_pipeline_rejects_traversal_username(monkeypatch, sync_client, profile_url):
    assert sync_client.post("/api/projects", json={"name": "Pipe Guard"}).status_code == 201
    captions = get_project_caption_dir("pipe-guard")
    project_root = captions.parent

    events = _drive_pipeline(monkeypatch, profile_url, "pipe-guard")

    errors = [data for event, data in events if event == "error"]
    assert errors and errors[0]["error"] == "Invalid profile URL"
    assert [data for event, data in events if event == "urls_collected"] == []
    written = sorted(p.name for p in project_root.rglob("*")) if project_root.exists() else []
    assert "frames" not in written
    assert "captions.csv" not in written


def test_pipeline_rejects_invalid_project(monkeypatch, sync_client):
    assert sync_client.post("/api/projects", json={"name": "Pipe Guard Two"}).status_code == 201
    captions = get_project_caption_dir("pipe-guard-two")
    volume_root = captions.parent.parent

    events = _drive_pipeline(monkeypatch, "@creator", "../..")

    errors = [data for event, data in events if event == "error"]
    assert errors and errors[0]["error"] == "Invalid project"
    assert [data for event, data in events if event == "urls_collected"] == []
    assert not (volume_root / "creator").exists()
    assert not (volume_root / "frames").exists()


def test_pipeline_still_accepts_a_plain_username(monkeypatch, sync_client):
    assert sync_client.post("/api/projects", json={"name": "Pipe Guard Three"}).status_code == 201

    async def list_videos(url, n, sort):
        return []

    import scraper.frame_extractor as fe

    monkeypatch.setattr(fe, "list_profile_videos", list_videos)
    events = _drive_pipeline(monkeypatch, "@creator.one", "pipe-guard-three")

    complete = [data for event, data in events if event == "all_complete"]
    assert complete and complete[0]["username"] == "creator.one"
