"""Direct coverage of provider output cropping and prompt folder names."""

import json
import shutil
import subprocess

import pytest

from providers.base import crop_to_vertical, slugify


requires_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe are required for real provider crops",
)


def _probe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True, check=True, timeout=30,
    )
    return json.loads(result.stdout)["streams"]


def _audio_packets(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_packets",
         "-show_data_hash", "sha256", "-show_entries", "packet=size,data_hash",
         "-of", "json", str(path)],
        capture_output=True, check=True, timeout=30,
    )
    return json.loads(result.stdout)["packets"]


@requires_ffmpeg
@pytest.mark.parametrize("with_audio", [True, False], ids=["audio", "silent"])
async def test_crop_to_vertical_in_place(tmp_path, with_audio):
    src = tmp_path / "landscape.mp4"
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
        "color=c=blue:s=1280x720:r=10:d=0.5",
    ]
    if with_audio:
        command += ["-f", "lavfi", "-i", "sine=frequency=440:duration=0.5"]
    command += [
        "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast",
        "-pix_fmt", "yuv420p", "-c:a", "aac", str(src),
    ]
    subprocess.run(command, capture_output=True, check=True, timeout=30)
    original_bytes = src.read_bytes()
    before = _probe(src)
    video_before = next(stream for stream in before if stream["codec_type"] == "video")
    assert (video_before["width"], video_before["height"]) == (1280, 720)
    audio_before = _audio_packets(src) if with_audio else None

    await crop_to_vertical(src)

    assert src.is_file()
    assert src.read_bytes() != original_bytes
    after = _probe(src)
    video = next(stream for stream in after if stream["codec_type"] == "video")
    assert video["height"] == 720
    assert abs(video["width"] - video["height"] * 9 / 16) <= 1
    audio = [stream for stream in after if stream["codec_type"] == "audio"]
    if with_audio:
        assert len(audio) == 1
        original_audio = next(stream for stream in before if stream["codec_type"] == "audio")
        for field in ("codec_name", "sample_rate", "channels"):
            assert audio[0][field] == original_audio[field]
        assert audio_before
        assert _audio_packets(src) == audio_before
    else:
        assert audio == []
    assert not list(tmp_path.glob("*.tmp.mp4"))


@requires_ffmpeg
async def test_crop_to_vertical_failure_preserves_original_and_removes_temp(tmp_path):
    src = tmp_path / "garbage.mp4"
    original_bytes = b"not a video\x00\xff"
    src.write_bytes(original_bytes)
    # Seed a partial output: even if ffmpeg fails before writing, it must go away.
    src.with_suffix(".tmp.mp4").write_bytes(b"partial output")

    with pytest.raises(RuntimeError, match="^ffmpeg crop failed"):
        await crop_to_vertical(src)

    assert src.read_bytes() == original_bytes
    assert not list(tmp_path.glob("*.tmp.mp4"))


@pytest.mark.parametrize(
    ("text", "max_len", "expected"),
    [
        ("", 40, "untitled"),
        ("  \t\n", 40, "untitled"),
        ("!?---___...", 40, "untitled"),
        ("  Hello, WORLD!  ", 40, "hello_world"),
        ("café 東京 clip", 40, "caf_clip"),
        ("東京", 40, "untitled"),
        ("a" * 50, 40, "a" * 40),
        ("long prompt", 4, "long"),
        ("hello world", 6, "hello"),
        ("__hello world__", 6, "hello"),
    ],
)
def test_slugify(text, max_len, expected):
    result = slugify(text, max_len=max_len)

    assert result == expected
    assert len(result) <= max_len
    assert not result.startswith("_")
    assert not result.endswith("_")
