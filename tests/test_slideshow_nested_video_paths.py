"""Block 2 must preserve the identity of recursively listed project videos."""

import asyncio
from pathlib import Path

import pytest

from routers import slideshow


def test_listed_duplicate_basenames_select_exact_video_bytes(tmp_path, monkeypatch):
    video_dir = tmp_path / "project" / "videos"
    expected = {
        "provider/prompt-one/clip.mp4": b"first nested video",
        "provider/prompt-two/clip.mp4": b"second nested video",
        "clip.mp4": b"root decoy",
    }
    for relative, content in expected.items():
        path = video_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    monkeypatch.setattr(slideshow, "get_project_video_dir", lambda _: video_dir)

    videos = asyncio.run(slideshow.list_project_videos("project"))["videos"]

    assert {v["path"] for v in videos} == set(expected)
    assert all(v["name"] == "clip.mp4" for v in videos)
    for video in videos:
        cmd = slideshow._build_block2_cmd(
            video["path"], "video", video_dir, 3, tmp_path / "output.mp4"
        )
        source = Path(cmd[cmd.index("-i") + 1])
        assert source == video_dir / video["path"]
        assert source.read_bytes() == expected[video["path"]]


def test_listing_hides_only_render_output_names_not_folder_names(tmp_path, monkeypatch):
    video_dir = tmp_path / "project" / "videos"
    expected = {
        "prov/slideshow-prompt/a.mp4": b"prompt clip under a folder containing the word",
    }
    hidden = {
        "slideshow_ab12.mp4": b"slideshow render",
        "meme_ab12_001.mp4": b"meme render",
        "broll_montage_ab12.mp4": b"broll montage render",
    }
    for relative, content in {**expected, **hidden}.items():
        path = video_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    monkeypatch.setattr(slideshow, "get_project_video_dir", lambda _: video_dir)

    videos = asyncio.run(slideshow.list_project_videos("project"))["videos"]

    assert {v["path"] for v in videos} == set(expected)


@pytest.mark.parametrize("source", [
    "../clip.mp4", "provider/../clip.mp4", "provider/../../clip.mp4",
    "./clip.mp4", "provider/./clip.mp4", "/clip.mp4", "provider//clip.mp4",
    "provider/", r"provider\clip.mp4", r"C:\clip.mp4", "C:/clip.mp4", "",
])
def test_video_source_rejects_non_relative_or_traversing_paths(tmp_path, source):
    with pytest.raises(ValueError):
        slideshow._build_block2_cmd(source, "video", tmp_path, 3, tmp_path / "out.mp4")


def test_video_source_rejects_absolute_path_even_inside_video_dir(tmp_path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"video")
    with pytest.raises(ValueError):
        slideshow._build_block2_cmd(str(source), "video", tmp_path, 3, tmp_path / "out.mp4")


@pytest.mark.parametrize("directory_link", [False, True])
def test_video_source_rejects_symlink_escape(tmp_path, directory_link):
    video_dir = tmp_path / "videos"
    video_dir.mkdir()
    outside = tmp_path / "videos-sibling"
    outside.mkdir()
    (outside / "clip.mp4").write_bytes(b"outside video")
    if directory_link:
        (video_dir / "provider").symlink_to(outside, target_is_directory=True)
        source = "provider/clip.mp4"
    else:
        (video_dir / "clip.mp4").symlink_to(outside / "clip.mp4")
        source = "clip.mp4"
    with pytest.raises(ValueError, match="Invalid source path"):
        slideshow._build_block2_cmd(source, "video", video_dir, 3, tmp_path / "out.mp4")


def test_missing_nested_video_is_not_replaced_by_root_basename(tmp_path):
    (tmp_path / "clip.mp4").write_bytes(b"root decoy")
    with pytest.raises(FileNotFoundError):
        slideshow._build_block2_cmd(
            "provider/missing/clip.mp4", "video", tmp_path, 3, tmp_path / "out.mp4"
        )


def test_image_source_still_requires_single_filename(tmp_path):
    with pytest.raises(ValueError):
        slideshow._build_block2_cmd(
            "nested/image.jpg", "image", tmp_path, 3, tmp_path / "out.mp4"
        )
