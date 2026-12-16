"""Slideshow path getters must not create a project that was never created."""

import pytest

import project_manager


@pytest.fixture
def projects_root(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    root.mkdir()
    monkeypatch.setattr(project_manager, "PROJECTS_DIR", root)
    return root


@pytest.mark.parametrize(
    "getter",
    [
        project_manager.get_project_slideshow_dir,
        project_manager.get_project_slideshow_images_dir,
        project_manager.get_project_slideshow_audio_dir,
        project_manager.get_project_slideshow_formats_dir,
    ],
)
def test_slideshow_getter_does_not_create_missing_project(projects_root, getter):
    with pytest.raises(project_manager.ProjectNotFound):
        getter("missing-name")

    assert not (projects_root / "missing-name").exists()
    assert project_manager.list_projects() == []


def test_slideshow_getters_create_leaf_inside_real_project(projects_root):
    project_manager.create_project("real-one")

    images = project_manager.get_project_slideshow_images_dir("real-one")
    audio = project_manager.get_project_slideshow_audio_dir("real-one")
    formats = project_manager.get_project_slideshow_formats_dir("real-one")
    render = project_manager.get_project_slideshow_dir("real-one")

    assert images == projects_root / "real-one" / "slideshow-images"
    assert audio == projects_root / "real-one" / "slideshow-audio"
    assert formats == projects_root / "real-one" / "slideshow-formats"
    assert render == projects_root / "real-one" / "videos" / "slideshow"
    for path in (images, audio, formats, render):
        assert path.is_dir()
    assert [p["name"] for p in project_manager.list_projects()] == ["real-one"]


def test_create_and_delete_real_project_still_work(projects_root):
    project_manager.create_project("real-two")
    assert (projects_root / "real-two" / "videos").is_dir()

    assert project_manager.delete_project("real-two") is True
    assert not (projects_root / "real-two").exists()
