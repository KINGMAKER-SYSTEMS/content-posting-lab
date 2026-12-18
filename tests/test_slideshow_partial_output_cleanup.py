"""Failed meme and b-roll renders must not leave a partial mp4 behind.

`GET /api/slideshow/renders` lists every `*.mp4` in the project's slideshow
output dir, so a half-written clip from a failed ffmpeg run would appear as a
finished render. `_run_render_v2` already unlinks its partial output; these
tests pin the same behaviour for `_run_meme_batch` and `_run_broll_montage`.
"""

import subprocess

import pytest

from routers import slideshow
from routers.slideshow import (
    BrollMontageRequest,
    MemeRenderRequest,
    _run_broll_montage,
    _run_meme_batch,
    jobs,
)


class _FakeCompleted:
    def __init__(self, returncode: int, stderr: bytes = b""):
        self.returncode = returncode
        self.stderr = stderr


@pytest.fixture
def patched_dirs(tmp_path, monkeypatch):
    images = tmp_path / "images"
    output = tmp_path / "output"
    audio = tmp_path / "audio"
    video = tmp_path / "video"
    for d in (images, output, audio, video):
        d.mkdir(parents=True, exist_ok=True)
    (images / "a.jpg").write_bytes(b"jpg-fake")
    (audio / "song.mp3").write_bytes(b"id3-fake")
    broll = video / "broll.mp4"
    broll.write_bytes(b"mp4-fake")
    monkeypatch.setattr(slideshow, "get_project_slideshow_images_dir", lambda p: images)
    monkeypatch.setattr(slideshow, "get_project_slideshow_dir", lambda p: output)
    monkeypatch.setattr(slideshow, "get_project_slideshow_audio_dir", lambda p: audio)
    monkeypatch.setattr(slideshow, "get_project_video_dir", lambda p: video)
    return {
        "images": images, "output": output, "audio": audio, "video": video,
        "broll": broll,
    }


def _fail(kind: str):
    if kind == "timeout":
        return subprocess.TimeoutExpired(cmd="ffmpeg", timeout=300)
    return None


@pytest.mark.parametrize("kind", ["nonzero", "timeout"])
def test_meme_batch_removes_partial_mux_output(patched_dirs, monkeypatch, kind):
    """Audio mux failure must unlink the partly written meme_<id>_<i>.mp4."""
    calls = {"n": 0}

    def fake_run(cmd, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return _FakeCompleted(0)  # block1 succeeds
        # The audio mux pass: ffmpeg half-writes the final mp4, then fails.
        outp = cmd[-1]
        open(outp, "wb").write(b"partial-corrupt-mp4")
        if kind == "timeout":
            raise _fail(kind)
        return _FakeCompleted(1, b"mux-boom")

    monkeypatch.setattr(subprocess, "run", fake_run)

    job_id = "memejob1" + "0" * 7
    _run_meme_batch(job_id, MemeRenderRequest(
        project="p", images=["a.jpg"], batch_size=1, duration=2.0, audio="song.mp3",
    ))

    final = patched_dirs["output"] / f"meme_{job_id[:8]}_000.mp4"
    assert not final.exists(), "partial meme output left in the renders dir"
    assert jobs[job_id]["items"][0]["status"] == "error"
    assert not list(patched_dirs["output"].glob("*.mp4"))


@pytest.mark.parametrize("kind", ["nonzero", "timeout"])
def test_broll_montage_removes_partial_output(patched_dirs, monkeypatch, kind):
    """A failed or timed-out b-roll ffmpeg run must unlink its partial mp4."""
    monkeypatch.setattr(
        slideshow, "_resolve_broll", lambda req, tmp: patched_dirs["broll"]
    )

    def fake_run(cmd, *a, **k):
        outp = cmd[-1]
        open(outp, "wb").write(b"partial-corrupt-mp4")
        if kind == "timeout":
            raise _fail(kind)
        return _FakeCompleted(1, b"montage-boom")

    monkeypatch.setattr(subprocess, "run", fake_run)

    job_id = "brolljob" + "0" * 8
    _run_broll_montage(job_id, BrollMontageRequest(
        project="p", images=["a.jpg"], broll_path=str(patched_dirs["broll"]),
    ))

    final = patched_dirs["output"] / f"broll_montage_{job_id[:8]}.mp4"
    assert not final.exists(), "partial b-roll output left in the renders dir"
    assert jobs[job_id]["status"] == "error"
    assert not list(patched_dirs["output"].glob("*.mp4"))


def test_meme_batch_success_keeps_output(patched_dirs, monkeypatch):
    """The cleanup must not touch a successful render's final mp4."""
    calls = {"n": 0}

    def fake_run(cmd, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:  # the audio mux pass writes the real file
            open(cmd[-1], "wb").write(b"final-mp4")
        return _FakeCompleted(0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    job_id = "memeok00" + "0" * 8
    _run_meme_batch(job_id, MemeRenderRequest(
        project="p", images=["a.jpg"], batch_size=1, duration=2.0, audio="song.mp3",
    ))

    final = patched_dirs["output"] / f"meme_{job_id[:8]}_000.mp4"
    assert final.exists()
    assert jobs[job_id]["items"][0]["status"] == "complete"
