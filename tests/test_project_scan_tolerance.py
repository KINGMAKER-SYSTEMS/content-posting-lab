"""A stuck disk under one project must not stop the Lab from starting.

12-03: the drive behind one bind-mounted project returned EINTR on every
directory listing, startup's project scan raised, and the Lab restart-looped
for 90 minutes. The scan now skips that project and keeps the rest.
"""

import errno
import os
from pathlib import Path

import project_manager
from project_manager import create_project, ensure_default_project, list_projects


def _stick(monkeypatch, stuck_root: Path) -> None:
    """Make every directory listing at or under stuck_root fail like the 12-03 drive."""

    def guard(real):
        def listing(path=".", *args, **kwargs):
            target = Path(os.fsdecode(path)) if not isinstance(path, int) else None
            if target is not None and (target == stuck_root or stuck_root in target.parents):
                raise InterruptedError(errno.EINTR, "Interrupted system call", str(target))
            return real(path, *args, **kwargs)
        return listing

    monkeypatch.setattr(os, "scandir", guard(os.scandir))
    monkeypatch.setattr(os, "listdir", guard(os.listdir))


def test_unreadable_project_is_skipped_and_the_rest_are_listed(monkeypatch):
    create_project("good-one")
    stuck = create_project("stuck-one")
    _stick(monkeypatch, stuck)

    names = [p["name"] for p in list_projects()]

    assert names == ["good-one"]


def test_startup_survives_when_every_project_is_unreadable(monkeypatch):
    quick = create_project("quick-test")
    _stick(monkeypatch, quick)

    assert ensure_default_project() == project_manager.PROJECTS_DIR / "quick-test"


def test_startup_survives_an_unreadable_projects_root(monkeypatch):
    _stick(monkeypatch, project_manager.PROJECTS_DIR)

    assert list_projects() == []
