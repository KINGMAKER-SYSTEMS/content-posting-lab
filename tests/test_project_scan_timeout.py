"""A project folder that stops answering must not hold up the Lab.

12-03: the drive behind three bind-mounted projects stalled on directory
reads. Startup walked every project folder with no time limit, so the Lab
never came up and no page got renders. Now a folder that has not answered
within SCAN_TIMEOUT_S is skipped and logged, the other projects still list,
startup finishes, and /api/health says ``storage: slow`` without touching
the drive.
"""

import os
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import project_manager
from project_manager import create_project, list_projects, storage_state

STALL_S = 10


@pytest.fixture
def stall(monkeypatch):
    """Make every directory read at or under one folder hang like the 12-03 drive."""
    release = threading.Event()
    stalled_reads = []

    def hold(stuck_root: Path):
        def guard(real):
            def listing(path=".", *args, **kwargs):
                target = Path(os.fsdecode(path)) if not isinstance(path, int) else None
                if target is not None and (target == stuck_root or stuck_root in target.parents):
                    stalled_reads.append(target)
                    release.wait(STALL_S)
                return real(path, *args, **kwargs)
            return listing

        monkeypatch.setattr(os, "scandir", guard(os.scandir))
        monkeypatch.setattr(os, "listdir", guard(os.listdir))

    hold.stalled_reads = stalled_reads
    yield hold
    release.set()
    deadline = time.monotonic() + 5
    while storage_state() != "ok" and time.monotonic() < deadline:
        time.sleep(0.01)


def test_stalled_project_is_skipped_and_the_rest_still_list(monkeypatch, stall, caplog):
    monkeypatch.setattr(project_manager, "SCAN_TIMEOUT_S", 0.3)
    create_project("good-one")
    stall(create_project("stuck-one"))

    started = time.monotonic()
    names = [p["name"] for p in list_projects()]
    elapsed = time.monotonic() - started

    assert names == ["good-one"]
    assert elapsed < 2
    assert storage_state() == "slow"
    assert "stuck-one did not answer" in caplog.text


def test_a_stuck_folder_holds_one_read_however_often_projects_are_listed(monkeypatch, stall):
    monkeypatch.setattr(project_manager, "SCAN_TIMEOUT_S", 0.2)
    create_project("good-one")
    stall(create_project("stuck-one"))

    for _ in range(3):
        assert [p["name"] for p in list_projects()] == ["good-one"]

    assert len(stall.stalled_reads) == 1


def test_next_listing_uses_a_late_result_before_reading_again(monkeypatch):
    monkeypatch.setattr(project_manager, "SCAN_TIMEOUT_S", 0.1)
    project = create_project("slow-one")
    release_first = threading.Event()
    release_following = threading.Event()
    scan = project_manager._scan_project
    reads = []

    def scan_with_delay(path):
        if path == project:
            reads.append(path)
            release = release_first if len(reads) == 1 else release_following
            release.wait(STALL_S)
        return scan(path)

    monkeypatch.setattr(project_manager, "_scan_project", scan_with_delay)
    try:
        assert list_projects() == []
        assert storage_state() == "slow"
        release_first.set()

        deadline = time.monotonic() + 2
        while storage_state() == "slow" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert storage_state() == "ok"
        assert [entry["name"] for entry in list_projects()] == ["slow-one"]
        assert reads == [project]
        release_following.set()
        assert [entry["name"] for entry in list_projects()] == ["slow-one"]
        assert reads == [project, project]
    finally:
        release_first.set()
        release_following.set()


def test_startup_and_health_answer_while_a_project_folder_is_stalled(monkeypatch, stall):
    import app as app_module

    monkeypatch.setattr(project_manager, "SCAN_TIMEOUT_S", 0.5)
    create_project("good-one")
    stall(create_project("duck-therapy"))

    started = time.monotonic()
    with TestClient(app_module.app) as client:
        startup_s = time.monotonic() - started
        health = client.get("/api/health")
        listed = client.get("/api/projects/")

    assert startup_s < 3
    assert health.status_code == 200
    assert health.json()["storage"] == "slow"
    assert [p["name"] for p in listed.json()["projects"]] == ["good-one"]


def test_health_reports_storage_ok_when_folders_answer(sync_client):
    # Startup already made the default quick-test project.
    create_project("good-one")
    assert {p["name"] for p in list_projects()} == {"good-one", "quick-test"}

    assert sync_client.get("/api/health").json()["storage"] == "ok"
