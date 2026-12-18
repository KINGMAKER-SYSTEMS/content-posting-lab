"""Failure-path tests for the slideshow V2 render pipeline (_run_render_v2).

The /slideshow/render-v2 endpoint runs a 3-phase FFmpeg pipeline
(Block 1 shuffle, Block 2 static, Assembly) in a thread pool. Each phase
shells out via subprocess.run and raises RuntimeError on a non-zero return
code; the synchronous worker records the failure in the shared `jobs` dict
and ALWAYS removes its tmp dir in a finally block.

These tests cover the gaps the unit tests left open:
  - intermediate FFmpeg failures at each of the 3 phases
  - overlay PNG base64 decode errors (and data-URI prefix stripping)
  - audio path resolution edge cases (missing vs present)
  - tmp directory cleanup on exception
"""

import base64
import subprocess
from pathlib import Path

import pytest

from routers import slideshow
from routers.slideshow import (
    BlockOneConfig,
    BlockTwoConfig,
    BrollMontageRequest,
    MemeRenderRequest,
    RenderV2Request,
    _run_broll_montage,
    _run_meme_batch,
    _run_render_v2,
    jobs,
)


class _FakeCompleted:
    """Stand-in for subprocess.CompletedProcess."""

    def __init__(self, returncode: int, stderr: bytes = b""):
        self.returncode = returncode
        self.stderr = stderr


def _make_body(project="p", overlay_png=None, audio=None):
    return RenderV2Request(
        project=project,
        block1=BlockOneConfig(images=["a.jpg"], duration=2.0, overlay_png=overlay_png),
        block2=BlockTwoConfig(source="b.jpg", source_type="image", duration=2.0),
        audio=audio,
    )


@pytest.fixture
def patched_dirs(tmp_path, monkeypatch):
    """Point every project dir helper at isolated tmp subdirs."""
    images = tmp_path / "images"
    output = tmp_path / "output"
    audio = tmp_path / "audio"
    video = tmp_path / "video"
    for d in (images, output, audio, video):
        d.mkdir(parents=True, exist_ok=True)
    # Source files must exist on disk: _validate_image checks existence, and
    # Block 2's image source resolves under the images dir as well.
    (images / "a.jpg").write_bytes(b"jpg-fake")
    (images / "b.jpg").write_bytes(b"jpg-fake")
    monkeypatch.setattr(slideshow, "get_project_slideshow_images_dir", lambda p: images)
    monkeypatch.setattr(slideshow, "get_project_slideshow_dir", lambda p: output)
    monkeypatch.setattr(slideshow, "get_project_slideshow_audio_dir", lambda p: audio)
    monkeypatch.setattr(slideshow, "get_project_video_dir", lambda p: video)
    return {"images": images, "output": output, "audio": audio, "video": video}


@pytest.fixture
def track_tmp(monkeypatch):
    """Capture the tmp dir created by the worker and whether it was cleaned up."""
    state = {"created": [], "removed": []}
    real_mkdtemp = slideshow.tempfile.mkdtemp

    def spy_mkdtemp(*a, **k):
        d = real_mkdtemp(*a, **k)
        state["created"].append(d)
        return d

    real_rmtree = slideshow.safe_rmtree

    def spy_rmtree(path, *a, **k):
        state["removed"].append(str(path))
        return real_rmtree(path, *a, **k)

    monkeypatch.setattr(slideshow.tempfile, "mkdtemp", spy_mkdtemp)
    monkeypatch.setattr(slideshow, "safe_rmtree", spy_rmtree)
    return state


def _assert_tmp_cleaned(track_tmp):
    assert track_tmp["created"], "worker never created a tmp dir"
    tmp = track_tmp["created"][0]
    assert tmp in track_tmp["removed"], "tmp dir was not passed to safe_rmtree"
    assert not Path(tmp).exists(), "tmp dir still on disk after worker finished"


# ── FFmpeg phase failures ────────────────────────────────────────────────


