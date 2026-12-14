"""Caller-controlled URLs must never become yt-dlp command-line options."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import clipper, recreate
from scraper import frame_extractor as fe
from services import sound_cache
from services.video_urls import validate_video_url


BAD_URLS = [
    "--exec=touch x", "--batch-file=/etc/passwd", "--plugin-dirs=clips",
    "--config-locations=clips", "file:///etc/passwd", "/etc/passwd",
    "ftp://example.test/video", "https://", "https:///video", "",
    None, 42, ["https://example.test/video"], "https://[broken",
    "https://example.test:bad/video", "https://example.test/\nvideo",
]


@pytest.mark.parametrize("url", BAD_URLS)
def test_download_url_rejects_before_spawning(monkeypatch, url):
    def forbidden(*args, **kwargs):
        pytest.fail("invalid URL reached filesystem or subprocess work")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    monkeypatch.setattr(clipper, "_get_clipper_dir", forbidden)
    app = FastAPI()
    app.include_router(clipper.router)
    with TestClient(app) as client:
        response = client.post("/download-url", json={"video_url": url})
    assert response.status_code == 400
    assert response.json()["detail"] == "video_url must be an http:// or https:// URL"


@pytest.mark.parametrize("module,endpoint", [
    (clipper, "websocket_clipper"), (recreate, "websocket_recreate"),
])
@pytest.mark.parametrize("url", BAD_URLS)
def test_websocket_rejects_before_launch(monkeypatch, module, endpoint, url):
    def forbidden(*args, **kwargs):
        pytest.fail("invalid URL launched a pipeline")

    monkeypatch.setattr(module, "_run_pipeline", forbidden)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    if module is recreate:
        monkeypatch.setattr(module, "_safe_recreate_job_dir", lambda *args: None)
    app = FastAPI()
    app.include_router(module.router)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/safe-job") as ws:
            # The socket stays usable after each refused start.
            for _ in range(2):
                ws.send_json({"action": "start", "video_url": url})
                result = ws.receive_json()
                assert result == {
                    "event": "error",
                    "error": "video_url must be an http:// or https:// URL",
                }


@pytest.mark.parametrize("url", [
    "http://example.test/video", "https://example.test/video?x=1",
    "HTTPS://example.test/video", " https://example.test/video ",
])
def test_http_urls_allowed(url):
    assert validate_video_url(url) == url.strip()


@pytest.mark.parametrize("url", ["https://example.test/video", "--exec=touch x"])
@pytest.mark.parametrize("helper", ["download", "profile", "thumbnail"])
@pytest.mark.parametrize("cookies", [False, True])
async def test_frame_extractor_url_is_one_positional_argument(
    monkeypatch, tmp_path, url, helper, cookies,
):
    calls = []
    jar = tmp_path / "cookies.txt"
    jar.write_text("# Netscape HTTP Cookie File\n")
    monkeypatch.setattr(fe, "_check_deps", lambda: None)
    monkeypatch.setattr(fe, "get_cookies_path", lambda: jar if cookies else None)
    monkeypatch.setattr(fe, "_in_container", lambda: True)
    dest = tmp_path / "video.mp4"

    async def spawn(*cmd, **kwargs):
        calls.append(list(cmd))
        if helper == "download":
            dest.touch()

        async def communicate():
            return b"", b""

        return SimpleNamespace(returncode=0, communicate=communicate)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    if helper == "download":
        await fe.download_video(url, dest)
    elif helper == "profile":
        await fe.list_profile_videos(url)
    else:
        with pytest.raises(RuntimeError, match="No thumbnail downloaded"):
            await fe.get_thumbnail(url, tmp_path / "thumb.jpg")
    assert len(calls) == (2 if helper == "thumbnail" else 1)
    for cmd in calls:
        assert cmd[-2:] == ["--", url]
        assert cmd.count("--") == 1
        if cookies:
            assert cmd.index("--cookies") < cmd.index("--")
            assert cmd[cmd.index("--cookies") + 1] == str(jar)


@pytest.mark.parametrize("url", ["https://example.test/video", "--exec=touch x"])
def test_sound_download_url_is_one_positional_argument(monkeypatch, tmp_path, url):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "yt-dlp":
            assert cmd[-2:] == ["--", url]
            output_template = cmd[cmd.index("-o") + 1]
            Path(output_template.replace("%(ext)s", "mp4")).touch()
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(sound_cache.subprocess, "run", run)
    sound_cache._download_and_extract(url, tmp_path / "audio.mp3")
    assert [cmd[0] for cmd in calls] == ["yt-dlp", "ffmpeg"]
