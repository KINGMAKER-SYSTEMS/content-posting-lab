"""HTTP coverage for project-scoped slideshow format presets."""

import json
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import project_manager
from routers import slideshow


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(project_manager, "PROJECTS_DIR", tmp_path / "projects")
    # Slideshow getters no longer create a missing project; these presets need real roots.
    project_manager.create_project("demo")
    project_manager.create_project("other")
    app = FastAPI()
    app.include_router(slideshow.router, prefix="/api/slideshow")
    with TestClient(app) as client:
        yield client


URL = "/api/slideshow/formats"


def preset(**changes):
    return {"project": "demo", "name": "My Format", "mode": "meme",
            "config": {"duration": 3, "shuffle": True}, **changes}


def test_save_list_get_delete_round_trip(client, tmp_path):
    assert client.get(URL, params={"project": "demo"}).json() == {"formats": []}
    response = client.post(URL, json=preset(name="  My Format  "))
    assert response.status_code == 200
    saved = response.json()
    assert saved["saved"] == "My_Format"
    data = saved["format"]
    assert data["name"] == "My Format"
    assert data["mode"] == "meme"
    assert data["config"] == preset()["config"]
    assert data["created_at"] == data["updated_at"]
    assert datetime.fromisoformat(data["created_at"]).utcoffset().total_seconds() == 0
    path = tmp_path / "projects" / "demo" / "slideshow-formats" / "My_Format.json"
    assert json.loads(path.read_text()) == data
    response = client.get(URL, params={"project": "demo"})
    assert response.status_code == 200
    assert response.json() == {"formats": [data]}
    response = client.get(f"{URL}/My_Format", params={"project": "demo"})
    assert response.status_code == 200
    assert response.json() == {"format": data}
    assert client.get(URL, params={"project": "other"}).json() == {"formats": []}
    response = client.delete(f"{URL}/My_Format", params={"project": "demo"})
    assert response.status_code == 200
    assert response.json() == {"deleted": "My_Format"}
    assert not path.exists()
    assert client.get(URL, params={"project": "demo"}).json() == {"formats": []}


def test_resave_preserves_creation_time_and_updates_content(client, monkeypatch):
    times = iter([datetime(2026, 1, 1, tzinfo=timezone.utc),
                  datetime(2026, 1, 2, tzinfo=timezone.utc)])

    class Clock:
        @staticmethod
        def now(tz):
            assert tz is timezone.utc
            return next(times)

    monkeypatch.setattr(slideshow, "datetime", Clock)
    first = client.post(URL, json=preset()).json()["format"]
    response = client.post(URL, json=preset(mode="fan-page", config={"slides": ["a"]}))
    assert response.status_code == 200
    second = response.json()["format"]
    assert second["created_at"] == first["created_at"]
    assert second["updated_at"] > first["updated_at"]
    assert second["mode"] == "fan-page"
    assert second["config"] == {"slides": ["a"]}
    assert client.get(URL, params={"project": "demo"}).json() == {"formats": [second]}


@pytest.mark.parametrize("name", ["", "   ", "\t\n"])
def test_blank_name_is_bad_request(client, tmp_path, name):
    response = client.post(URL, json=preset(name=name))
    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid format name"}
    assert not list(tmp_path.rglob("*.json"))


def test_traversal_name_is_saved_as_contained_slug(client, tmp_path):
    response = client.post(URL, json=preset(name="../x"))
    assert response.status_code == 200
    assert response.json()["saved"] == "___x"
    assert list(tmp_path.rglob("*.json")) == [
        tmp_path / "projects" / "demo" / "slideshow-formats" / "___x.json"
    ]
    assert client.get(f"{URL}/___x", params={"project": "demo"}).json() == {
        "format": response.json()["format"]
    }


def test_corrupt_preset_is_skipped_in_list_and_get_returns_clean_error(client, tmp_path):
    valid = client.post(URL, json=preset()).json()["format"]
    path = tmp_path / "projects" / "demo" / "slideshow-formats" / "broken.json"
    path.write_text('{"private": invalid JSON')
    (path.parent / "ignored.txt").write_text("not a preset")
    response = client.get(URL, params={"project": "demo"})
    assert response.status_code == 200
    assert response.json() == {"formats": [valid]}
    response = client.get(f"{URL}/broken", params={"project": "demo"})
    assert response.status_code == 500
    assert response.json() == {"detail": "Unable to read format preset"}
    assert path.read_text() == '{"private": invalid JSON'