@pytest.mark.parametrize(
    "fail_call,expected_msg",
    [
        (1, "Block 1 FFmpeg failed"),
        (2, "Block 2 FFmpeg failed"),
        (3, "Assembly FFmpeg failed"),
    ],
)
def test_ffmpeg_failure_at_each_phase(
    patched_dirs, track_tmp, monkeypatch, fail_call, expected_msg
):
    """A non-zero return at phase N records that phase's error and cleans tmp."""
    calls = {"n": 0}

    def fake_run(cmd, *a, **k):
        calls["n"] += 1
        if calls["n"] == fail_call:
            return _FakeCompleted(1, b"boom-stderr")
        return _FakeCompleted(0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    job_id = "job-phase"
    _run_render_v2(job_id, _make_body())

    assert jobs[job_id]["status"] == "error"
    assert expected_msg in jobs[job_id]["message"]
    assert "boom-stderr" in jobs[job_id]["message"]
    assert calls["n"] == fail_call  # short-circuited at the failing phase
    _assert_tmp_cleaned(track_tmp)


def test_block1_failure_cascades_skip_block2_and_assembly(
    patched_dirs, track_tmp, monkeypatch
):
    """Block 1 failure must short-circuit: Block 2 and Assembly never shell out."""
    seen = {"block1": False, "block2": False, "assembly": False}

    def fake_run(cmd, *a, **k):
        joined = " ".join(str(c) for c in cmd)
        if joined.endswith("block1.mp4"):
            seen["block1"] = True
            return _FakeCompleted(1, b"block1-boom")
        if joined.endswith("block2.mp4"):
            seen["block2"] = True
        else:
            seen["assembly"] = True
        return _FakeCompleted(0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    job_id = "job-cascade"
    _run_render_v2(job_id, _make_body())

    assert jobs[job_id]["status"] == "error"
    assert "Block 1 FFmpeg failed" in jobs[job_id]["message"]
    assert seen["block1"] is True
    assert seen["block2"] is False, "Block 2 ran after Block 1 failed"
    assert seen["assembly"] is False, "Assembly ran after Block 1 failed"
    _assert_tmp_cleaned(track_tmp)


def test_assembly_failure_removes_partial_output(
    patched_dirs, track_tmp, monkeypatch
):
    """A failed assembly pass must not leave a partial mp4 in the output dir."""
    output_file = patched_dirs["output"] / "slideshow_job-orph.mp4"

    def fake_run(cmd, *a, **k):
        joined = " ".join(str(c) for c in cmd)
        if "concat=n=2" in joined:  # the assembly pass
            output_file.write_bytes(b"partial-corrupt-mp4")  # ffmpeg half-wrote it
            return _FakeCompleted(1, b"assembly-boom")
        return _FakeCompleted(0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    job_id = "job-orph"
    _run_render_v2(job_id, _make_body())

    assert jobs[job_id]["status"] == "error"
    assert "Assembly FFmpeg failed" in jobs[job_id]["message"]
    assert not output_file.exists(), "partial output mp4 left orphaned on disk"
    _assert_tmp_cleaned(track_tmp)


def test_success_path_records_complete_and_cleans_tmp(
    patched_dirs, track_tmp, monkeypatch
):
    """All three phases succeed → status complete, tmp still cleaned up."""
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _FakeCompleted(0))

    job_id = "job-ok"
    _run_render_v2(job_id, _make_body())

    assert jobs[job_id]["status"] == "complete"
    assert jobs[job_id]["progress"] == 100
    _assert_tmp_cleaned(track_tmp)


# ── Overlay PNG decoding ─────────────────────────────────────────────────


def test_overlay_bad_base64_errors_and_cleans_tmp(
    patched_dirs, track_tmp, monkeypatch
):
    """Undecodable overlay base64 fails before any FFmpeg call, tmp cleaned."""
    ran = {"n": 0}

    def fake_run(*a, **k):
        ran["n"] += 1
        return _FakeCompleted(0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    job_id = "job-badpng"
    _run_render_v2(job_id, _make_body(overlay_png="!!!not-base64!!!"))

    assert jobs[job_id]["status"] == "error"
    assert ran["n"] == 0  # decode blew up before Pass 1
    _assert_tmp_cleaned(track_tmp)


def test_overlay_data_uri_prefix_is_stripped(patched_dirs, track_tmp, monkeypatch):
    """A data: URI prefix is dropped and the rest is decoded to overlay.png."""
    raw = b"\x89PNG\r\n\x1a\n-fake"
    b64 = base64.b64encode(raw).decode()
    written = {"overlay": None}

    def fake_run(cmd, *a, **k):
        # By Pass 1 the overlay file must exist with the decoded bytes.
        for tok in cmd:
            if str(tok).endswith("overlay.png"):
                written["overlay"] = Path(tok).read_bytes()
        return _FakeCompleted(0)

    monkeypatch.setattr(subprocess, "run", fake_run)

    job_id = "job-datauri"
    _run_render_v2(
        job_id, _make_body(overlay_png=f"data:image/png;base64,{b64}")
    )

    assert jobs[job_id]["status"] == "complete"
    assert written["overlay"] == raw




@pytest.mark.parametrize("bad_audio_kind", ["traversal", "absolute", "symlink"])
@pytest.mark.parametrize("runner", ["render-v2", "meme", "broll"])
def test_render_runners_reject_audio_outside_project(
    patched_dirs, monkeypatch, tmp_path, runner, bad_audio_kind
):
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"not-audio")
    if bad_audio_kind == "traversal":
        audio = "../outside.mp3"
    elif bad_audio_kind == "absolute":
        audio = str(outside)
    else:
        (patched_dirs["audio"] / "linked.mp3").symlink_to(outside)
        audio = "linked.mp3"

    def unexpected_ffmpeg(*args, **kwargs):
        pytest.fail("ffmpeg must not run for an invalid audio path")

    monkeypatch.setattr(subprocess, "run", unexpected_ffmpeg)
    monkeypatch.setattr(slideshow, "_resolve_broll", lambda req, tmp: outside)
    job_id = f"invalid-audio-{runner}-{bad_audio_kind}"

    if runner == "render-v2":
        _run_render_v2(job_id, _make_body(audio=audio))
    elif runner == "meme":
        _run_meme_batch(job_id, MemeRenderRequest(
            project="p", images=["a.jpg"], batch_size=1, duration=2, audio=audio
        ))
    else:
        _run_broll_montage(job_id, BrollMontageRequest(
            project="p", images=["a.jpg"], broll_path=str(outside), audio=audio
        ))

    assert jobs[job_id]["status"] == "error"
    assert "audio" in jobs[job_id].get("message", jobs[job_id].get("error", "")).lower()


# ── Audio path resolution ────────────────────────────────────────────────


def test_missing_audio_resolves_to_none(patched_dirs, track_tmp, monkeypatch):
    """A named-but-absent audio file leaves audio_path None (no audio in assembly)."""
    captured = {}

    def fake_assemble(b1, b2, audio_path, out, dur):
        captured["audio_path"] = audio_path
        return ["ffmpeg", "-y"]

    monkeypatch.setattr(slideshow, "_assemble_final_cmd", fake_assemble)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _FakeCompleted(0))

    job_id = "job-noaudio"
    _run_render_v2(job_id, _make_body(audio="ghost.mp3"))

    assert captured["audio_path"] is None
    assert jobs[job_id]["status"] == "complete"


def test_present_audio_resolves_to_path(patched_dirs, track_tmp, monkeypatch):
    """An existing audio file under the audio dir is resolved and passed through."""
    audio_file = patched_dirs["audio"] / "song.mp3"
    audio_file.write_bytes(b"id3-fake")
    captured = {}

    def fake_assemble(b1, b2, audio_path, out, dur):
        captured["audio_path"] = audio_path
        return ["ffmpeg", "-y"]

    monkeypatch.setattr(slideshow, "_assemble_final_cmd", fake_assemble)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _FakeCompleted(0))

    job_id = "job-audio"
    _run_render_v2(job_id, _make_body(audio="song.mp3"))

    assert captured["audio_path"] == audio_file
    assert jobs[job_id]["status"] == "complete"


