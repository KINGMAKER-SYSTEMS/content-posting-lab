"""Tests for ``POST /api/projects/import-legacy`` and ``_symlink_files``.

The endpoint builds a ``legacy-imports`` project whose videos/captions/burned
directories hold absolute symlinks to the old ``output/``, ``caption_output/``
and ``burn_output/`` trees. Everything is confined to the test workspace by the
``isolated_projects_root`` fixture, which patches ``routers.projects`` and
``project_manager`` to a temporary workspace; the legacy source directories are
created under that same workspace's parent.
"""

import errno
import os
from pathlib import Path

from routers import projects as projects_router

LEGACY_PROJECT_NAME = "legacy-imports"


def _base_dir(projects_dir: Path) -> Path:
    return projects_dir.parent


def _make_sources(projects_dir: Path) -> dict[str, Path]:
    base = _base_dir(projects_dir)
    sources = {
        "output": base / "output",
        "caption_output": base / "caption_output",
        "burn_output": base / "burn_output",
    }
    for path in sources.values():
        path.mkdir(parents=True, exist_ok=True)
    return sources


def _write(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_import_legacy_conflicts_when_project_exists(sync_client, isolated_projects_root):
    (isolated_projects_root / LEGACY_PROJECT_NAME).mkdir(parents=True)

    resp = sync_client.post("/api/projects/import-legacy")

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert LEGACY_PROJECT_NAME in detail
    assert "Delete it first" in detail


def test_import_legacy_links_only_listed_extensions_case_insensitively(
    sync_client, isolated_projects_root
):
    sources = _make_sources(isolated_projects_root)
    keep = [
        _write(sources["output"] / "clip.MP4"),
        _write(sources["output"] / "clip.mov"),
        _write(sources["output"] / "clip.WebM"),
    ]
    ignored = [
        _write(sources["output"] / "notes.txt"),
        _write(sources["output"] / "clip.aiff"),
    ]

    resp = sync_client.post("/api/projects/import-legacy")

    assert resp.status_code == 200
    body = resp.json()
    assert body["project"] == LEGACY_PROJECT_NAME
    assert body["imported"] == {"videos": 3, "captions": 0, "burned": 0}

    videos_dir = isolated_projects_root / LEGACY_PROJECT_NAME / "videos"
    assert sorted(p.name for p in videos_dir.iterdir()) == sorted(f.name for f in keep)
    for f in keep:
        link = videos_dir / f.name
        assert link.is_symlink()
        # Absolute link that resolves to the untouched source file.
        assert os.path.isabs(os.readlink(link))
        assert link.resolve() == f.resolve()
        assert link.read_bytes() == f.read_bytes()
    for f in ignored:
        assert not (videos_dir / f.name).exists()


def test_import_legacy_flattens_nested_paths_and_skips_collisions(
    sync_client, isolated_projects_root
):
    sources = _make_sources(isolated_projects_root)
    nested = _write(sources["output"] / "a" / "b.mp4", b"nested")
    flat = _write(sources["output"] / "a_b.mp4", b"flat")

    resp = sync_client.post("/api/projects/import-legacy")

    assert resp.status_code == 200
    # Both flatten to ``a_b.mp4``; the second one to be seen is skipped.
    assert resp.json()["imported"]["videos"] == 1

    videos_dir = isolated_projects_root / LEGACY_PROJECT_NAME / "videos"
    entries = list(videos_dir.iterdir())
    assert [p.name for p in entries] == ["a_b.mp4"]
    resolved = entries[0].resolve()
    assert resolved in {nested.resolve(), flat.resolve()}


def test_symlink_files_skips_a_target_that_already_exists(
    sync_client, isolated_projects_root
):
    """The endpoint always builds a fresh project, so the "already exists" skip
    rule is exercised through ``_symlink_files`` itself."""
    sources = _make_sources(isolated_projects_root)
    _write(sources["output"] / "clip.mp4", b"source")

    target_dir = isolated_projects_root / "skip-target"
    target_dir.mkdir()
    (target_dir / "clip.mp4").write_bytes(b"already here")

    created = projects_router._symlink_files(sources["output"], target_dir, {".mp4"})

    assert created == []
    assert not (target_dir / "clip.mp4").is_symlink()
    assert (target_dir / "clip.mp4").read_bytes() == b"already here"


def test_import_legacy_missing_source_dirs_report_zero_counts(
    sync_client, isolated_projects_root
):
    # No output/, caption_output/ or burn_output/ at all.
    resp = sync_client.post("/api/projects/import-legacy")

    assert resp.status_code == 200
    body = resp.json()
    assert body["imported"] == {"videos": 0, "captions": 0, "burned": 0}
    assert body["details"] == {
        "video_files": [],
        "caption_files": [],
        "burned_files": [],
    }
    project_path = isolated_projects_root / LEGACY_PROJECT_NAME
    for sub in ("videos", "captions", "burned"):
        assert (project_path / sub).is_dir()
        assert list((project_path / sub).iterdir()) == []


def test_import_legacy_counts_every_category_but_lists_at_most_twenty(
    sync_client, isolated_projects_root
):
    sources = _make_sources(isolated_projects_root)
    for i in range(25):
        _write(sources["output"] / f"clip-{i:02d}.mp4")
        _write(sources["caption_output"] / f"caps-{i:02d}.csv")
        _write(sources["burn_output"] / f"burn-{i:02d}.mov")

    resp = sync_client.post("/api/projects/import-legacy")

    assert resp.status_code == 200
    body = resp.json()
    assert body["imported"] == {"videos": 25, "captions": 25, "burned": 25}
    assert len(body["details"]["video_files"]) == 20
    assert len(body["details"]["caption_files"]) == 20
    assert len(body["details"]["burned_files"]) == 20
    # The listed names are real links in the project.
    project_path = isolated_projects_root / LEGACY_PROJECT_NAME
    for category, sub in (
        ("video_files", "videos"),
        ("caption_files", "captions"),
        ("burned_files", "burned"),
    ):
        for name in body["details"][category]:
            assert (project_path / sub / name).is_symlink()


def test_import_legacy_oserror_while_linking_is_logged_and_skipped(
    sync_client, isolated_projects_root, monkeypatch, caplog
):
    sources = _make_sources(isolated_projects_root)
    good = _write(sources["output"] / "good.mp4")
    _write(sources["output"] / "bad.mp4")
    _write(sources["caption_output"] / "caps.csv")

    original_symlink_to = Path.symlink_to

    def flaky_symlink_to(self, target, *args, **kwargs):
        if self.name == "bad.mp4":
            raise OSError(errno.EXDEV, "cannot link across devices")
        return original_symlink_to(self, target, *args, **kwargs)

    monkeypatch.setattr(Path, "symlink_to", flaky_symlink_to)

    with caplog.at_level("WARNING"):
        resp = sync_client.post("/api/projects/import-legacy")

    assert resp.status_code == 200
    body = resp.json()
    # The failing file is skipped, the rest still import.
    assert body["imported"] == {"videos": 1, "captions": 1, "burned": 0}
    assert body["details"]["video_files"] == ["good.mp4"]

    videos_dir = isolated_projects_root / LEGACY_PROJECT_NAME / "videos"
    assert not (videos_dir / "bad.mp4").exists()
    assert (videos_dir / "good.mp4").resolve() == good.resolve()
    assert any(
        "Failed to symlink" in record.getMessage() for record in caplog.records
    )
