"""Files removed mid-scan must be skipped, not fail the project video listings.

Issue #935: retention, clip deletion and renders that clean partial output
remove generated media while ``_iter_project_video_items``, ``_get_dir_stats``
and ``_get_last_activity`` walk the project trees. A file that passes
``is_file()`` and then vanishes before ``stat()`` raised FileNotFoundError out
of ``/api/projects/videos/recent`` and ``/api/projects/{name}/stats``, turning
the whole listing into a 500.
"""

import errno
from pathlib import Path

import routers.projects as projects_router


def _vanish_before_stat(monkeypatch, target: Path) -> None:
    """target still passes is_file(), but every Path.stat on it raises ENOENT."""
    real_stat = Path.stat

    def stat(self, *args, **kwargs):
        if self == target:
            raise FileNotFoundError(
                errno.ENOENT, "No such file or directory", str(target)
            )
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)


def _make_project(root: Path, name: str) -> Path:
    project = root / name
    for kind in ("videos", "clips", "burned", "captions"):
        (project / kind).mkdir(parents=True, exist_ok=True)
    return project


def test_recent_videos_skips_files_deleted_mid_scan(
    sync_client, isolated_projects_root, monkeypatch
):
    project = _make_project(isolated_projects_root, "vanishing")
    keepsake = project / "videos" / "keepsake.mp4"
    vanishing = project / "videos" / "vanishing.mp4"
    keepsake.write_bytes(b"kept")
    vanishing.write_bytes(b"gone")
    _vanish_before_stat(monkeypatch, vanishing)

    response = sync_client.get("/api/projects/videos/recent")

    assert response.status_code == 200
    names = [v["name"] for v in response.json()["videos"]]
    assert names == ["keepsake.mp4"]


def test_project_videos_skips_files_deleted_mid_scan(
    sync_client, isolated_projects_root, monkeypatch
):
    project = _make_project(isolated_projects_root, "vanishing-list")
    keepsake = project / "videos" / "keepsake.mp4"
    vanishing = project / "burned" / "vanishing.mp4"
    keepsake.write_bytes(b"kept")
    vanishing.write_bytes(b"gone")
    _vanish_before_stat(monkeypatch, vanishing)

    response = sync_client.get("/api/projects/vanishing-list/videos")

    assert response.status_code == 200
    names = [v["name"] for v in response.json()["videos"]]
    assert names == ["keepsake.mp4"]


def test_project_stats_skips_files_deleted_mid_scan(
    sync_client, isolated_projects_root, monkeypatch
):
    project = _make_project(isolated_projects_root, "vanishing-stats")
    keepsake = project / "videos" / "keepsake.mp4"
    vanishing = project / "videos" / "vanishing.mp4"
    keepsake.write_bytes(b"kept")
    vanishing.write_bytes(b"gone")
    _vanish_before_stat(monkeypatch, vanishing)

    response = sync_client.get("/api/projects/vanishing-stats/stats")

    assert response.status_code == 200
    payload = response.json()
    assert [f["name"] for f in payload["videos"]["files"]] == ["keepsake.mp4"]
    assert payload["videos"]["count"] == 1
    assert payload["last_activity"] is not None


def test_get_dir_stats_and_last_activity_tolerate_missing_stat(
    isolated_projects_root, monkeypatch
):
    project = _make_project(isolated_projects_root, "vanishing-helpers")
    keepsake = project / "videos" / "keepsake.mp4"
    vanishing = project / "videos" / "vanishing.mp4"
    keepsake.write_bytes(b"kept")
    vanishing.write_bytes(b"gone")
    _vanish_before_stat(monkeypatch, vanishing)

    stats = projects_router._get_dir_stats(project / "videos")

    assert stats["count"] == 1
    assert stats["total_size_bytes"] == len(b"kept")
    assert projects_router._get_last_activity(project) is not None