# ── Timing validation (infinite-loop / OOM guard) ────────────────────────

import asyncio
import math

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

BAD_SPEEDS = [0, -0.5, -1.0, 1e-6, float("nan"), float("inf"), float("-inf")]
BAD_DURATIONS = [0, -1.0, float("nan"), float("inf"), 1e9]


def _v2(duration=2.0, shuffle_speed=0.4, block2_duration=2.0):
    return RenderV2Request(
        project="p",
        block1=BlockOneConfig(images=["a.jpg"], duration=duration, shuffle_speed=shuffle_speed),
        block2=BlockTwoConfig(source="b.jpg", source_type="image", duration=block2_duration),
    )


def _meme(duration=2.0, shuffle_speed=0.4, beats=None):
    return MemeRenderRequest(
        project="p", images=["a.jpg"], batch_size=1,
        duration=duration, shuffle_speed=shuffle_speed, beats=beats,
    )


@pytest.fixture
def no_executor(monkeypatch):
    """Fail the test if a bad request ever reaches the thread pool."""
    def boom(*a, **k):
        raise AssertionError("render was scheduled for an invalid request")

    monkeypatch.setattr(slideshow, "_run_render_v2", boom)
    monkeypatch.setattr(slideshow, "_run_meme_batch", boom)


def _call_400(coro):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(coro)
    assert exc.value.status_code == 400


