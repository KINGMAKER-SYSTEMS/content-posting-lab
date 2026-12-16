"""A file that vanishes mid-scan must not drop its project from the listing.

Issue #774: a render creates and deletes files under videos/. One file removed
between is_file() and stat() used to raise FileNotFoundError out of
_latest_mtime, so list_projects skipped the whole project and the UI switched
the operator to another one.
"""

import errno
from pathlib import Path

import project_manager
from project_manager import create_project, get_project, list_projects


def _vanish_before_stat(monkeypatch, target: Path) -> None:
    """target still passes is_file() (os.path.isfile) but every Path.stat on it raises.

    That is the race in the issue: the file is removed between the is_file()
    check and the stat() call, which the old code let escape.
    """
    real_stat = Path.stat

    def stat(self, *args, **kwargs):
        if self == target:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", str(target))
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)


def test_file_removed_mid_scan_keeps_project_listed(monkeypatch):
    create_project("mid-scan")
    clip = project_manager.PROJECTS_DIR / "mid-scan" / "videos" / "clip.mp4"
    clip.write_bytes(b"not really a video")
    _vanish_before_stat(monkeypatch, clip)

    names = [p["name"] for p in list_projects()]

    assert "mid-scan" in names


def test_get_project_survives_file_removed_mid_scan(monkeypatch):
    create_project("mid-scan-get")
    clip = project_manager.PROJECTS_DIR / "mid-scan-get" / "videos" / "clip.mp4"
    clip.write_bytes(b"not really a video")
    _vanish_before_stat(monkeypatch, clip)

    info = get_project("mid-scan-get")

    assert info is not None
    assert info["name"] == "mid-scan-get"