@pytest.mark.parametrize("method,path", [("post", URL), ("get", URL),
                                         ("get", f"{URL}/preset"),
                                         ("delete", f"{URL}/preset")])
def test_invalid_project_is_bad_request(client, tmp_path, method, path):
    if method == "post":
        response = client.post(path, json=preset(project="../x"))
    else:
        response = getattr(client, method)(path, params={"project": "../x"})
    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid project name"}
    assert sorted(p.name for p in (tmp_path / "projects").iterdir()) == ["demo", "other"]


@pytest.mark.parametrize("method", ["get", "delete"])
def test_missing_preset_is_not_found(client, method):
    response = getattr(client, method)(f"{URL}/missing", params={"project": "demo"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Format not found"}


@pytest.mark.parametrize(
    ("first_name", "second_name", "expected_slug"),
    [
        ("Meme? v2", "Meme: v2", "Meme__v2"),
        ("a" * 64 + " first", "a" * 64 + " second", "a" * 64),
        ("Meme? v2", "Meme__v2", "Meme__v2"),
    ],
)
def test_colliding_slug_for_different_name_is_refused(
    client, tmp_path, first_name, second_name, expected_slug
):
    first_res = client.post(
        URL,
        json=preset(name=first_name, mode="meme", config={"duration": 4, "keep": True}),
    )
    assert first_res.status_code == 200
    assert first_res.json()["saved"] == expected_slug
    first_data = first_res.json()["format"]

    second_res = client.post(
        URL,
        json=preset(name=second_name, mode="fan-page", config={"duration": 9}),
    )
    assert second_res.status_code == 409
    assert first_name in second_res.json()["detail"]

    path = tmp_path / "projects" / "demo" / "slideshow-formats" / f"{expected_slug}.json"
    assert json.loads(path.read_text()) == first_data
    assert client.get(f"{URL}/{expected_slug}", params={"project": "demo"}).json() == {
        "format": first_data
    }
    assert client.get(URL, params={"project": "demo"}).json() == {
        "formats": [first_data]
    }


def test_resave_same_name_with_surrounding_whitespace_updates_in_place(client):
    first_res = client.post(URL, json=preset(name="Meme? v2", config={"duration": 4}))
    assert first_res.status_code == 200
    first_data = first_res.json()["format"]

    second_res = client.post(
        URL, json=preset(name="  Meme? v2  ", config={"duration": 7})
    )
    assert second_res.status_code == 200
    second_data = second_res.json()["format"]
    assert second_data["name"] == "Meme? v2"
    assert second_data["created_at"] == first_data["created_at"]
    assert second_data["config"] == {"duration": 7}


def test_save_refuses_to_overwrite_corrupt_or_unnamed_existing_preset(client, tmp_path):
    fmt_dir = tmp_path / "projects" / "demo" / "slideshow-formats"
    fmt_dir.mkdir(parents=True, exist_ok=True)
    corrupt_path = fmt_dir / "broken.json"
    corrupt_path.write_text('{"private": invalid JSON')
    res = client.post(URL, json=preset(name="broken"))
    assert res.status_code == 500
    assert res.json() == {"detail": "Unable to read format preset"}
    assert corrupt_path.read_text() == '{"private": invalid JSON'

    non_dict_path = fmt_dir / "listpreset.json"
    non_dict_path.write_text('["not", "an", "object"]')
    res = client.post(URL, json=preset(name="listpreset"))
    assert res.status_code == 500
    assert res.json() == {"detail": "Unable to read format preset"}
    assert non_dict_path.read_text() == '["not", "an", "object"]'

    unnamed_path = fmt_dir / "unnamed.json"
    unnamed_payload = json.dumps({"mode": "meme", "config": {"duration": 5}})
    unnamed_path.write_text(unnamed_payload)
    res = client.post(URL, json=preset(name="unnamed"))
    assert res.status_code == 409
    assert unnamed_path.read_text() == unnamed_payload
