"""A wide boat clip in the library is uploaded as five posted slices, not one center crop.

save_library.py keeps the landscape master for boat-lake. The clipper's landscape
path would keep only the middle 9:16. candidates() has to slow that master and
cut the dual-plus-triptych set before anything is selected for upload.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "send_to_lab_boat_slices", ROOT / "tools" / "blockout" / "send_to_lab.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _clip(path: Path, size: str, gradient: bool = False) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is required")
    path.parent.mkdir(parents=True, exist_ok=True)
    source = f"color=c=black:s={size}:r=24:d=0.2,format=rgb24"
    if gradient:
        # Each posted window sits on a different part of the ramp, so the five
        # slices cannot collapse to one picture.
        source += ",geq=r='X*255/320':g='(320-X)*255/320':b=0"
    source += ",format=yuv420p"
    subprocess.run([
        "ffmpeg", "-nostdin", "-y", "-v", "error",
        "-f", "lavfi", "-i", source,
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path),
    ], check=True)


def _size(path: Path) -> tuple[int, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True).stdout.strip()
    width, height = out.split(",")[:2]
    return int(width), int(height)


def test_library_boat_selection_prefers_recorded_slices_and_skips_failures(monkeypatch, tmp_path):
    sender = _load()
    lib = tmp_path / "library"
    lib.mkdir()
    (lib / "manifest.json").write_text(json.dumps([
        {"format": "boat-lake", "scene": "harbor", "file": "boat-lake/wide.mp4",
         "slices": [f"boat-lake/slices/slice{i}.mp4" for i in range(5)]},
        {"format": "boat-lake", "scene": "dark", "file": "boat-lake/dark.mp4",
         "failed_checks": ["brightness"]},
        {"format": "boat-lake", "scene": "ready", "file": "boat-lake/delivered/ready/piece_0.mp4",
         "delivered": True, "approved": True, "failed_checks": [], "slice_faults": []},
        {"format": "pov-seasonal", "scene": "lane", "file": "pov-seasonal/kept.mp4"},
    ]))
    monkeypatch.setattr(sender, "LIBRARY", lib)
    monkeypatch.setattr(sender, "prepare_posted_slices", lambda path: pytest.fail(f"prepared {path}"))

    boat = [str(path.relative_to(lib)) for path in sender.candidates("boat-lake", [])]
    portrait = [path.name for path in sender.candidates("pov-seasonal", [])]
    assert boat == [f"boat-lake/slices/slice{i}.mp4" for i in range(5)] + [
        "boat-lake/delivered/ready/piece_0.mp4"]
    assert "wide.mp4" not in boat
    assert "dark.mp4" not in boat
    assert portrait == ["kept.mp4"]


def test_wide_boat_master_is_cut_into_five_posted_slices(monkeypatch, tmp_path):
    sender = _load()
    lib = tmp_path / "library"
    master = lib / "boat-lake" / "harbor-night__b8.mp4"
    _clip(master, "320x180", gradient=True)
    portrait = lib / "boat-lake" / "walk.mp4"
    _clip(portrait, "180x320")
    (lib / "manifest.json").write_text(json.dumps([
        {"format": "boat-lake", "scene": "harbor-night", "file": "boat-lake/harbor-night__b8.mp4"},
        {"format": "boat-lake", "scene": "walk", "file": "boat-lake/walk.mp4"},
    ]))
    tools = str(ROOT / "tools")
    sys.path.insert(0, tools)
    import recipe_lab as rl

    slowed: list[float] = []

    def fake_slow(src, dest, factor=2.0):
        slowed.append(factor)
        shutil.copy2(src, dest)

    monkeypatch.setattr(rl, "slow_motion", fake_slow)
    monkeypatch.setattr(sender, "LIBRARY", lib)

    first = sender.candidates("boat-lake", [])
    second = sender.candidates("boat-lake", [])
    names = [path.name for path in first]
    assert names == [f"harbor-night__b8.slice{i}.mp4" for i in range(5)] + ["walk.mp4"]
    assert [path.name for path in second] == names
    assert slowed == [2.0]                         # the portrait is not slowed; the wide cut is reused
    assert master not in first
    slices = first[:5]
    assert {_size(path) for path in slices} == {(100, 180)}
    assert len({path.read_bytes() for path in slices}) == 5