@pytest.mark.parametrize("speed", BAD_SPEEDS)
def test_render_v2_rejects_bad_shuffle_speed(speed, no_executor):
    _call_400(slideshow.start_render_v2(_v2(shuffle_speed=speed)))


@pytest.mark.parametrize("duration", BAD_DURATIONS)
def test_render_v2_rejects_bad_duration(duration, no_executor):
    _call_400(slideshow.start_render_v2(_v2(duration=duration)))
    _call_400(slideshow.start_render_v2(_v2(block2_duration=duration)))


@pytest.mark.parametrize("speed", BAD_SPEEDS)
def test_render_meme_rejects_bad_shuffle_speed(speed, no_executor):
    _call_400(slideshow.start_meme_render(_meme(shuffle_speed=speed)))


@pytest.mark.parametrize("duration", BAD_DURATIONS)
def test_render_meme_rejects_bad_duration(duration, no_executor):
    _call_400(slideshow.start_meme_render(_meme(duration=duration)))
    _call_400(slideshow.start_meme_render(_meme(duration=duration, beats=[0.5, 1.0])))


@pytest.mark.parametrize("speed", BAD_SPEEDS)
@pytest.mark.parametrize("duration", [2.0, *BAD_DURATIONS])
def test_build_block1_cmd_refuses_bad_timing(speed, duration, patched_dirs):
    if duration == 2.0 and math.isfinite(speed) and speed >= slideshow.MIN_SHUFFLE_SPEED_S:
        pytest.skip("valid combination")
    with pytest.raises(ValueError):
        slideshow._build_block1_cmd(
            ["a.jpg"], patched_dirs["images"] if isinstance(patched_dirs, dict) else patched_dirs,
            duration, speed, None, Path("out.mp4"),
        )


def test_build_block1_cmd_segment_count_is_bounded(patched_dirs):
    images_dir = patched_dirs["images"] if isinstance(patched_dirs, dict) else patched_dirs
    # Largest legal request: 120 s at the minimum speed would be 6000 segments -> refused.
    with pytest.raises(ValueError):
        slideshow._build_block1_cmd(
            ["a.jpg"], images_dir, slideshow.MAX_BLOCK_DURATION_S,
            slideshow.MIN_SHUFFLE_SPEED_S, None, Path("out.mp4"),
        )
    # A legal request stays at or under the cap.
    cmd = slideshow._build_block1_cmd(
        ["a.jpg"], images_dir, 120.0, 0.4, None, Path("out.mp4"),
    )
    assert cmd.count("-loop") <= slideshow.MAX_BLOCK1_SEGMENTS


def test_http_layer_returns_400_for_non_finite_json(no_executor):
    app = FastAPI()
    app.include_router(slideshow.router, prefix="/api/slideshow")
    client = TestClient(app)
    raw = (
        '{"project":"p","block1":{"images":["a.jpg"],"duration":2,"shuffle_speed":%s},'
        '"block2":{"source":"b.jpg","source_type":"image","duration":2}}'
    )
    for bad in ("0", "-0.5", "1e-6", "NaN", "Infinity"):
        r = client.post(
            "/api/slideshow/render-v2", content=raw % bad,
            headers={"content-type": "application/json"},
        )
        assert r.status_code == 400, bad


# ── B-roll path & URL confinement ────────────────────────────────────────


def test_broll_path_outside_project_videos_refused(patched_dirs, tmp_path, monkeypatch):
    """broll_path outside the project's videos/ dir is refused with ValueError / error job."""
    other_project_video = tmp_path / "other_project" / "videos" / "secret.mp4"
    other_project_video.parent.mkdir(parents=True)
    other_project_video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16)

    symlink_escape = patched_dirs["video"] / "escape.mp4"
    symlink_escape.symlink_to(other_project_video)

    traversal = patched_dirs["video"] / ".." / "other_project" / "videos" / "secret.mp4"

    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append((a, k)))

    for bad_path in ("/etc/hosts.mp4", str(other_project_video), str(symlink_escape), str(traversal)):
        req = BrollMontageRequest(project="p", images=["a.jpg"], broll_path=bad_path)
        with pytest.raises(ValueError, match="videos"):
            slideshow._resolve_broll(req, tmp_path)

        job_id = f"broll-bad-path-{abs(hash(bad_path))}"
        _run_broll_montage(job_id, req)
        assert jobs[job_id]["status"] == "error"
        assert "videos" in jobs[job_id]["message"].lower()

    assert calls == []


