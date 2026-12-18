"""HTTP coverage for single-file slideshow delete routes.

`delete_image`, `delete_audio` and `delete_render` must refuse a filename that
does not match ``_SAFE_FILENAME_RE`` with 400 ``Invalid filename``, and a
well-formed filename with no backing file with 404. Nothing outside the
project's slideshow directory may be deleted, so after each refusal any file
the request aimed at must survive. The upload/format/delete-all suites never
called these routes; this file pins the contract.

The traversal value ``..%2Fsecret.png`` is posted both ways: over HTTP the
test client unquotes the path before routing, so the literal slash makes the
router itself answer 404 before the handler runs; decoded (``../secret.png``),
as FastAPI would hand a matched path parameter to the handler, the regex
guard must answer 400 ``Invalid filename``. Dotfiles like ``.hidden.png``
fail the regex because it requires an alphanumeric, ``_`` or ``-`` first
character. ``ghost.png`` is well formed but absent.
"""

from urllib.parse import unquote

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import project_manager
from project_manager import (
    get_project_slideshow_audio_dir,
    get_project_slideshow_dir,
    get_project_slideshow_images_dir,
)
from routers import slideshow


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(project_manager, "PROJECTS_DIR", tmp_path / "projects")
    project_manager.create_project("demo")
    app = FastAPI()
    app.include_router(slideshow.router, prefix="/api/slideshow")
    with TestClient(app) as client:
        yield client


BAD_CASES = ["..%2Fsecret.png", ".hidden.png"]
NOT_FOUND_CASES = ["ghost.png"]

ROUTES = ["/api/slideshow/images", "/api/slideshow/audio", "/api/slideshow/renders"]

NOT_FOUND_DETAIL = {
    "/api/slideshow/images": "Image not found",
    "/api/slideshow/audio": "Audio not found",
    "/api/slideshow/renders": "Render not found",
}

DELETE_HANDLERS = {
    "/api/slideshow/images": slideshow.delete_image,
    "/api/slideshow/audio": slideshow.delete_audio,
    "/api/slideshow/renders": slideshow.delete_render,
}


def _slideshow_dir(route):
    if route.endswith("/images"):
        return get_project_slideshow_images_dir("demo")
    if route.endswith("/audio"):
        return get_project_slideshow_audio_dir("demo")
    return get_project_slideshow_dir("demo")


def _targets(route):
    """(exterior secret file, dotfile) the bad names would aim at."""
    if route.endswith("/images"):
        return "secret.png", ".hidden.png"
    if route.endswith("/audio"):
        return "secret.mp3", ".hidden.mp3"
    return "secret.mp4", ".hidden.mp4"


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("filename", BAD_CASES)
@pytest.mark.asyncio
async def test_delete_handler_refuses_unsafe_filename(
    tmp_path, monkeypatch, route, filename
):
    """The decoded filename the handler would receive is refused with 400."""
    monkeypatch.setattr(project_manager, "PROJECTS_DIR", tmp_path / "projects")
    project_manager.create_project("demo")
    secret_name, hidden_name = _targets(route)
    # The traversal target lives in the project root, outside the slideshow dir.
    secret = tmp_path / "projects" / "demo" / secret_name
    secret.write_bytes(b"x")
    hidden = _slideshow_dir(route) / hidden_name
    hidden.write_bytes(b"x")

    with pytest.raises(HTTPException) as exc:
        await DELETE_HANDLERS[route](filename=unquote(filename), project="demo")

    assert exc.value.status_code == 400
    assert exc.value.detail == "Invalid filename"
    assert secret.exists()  # traversal target outside the slideshow dir survives
    assert hidden.exists()


@pytest.mark.parametrize("route", ROUTES)
def test_delete_route_refuses_dotfile_and_survives(client, tmp_path, route):
    secret_name, hidden_name = _targets(route)
    secret = tmp_path / "projects" / "demo" / secret_name
    secret.write_bytes(b"x")
    hidden = _slideshow_dir(route) / hidden_name
    hidden.write_bytes(b"x")

    response = client.delete(route + "/" + hidden_name, params={"project": "demo"})

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Invalid filename"
    assert secret.exists() and hidden.exists()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("filename", NOT_FOUND_CASES)
def test_delete_missing_file_404(client, route, filename):
    response = client.delete(route + "/" + filename, params={"project": "demo"})

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == NOT_FOUND_DETAIL[route]
    assert not (_slideshow_dir(route) / filename).exists()
