"""A stuck disk under one project must not stop the Lab from starting.

12-03: the drive behind one bind-mounted project returned EINTR on every
directory listing, startup's project scan raised, and the Lab restart-looped
for 90 minutes. The scan now skips that project and keeps the rest.

The patch targets the pathlib entry points project_manager itself uses
(``Path.iterdir`` for the projects root and ``Path.rglob`` for per-project
counting), not ``os.scandir``: pathlib and glob capture ``os.scandir`` at
import time on CPython 3.11 through 3.15 (``Path._scandir``, then
``glob._StringGlobber.scandir``), so an os-level patch never reaches the
listing of the stuck project and the test silently passes it through.
"""

import errno
import os
from pathlib import Path

import project_manager
from project_manager import create_project, ensure_default_project, list_projects

_REAL_ITERDIR = Path.iterdir
_REAL_RGLOB = Path.rglob


def _stick(monkeypatch, stuck_root: Path) -> list[str]:
    """Make every directory listing at or under stuck_root fail like the 12-03 drive.

    Returns the targets the guard refused, so a test can assert the patch
    actually reached the code path instead of passing vacuously.
    """

    refused: list[str] = []

    def listing(real):
        def guarded(path, *args, **kwargs):
            target = Path(os.fsdecode(path)) if not isinstance(path, int) else None
            if target is not None and (target == stuck_root or stuck_root in target.parents):
                refused.append(str(target))
                raise InterruptedError(errno.EINTR, "Interrupted system call", str(target))
            return real(path, *args, **kwargs)
        return guarded

    monkeypatch.setattr(Path, "iterdir", listing(_REAL_ITERDIR))
    monkeypatch.setattr(Path, "rglob", listing(_REAL_RGLOB))
    return refused


def test_unreadable_project_is_skipped_and_the_rest_are_listed(monkeypatch):
    create_project("good-one")
    stuck = create_project("stuck-one")
    refused = _stick(monkeypatch, stuck)

    names = [p["name"] for p in list_projects()]

    assert names == ["good-one"]
    # The guard must have been hit at least once for the stuck project,
    # otherwise the skip path was never exercised (the PR #780 follow-up).
    assert any("stuck-one" in target for target in refused)


def test_startup_survives_when_every_project_is_unreadable(monkeypatch):
    quick = create_project("quick-test")
    _stick(monkeypatch, quick)

    assert ensure_default_project() == project_manager.PROJECTS_DIR / "quick-test"


def test_startup_survives_an_unreadable_projects_root(monkeypatch):
    _stick(monkeypatch, project_manager.PROJECTS_DIR)

    assert list_projects() == []