def test_broll_path_inside_project_videos_allowed(patched_dirs, tmp_path):
    """A regular video file strictly inside the project's videos/ dir is accepted."""
    good = patched_dirs["video"] / "clip.mp4"
    good.write_bytes(b"mp4-bytes")
    req = BrollMontageRequest(project="p", images=["a.jpg"], broll_path=str(good))
    assert slideshow._resolve_broll(req, tmp_path) == good.resolve()


def test_broll_filename_symlink_outside_project_refused(patched_dirs, tmp_path):
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"mp4-bytes")
    (patched_dirs["video"] / "link.mp4").symlink_to(outside)
    req = BrollMontageRequest(project="p", images=["a.jpg"], broll_filename="link.mp4")
    with pytest.raises(ValueError, match="escapes"):
        slideshow._resolve_broll(req, tmp_path)


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://127.0.0.1:8000/video.mp4",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal.mp4",
        "http://172.16.0.1/internal.mp4",
        "http://192.168.1.10/internal.mp4",
        "http://[::1]:8000/loopback.mp4",
        "http://[::ffff:169.254.169.254]/latest",
        "http://localhost:8000/video.mp4",
        "http://backend.railway.internal/video.mp4",
        "https://user:pass@example.com/video.mp4",
        "file:///etc/passwd",
    ],
)
def test_broll_url_blocks_non_public_targets_before_subprocess(
    patched_dirs, tmp_path, monkeypatch, bad_url
):
    """Non-public or malformed broll_url values never reach subprocess.run."""
    calls = []

    def fail_subprocess(*args, **kwargs):
        calls.append((args, kwargs))
        pytest.fail("subprocess.run must not be called for a non-public broll_url")

    monkeypatch.setattr(subprocess, "run", fail_subprocess)

    req = BrollMontageRequest(project="p", images=["a.jpg"], broll_url=bad_url)
    with pytest.raises(ValueError):
        slideshow._resolve_broll(req, tmp_path)

    job_id = f"broll-bad-url-{abs(hash(bad_url))}"
    _run_broll_montage(job_id, req)
    assert jobs[job_id]["status"] == "error"
    assert calls == []


def test_broll_url_blocks_hostname_resolving_to_private_ip(patched_dirs, tmp_path, monkeypatch):
    """A hostname that resolves to any non-global address never reaches subprocess.run."""
    import socket as _socket

    def fake_getaddrinfo(host, port, type=0):
        return [
            (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
            (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("169.254.169.254", port)),
        ]

    calls = []
    monkeypatch.setattr(_socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append((a, k)))

    req = BrollMontageRequest(project="p", images=["a.jpg"], broll_url="https://rebind.example/clip.mp4")
    with pytest.raises(ValueError, match="public"):
        slideshow._resolve_broll(req, tmp_path)
    assert calls == []


def test_broll_url_passes_max_filesize_and_validates_curl_redirects(patched_dirs, tmp_path, monkeypatch):
    """Public URLs pass --max-filesize to yt-dlp and curl and block redirects to internal hosts."""
    import socket as _socket

    monkeypatch.setattr(
        _socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
        ],
    )

    cmds = []

    class _FakeProc:
        def __init__(self, returncode, stdout=b"", stderr=b""):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def fake_run(cmd, *a, **k):
        cmds.append(cmd)
        if cmd[0] == "yt-dlp":
            return _FakeProc(1, stderr=b"yt-dlp failed")
        if "-I" in cmd:
            # HEAD redirect probe of the validated public URL settles cleanly.
            return _FakeProc(0, stdout=b"200 ")
        # Simulate curl GET receiving a redirect to metadata IP
        return _FakeProc(0, stdout=b"302 http://169.254.169.254/latest/meta-data/")

    monkeypatch.setattr(subprocess, "run", fake_run)

    req = BrollMontageRequest(project="p", images=["a.jpg"], broll_url="https://cdn.example/clip.mp4")
    with pytest.raises(ValueError, match="public"):
        slideshow._resolve_broll(req, tmp_path)

    assert len(cmds) == 3
    probe_cmd, ytdlp_cmd, curl_cmd = cmds
    assert probe_cmd[0] == "curl" and "-I" in probe_cmd
    assert "-sL" not in probe_cmd and "-L" not in probe_cmd
    assert ytdlp_cmd[0] == "yt-dlp"
    assert "--max-filesize" in ytdlp_cmd
    assert "--no-check-certificates" not in ytdlp_cmd
    assert curl_cmd[0] == "curl"
    assert "--max-filesize" in curl_cmd
    assert "-sL" not in curl_cmd and "-L" not in curl_cmd
    assert not any("169.254.169.254" in str(tok) for cmd in cmds for tok in cmd)


