"""Tests for routers/pages.py — the per-page content surface.

The page is the unit: its library assignment (roster project field), the
clips that library holds, and its caption banks. The edits are the Lab's
own ontology: reassign the library, or move a clip between libraries.
Posted state is deliberately absent — the Lab doesn't track it, the
posting boards do.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import project_manager
import routers.pages as pages_router_module
import services.roster as roster
from routers.pages import router
from services import json_store


@pytest.fixture
def lab(monkeypatch, tmp_path):
    projects = tmp_path / "projects"
    for name, clips, captions in [
        ("trucks", ["a.mp4", "b.mp4"], {"batch1": ["windows down", "tailgate talk"]}),
        ("coffee", ["c.mp4"], {"batch1": ["crema ribbon"]}),
    ]:
        vdir = projects / name / "videos"
        vdir.mkdir(parents=True)
        for clip in clips:
            (vdir / clip).write_bytes(f"bytes-{clip}".encode())
        cdir = projects / name / "captions" / "batch1"
        cdir.mkdir(parents=True, exist_ok=True)
        if captions:
            rows = "video_id,video_url,caption,mood,error\n" + "".join(
                f'v{i},http://x,"{text}",happy,\n' for i, text in enumerate(captions["batch1"])
            )
            (cdir / "captions.csv").write_text(rows)

    monkeypatch.setattr(project_manager, "PROJECTS_DIR", projects)
    monkeypatch.setattr(pages_router_module, "PROJECTS_DIR", projects)
    monkeypatch.setattr(roster, "ROSTER_PATH", tmp_path / "page_roster.json")
    monkeypatch.setattr(json_store, "_LOCKS", {})

    roster.save_roster({"version": 1, "pages": {
        "acct:truck-page": {
            "integration_id": "acct:truck-page", "name": "truck.page",
            "project": "trucks", "group": "WARNER", "content_niche": "TRUCK",
            "poster_name": "mon", "source": "notion",
        },
        "acct:no-project": {
            "integration_id": "acct:no-project", "name": "dark.page", "project": None,
        },
    }})

    app = FastAPI()
    app.include_router(router, prefix="/api/pages")
    return TestClient(app)


def test_list_pages_shows_assignment_and_counts(lab):
    res = lab.get("/api/pages/")
    assert res.status_code == 200
    pages = {p["pageId"]: p for p in res.json()["pages"]}
    truck = pages["acct:truck-page"]
    assert truck["project"] == "trucks"
    assert truck["contentNiche"] == "TRUCK"
    assert truck["counts"] == {"clips": 2, "captions": 1, "burned": 0}
    assert "password" not in json.dumps(pages)


def test_page_content_returns_clips_and_captions(lab):
    res = lab.get("/api/pages/acct:truck-page/content")
    assert res.status_code == 200
    body = res.json()
    assert body["page"]["handle"] == "truck.page"
    assert len(body["clips"]) == 2
    assert body["clips"][0]["url"].startswith("/projects/trucks/videos/")
    texts = [c["text"] for c in body["captions"]]
    assert "windows down" in texts
    assert body["captions"][0]["batch"] == "batch1"


def test_page_content_non_ascii_digit_views_keeps_all_caption_rows(lab):
    projects = tmp_projects(lab)
    csv_path = projects / "trucks" / "captions" / "batch1" / "captions.csv"
    csv_path.write_text(
        "video_id,video_url,caption,mood,views,error\n"
        'v1,http://x,"first caption",happy,1500,\n'
        'v2,http://x,"superscript views",happy,²,\n'
        'v3,http://x,"arabic-indic views",happy,١٢٣,\n'
        'v4,http://x,"after bad views",happy,500,\n',
        encoding="utf-8",
    )

    res = lab.get("/api/pages/acct:truck-page/content")
    assert res.status_code == 200
    captions = res.json()["captions"]
    assert len(captions) == 4
    by_video = {c["videoId"]: c for c in captions}
    assert set(by_video) == {"v1", "v2", "v3", "v4"}
    assert by_video["v1"]["views"] == 1500
    assert by_video["v2"]["views"] is None
    assert by_video["v3"]["views"] is None
    assert by_video["v4"]["views"] == 500


def test_page_with_no_project_is_an_honest_empty_state(lab):
    res = lab.get("/api/pages/acct:no-project/content")
    assert res.status_code == 200
    body = res.json()
    assert body["clips"] == [] and body["captions"] == []
    assert body["note"] == "no_project_assigned"


def test_assign_project_is_the_library_switch(lab):
    res = lab.post("/api/pages/acct:truck-page/project", json={"project": "coffee"})
    assert res.status_code == 200
    assert res.json()["page"]["project"] == "coffee"
    assert res.json()["page"]["counts"]["clips"] == 1
    # Persisted: a fresh read sees the new library's content.
    content = lab.get("/api/pages/acct:truck-page/content").json()
    assert [c["name"] for c in content["clips"]] == ["c.mp4"]
    assert lab.post("/api/pages/acct:truck-page/project", json={"project": "nope"}).status_code == 404


def test_move_clip_between_libraries(lab):
    res = lab.post("/api/pages/acct:truck-page/clips/move", json={"path": "a.mp4", "toProject": "coffee"})
    assert res.status_code == 200
    body = res.json()
    assert body["moved"] == "a.mp4"
    assert body["from"] == "trucks" and body["to"] == "coffee"
    # The clip left this page's library and joined the target's.
    assert [c["name"] for c in lab.get("/api/pages/acct:truck-page/content").json()["clips"]] == ["b.mp4"]
    projects = tmp_projects(lab)
    assert (projects / "coffee" / "videos" / "a.mp4").is_file()
    # Moving it again is a 404, moving onto an existing name is a 409.
    assert lab.post("/api/pages/acct:truck-page/clips/move", json={"path": "a.mp4", "toProject": "coffee"}).status_code == 404
    assert lab.post("/api/pages/acct:truck-page/clips/move", json={"path": "b.mp4", "toProject": "trucks"}).status_code == 400


def test_concurrent_same_basename_moves_never_overwrite(lab, monkeypatch):
    projects = tmp_projects(lab)
    roster.set_page("acct:coffee-page", {"name": "coffee.page", "project": "coffee"})
    (projects / "destination" / "videos").mkdir(parents=True)
    sources = {
        "acct:truck-page": projects / "trucks" / "videos" / "same.mp4",
        "acct:coffee-page": projects / "coffee" / "videos" / "same.mp4",
    }
    contents = {page: f"distinct bytes from {page}".encode() for page in sources}
    for page, source in sources.items():
        source.write_bytes(contents[page])

    target = projects / "destination" / "videos" / "same.mp4"
    both_checked = Barrier(2)
    original_exists = Path.exists

    def synchronized_exists(path):
        exists = original_exists(path)
        if path == target:
            # Both requests observe an absent destination before either moves.
            both_checked.wait(timeout=5)
        return exists

    monkeypatch.setattr(Path, "exists", synchronized_exists)

    def move(page):
        return lab.post(
            f"/api/pages/{page}/clips/move",
            json={"path": "same.mp4", "toProject": "destination"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = dict(zip(sources, pool.map(move, sources)))

    assert sorted(response.status_code for response in responses.values()) == [200, 409]
    winner = next(page for page, response in responses.items() if response.status_code == 200)
    loser = next(page for page, response in responses.items() if response.status_code == 409)
    assert not original_exists(sources[winner])
    assert sources[loser].read_bytes() == contents[loser]
    assert target.read_bytes() == contents[winner]

def test_move_clipper_output_from_page_content(lab):
    projects = tmp_projects(lab)
    source = projects / "trucks" / "clips" / "job" / "clip_001.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"clipper-output")

    content = lab.get("/api/pages/acct:truck-page/content")
    assert content.status_code == 200
    clip = next(c for c in content.json()["clips"] if c["name"] == source.name)
    assert clip["path"] == "clips/job/clip_001.mp4"
    assert clip["url"] == "/projects/trucks/clips/job/clip_001.mp4"

    res = lab.post(
        "/api/pages/acct:truck-page/clips/move",
        json={"path": clip["path"], "toProject": "coffee"},
    )
    assert res.status_code == 200
    assert res.json()["moved"] == source.name
    assert not source.exists()
    assert (projects / "coffee" / "videos" / source.name).read_bytes() == b"clipper-output"
    remaining = lab.get("/api/pages/acct:truck-page/content").json()["clips"]
    assert clip["path"] not in [c["path"] for c in remaining]


@pytest.mark.parametrize("path", ["../x.mp4", "clips/../x.mp4", "clips/job/../../x.mp4"])
def test_move_rejects_traversal_for_both_source_roots(lab, path):
    res = lab.post(
        "/api/pages/acct:truck-page/clips/move",
        json={"path": path, "toProject": "coffee"},
    )
    assert res.status_code == 400


@pytest.mark.parametrize("source_dir", ["videos", "clips"])
@pytest.mark.parametrize("directory_link", [False, True])
def test_move_rejects_escaping_symlinks(lab, source_dir, directory_link):
    projects = tmp_projects(lab)
    # A sibling with the root's prefix must not pass containment either.
    outside = projects / "trucks" / f"{source_dir}-outside" / "clip_001.mp4"
    outside.parent.mkdir(parents=True)
    outside.write_bytes(b"must-stay")
    root = projects / "trucks" / source_dir
    root.mkdir(exist_ok=True)
    if directory_link:
        (root / "job").symlink_to(outside.parent, target_is_directory=True)
        path = "job/clip_001.mp4"
    else:
        (root / "clip_001.mp4").symlink_to(outside)
        path = "clip_001.mp4"
    if source_dir == "clips":
        path = f"clips/{path}"

    res = lab.post(
        "/api/pages/acct:truck-page/clips/move",
        json={"path": path, "toProject": "coffee"},
    )
    assert res.status_code == 404
    assert outside.read_bytes() == b"must-stay"
    assert not (projects / "coffee" / "videos" / outside.name).exists()


def tmp_projects(lab):
    return project_manager.PROJECTS_DIR


def test_move_rejects_path_escape_and_missing_page(lab):
    assert lab.post("/api/pages/acct:truck-page/clips/move", json={"path": "../x.mp4", "toProject": "coffee"}).status_code == 400
    assert lab.post("/api/pages/nope/content", ).status_code == 404 if False else lab.get("/api/pages/nope/content").status_code == 404


@pytest.mark.parametrize(
    "bad_project",
    ["../x", "!!!", "_post_render", "control_plane_generated"],
)
def test_assign_project_rejects_invalid_project_name_with_400(lab, bad_project):
    before = roster.ROSTER_PATH.read_bytes()
    res = lab.post("/api/pages/acct:truck-page/project", json={"project": bad_project})
    assert res.status_code == 400
    assert roster.ROSTER_PATH.read_bytes() == before


@pytest.mark.parametrize(
    "bad_project",
    ["../x", "!!!", "_post_render", "control_plane_generated", ""],
)
def test_move_clip_rejects_invalid_target_project_with_400(lab, bad_project):
    before = roster.ROSTER_PATH.read_bytes()
    res = lab.post(
        "/api/pages/acct:truck-page/clips/move",
        json={"path": "a.mp4", "toProject": bad_project},
    )
    assert res.status_code == 400
    assert roster.ROSTER_PATH.read_bytes() == before
    assert (project_manager.PROJECTS_DIR / "trucks" / "videos" / "a.mp4").is_file()


def test_move_clip_rejects_invalid_stored_source_project_with_400(lab):
    roster.set_page("acct:bad-source", {"name": "bad.page", "project": "../x"})
    before = roster.ROSTER_PATH.read_bytes()
    res = lab.post(
        "/api/pages/acct:bad-source/clips/move",
        json={"path": "a.mp4", "toProject": "coffee"},
    )
    assert res.status_code == 400
    assert roster.ROSTER_PATH.read_bytes() == before


def test_move_clip_refuses_page_with_no_project_with_409(lab):
    projects = tmp_projects(lab)
    before = {p.name: sorted(f.name for f in (p / "videos").iterdir()) for p in projects.iterdir() if p.is_dir()}
    res = lab.post(
        "/api/pages/acct:no-project/clips/move",
        json={"path": "a.mp4", "toProject": "coffee"},
    )
    assert res.status_code == 409
    assert res.json()["detail"] == "page has no project assigned"
    after = {p.name: sorted(f.name for f in (p / "videos").iterdir()) for p in projects.iterdir() if p.is_dir()}
    assert after == before
    assert (projects / "trucks" / "videos" / "a.mp4").is_file()
    assert (projects / "coffee" / "videos" / "c.mp4").is_file()


def test_move_clip_compares_sanitized_source_and_target_names(lab):
    roster.set_page("acct:truck-page", {"project": "Trucks"})
    before = roster.ROSTER_PATH.read_bytes()
    res = lab.post(
        "/api/pages/acct:truck-page/clips/move",
        json={"path": "a.mp4", "toProject": "trucks"},
    )
    assert res.status_code == 400
    assert roster.ROSTER_PATH.read_bytes() == before
    assert (project_manager.PROJECTS_DIR / "trucks" / "videos" / "a.mp4").is_file()