@pytest.mark.parametrize(
    "redirect_target",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:8000/projects/p/videos/clip.mp4",
    ],
)
def test_broll_url_redirect_hop_to_internal_is_refused_before_ytdlp(
    patched_dirs, tmp_path, monkeypatch, redirect_target
):
    """A public URL 302ing to loopback/link-local is refused before yt-dlp runs."""
    import socket as _socket

    monkeypatch.setattr(
        _socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
        ],
    )

    cmds = []

    class _FakeProc:
        def __init__(self, returncode, stdout=b"", stderr=b""):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    def fake_run(cmd, *a, **k):
        cmds.append(cmd)
        if "-I" in cmd:
            return _FakeProc(0, stdout=f"302 {redirect_target}".encode())
        pytest.fail("no fetch may run after an invalid redirect hop")

    monkeypatch.setattr(subprocess, "run", fake_run)

    req = BrollMontageRequest(project="p", images=["a.jpg"], broll_url="https://cdn.example/clip.mp4")
    with pytest.raises(ValueError, match="public"):
        slideshow._resolve_broll(req, tmp_path)

    assert not any(cmd[0] == "yt-dlp" for cmd in cmds)
    assert len(cmds) == 1
    assert not any(
        target in str(tok)
        for cmd in cmds
        for tok in cmd
        for target in ("169.254.169.254", "127.0.0.1")
    )


def test_broll_url_curl_fallback_follows_public_redirect_and_sanitizes_errors(
    patched_dirs, tmp_path, monkeypatch
):
    """Valid public redirects succeed; yt-dlp failure errors strip query strings and tokens."""
    import socket as _socket

    monkeypatch.setattr(
        _socket,
        "getaddrinfo",
        lambda host, port, type=0: [
            (_socket.AF_INET, _socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
        ],
    )

    class _FakeProc:
        def __init__(self, returncode, stdout=b"", stderr=b""):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    hop = {"n": 0}

    def fake_run_redirect_ok(cmd, *a, **k):
        if cmd[0] == "yt-dlp":
            return _FakeProc(1, stderr=b"no extractor")
        if "-I" in cmd:
            if cmd[-1] == "https://cdn.example/clip.mp4":
                return _FakeProc(0, stdout=b"302 https://edge.example/final.mp4")
            return _FakeProc(0, stdout=b"200 ")
        hop["n"] += 1
        if hop["n"] == 1:
            return _FakeProc(0, stdout=b"302 https://edge.example/final.mp4")
        out_path = Path(cmd[cmd.index("-o") + 1])
        out_path.write_bytes(b"\x00" * 12000)
        return _FakeProc(0, stdout=b"200 ")

    monkeypatch.setattr(subprocess, "run", fake_run_redirect_ok)
    dl = slideshow._resolve_broll(
        BrollMontageRequest(project="p", images=["a.jpg"], broll_url="https://cdn.example/clip.mp4"),
        tmp_path,
    )
    assert dl.exists() and dl.stat().st_size == 12000
    assert hop["n"] == 2

    def fake_run_fail(cmd, *a, **k):
        if cmd[0] == "yt-dlp":
            return _FakeProc(
                1,
                stderr=b"ERROR: https://user:secretpass@cdn.example/v.mp4?token=abc123&sig=xyz Authorization: Bearer supersecretvalue",
            )
        if "-I" in cmd:
            return _FakeProc(0, stdout=b"200 ")
        return _FakeProc(22, stdout=b"403 ")

    monkeypatch.setattr(subprocess, "run", fake_run_fail)
    with pytest.raises(ValueError) as exc_info:
        slideshow._resolve_broll(
            BrollMontageRequest(project="p", images=["a.jpg"], broll_url="https://cdn.example/clip.mp4"),
            tmp_path,
        )
    msg = str(exc_info.value)
    assert "secretpass" not in msg
    assert "abc123" not in msg
    assert "supersecretvalue" not in msg
