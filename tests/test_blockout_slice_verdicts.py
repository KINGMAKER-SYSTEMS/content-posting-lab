"""Wide-clip slice verdicts come from the scored frames, and a failed slice is not sent.

score() already judges each posted slice when the format spec enables crops.
That covers landscape trucks and wide boat or harbor clips. Replacing that with
a still-frame pass at frame zero dropped badges that appear later, and the
library manifest then marked every delivered piece approved. Those pieces must
stay out of the Lab.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _score_lane():
    return _load("score_lane_slice_verdicts", ROOT / "tools" / "blockout" / "score_lane.py")


def _touch(path: Path) -> None:
    path.write_bytes(b"clip")
    old = time.time() - 120
    os.utime(path, (old, old))


def test_wide_truck_slice_faults_follow_the_scored_crops(monkeypatch, tmp_path):
    mod = _score_lane()
    clip = tmp_path / "gas-night-h3-draft.mp4"
    _touch(clip)
    monkeypatch.setattr(mod, "shape", lambda path: (1920, 1088, 48))
    monkeypatch.setattr(mod, "motion", lambda path: [0.2, 0.2, 0.2, 0.2])

    def score(path, spec):
        return {
            "frames": 48,
            "crops": [
                {"x": 0, "faults": []},
                {"x": 400, "faults": ["no_emblem", "truck_in_view"]},
                {"x": 800, "faults": ["lights_off"]},
                {"x": 1100, "faults": ["no_emblem"]},
            ],
        }, {"no_lettering": True, "brightness": True}

    monkeypatch.setattr(mod.rl, "score", score)
    row = mod.score_one(clip)
    assert row["failed_checks"] == []
    assert row["slice_faults"] == ["no_emblem"]
    assert mod.checks_clear(row) is False


def test_unjudged_or_portrait_clips_do_not_invent_a_slice_pass(monkeypatch, tmp_path):
    mod = _score_lane()
    monkeypatch.setattr(mod, "motion", lambda path: [0.1, 0.1, 0.1, 0.1])

    wide = tmp_path / "gas-night-h3-miss.mp4"
    _touch(wide)
    monkeypatch.setattr(mod, "shape", lambda path: (1920, 1088, 24))

    def explode(path, spec):
        raise RuntimeError("vision judge omitted required booleans: image_broken")

    monkeypatch.setattr(mod.rl, "score", explode)
    missed = mod.score_one(wide)
    assert missed["failed_checks"] is None
    assert missed["slice_faults"] is None
    assert mod.checks_clear(missed) is False

    def no_crops(path, spec):
        return {"frames": 24}, {"brightness": True}

    monkeypatch.setattr(mod.rl, "score", no_crops)
    unsliced = mod.score_one(wide)
    assert unsliced["failed_checks"] == []
    assert unsliced["slice_faults"] is None
    assert mod.checks_clear(unsliced) is False

    tall = tmp_path / "gas-night-h3-tall.mp4"
    _touch(tall)
    monkeypatch.setattr(mod, "shape", lambda path: (768, 1344, 24))
    portrait = mod.score_one(tall)
    assert portrait["format"] == "truck"
    assert "slice_faults" not in portrait
    assert mod.checks_clear(portrait) is True


def test_a_failed_christmas_read_is_unjudged_and_does_not_deliver(monkeypatch, tmp_path):
    mod = _score_lane()
    clip = tmp_path / "xmas-truck-h3-draft.mp4"
    _touch(clip)
    monkeypatch.setattr(mod, "shape", lambda path: (1920, 1088, 48))
    monkeypatch.setattr(mod, "motion", lambda path: [0.2, 0.2, 0.2, 0.2])
    calls = {"n": 0}

    def score(path, spec):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"frames": 48, "crops": [{"x": 0, "faults": []}]}, {"brightness": True, "no_emblem": True}
        raise TimeoutError("vision judge timed out")

    monkeypatch.setattr(mod.rl, "score", score)
    row = mod.score_one(clip)
    assert row["format"] == "truck-xmas"
    assert row["failed_checks"] is None
    assert "timed out" in row["error"]
    assert mod.checks_clear(row) is False

    calls["n"] = 0

    def judged(path, spec):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"frames": 48}, {"brightness": True}
        return {"frames": 48}, {"christmas_lights": False, "no_people": False, "upright": True}

    monkeypatch.setattr(mod.rl, "score", judged)
    faulted = mod.score_one(clip)
    assert faulted["failed_checks"] == ["christmas:christmas_lights"]
    assert "error" not in faulted
    assert mod.checks_clear(faulted) is False

    calls["n"] = 0

    def clean(path, spec):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "frames": 48,
                "crops": [{"x": 0, "faults": []}, {"x": 400, "faults": ["truck_in_view"]}],
            }, {"brightness": True}
        return {"frames": 48}, {"christmas_lights": True, "no_people": False, "upright": True}

    monkeypatch.setattr(mod.rl, "score", clean)
    passed = mod.score_one(clip)
    assert passed["failed_checks"] == []
    assert passed["slice_faults"] == []
    assert mod.checks_clear(passed) is True


def test_wide_truck_xmas_keeps_a_crop_fault_when_the_whole_frame_passes(monkeypatch, tmp_path):
    mod = _score_lane()
    clip = tmp_path / "xmas-truck-h3-badge.mp4"
    _touch(clip)
    monkeypatch.setattr(mod, "shape", lambda path: (1920, 1088, 48))
    monkeypatch.setattr(mod, "motion", lambda path: [0.2, 0.2, 0.2, 0.2])
    calls = {"n": 0}

    def score(path, spec):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "frames": 48,
                "crops": [
                    {"x": 0, "faults": []},
                    {"x": 400, "faults": ["no_emblem", "truck_in_view"]},
                    {"x": 800, "faults": ["no_lettering"]},
                    {"x": 1100, "faults": ["lights_off"]},
                ],
            }, {"brightness": True, "no_emblem": True, "no_lettering": True}
        return {"frames": 48}, {"christmas_lights": True, "no_people": False, "upright": True}

    monkeypatch.setattr(mod.rl, "score", score)
    row = mod.score_one(clip)
    assert row["format"] == "truck-xmas"
    assert row["failed_checks"] == []
    assert row["slice_faults"] == ["no_emblem", "no_lettering"]
    assert mod.checks_clear(row) is False


def test_wide_boat_keeps_a_crop_fault_when_the_whole_frame_passes(monkeypatch, tmp_path):
    mod = _score_lane()
    monkeypatch.setattr(mod, "motion", lambda path: [0.3, 0.3, 0.3, 0.3])
    seen = {}

    def score(path, spec):
        seen["crops"] = spec.get("crops")
        return {
            "frames": 48,
            "crops": [
                {"x": 0, "faults": []},
                {"x": 400, "faults": ["no_people"]},
                {"x": 800, "faults": ["no_text_or_logos"]},
                {"x": 1100, "faults": ["truck_in_view"]},
                {"x": 1400, "faults": []},
            ],
        }, {"no_people": True, "no_text_or_logos": True, "on_water": True, "no_overlays": True}

    monkeypatch.setattr(mod.rl, "score", score)
    clip = tmp_path / "harbor-ny-opening.mp4"
    _touch(clip)
    monkeypatch.setattr(mod, "shape", lambda path: (1920, 1088, 48))
    row = mod.score_one(clip)
    assert seen["crops"] == "both"
    assert row["format"] == "boat"
    assert row["failed_checks"] == []
    assert row["slice_faults"] == ["no_people", "no_text_or_logos"]
    assert mod.checks_clear(row) is False

    def clean(path, spec):
        return {"frames": 48, "crops": [{"x": 0, "faults": []}, {"x": 400, "faults": []}]}, {
            "no_people": True, "no_text_or_logos": True, "on_water": True, "no_overlays": True,
        }

    monkeypatch.setattr(mod.rl, "score", clean)
    passed = mod.score_one(clip)
    assert passed["slice_faults"] == []
    assert mod.checks_clear(passed) is True

    def no_crops(path, spec):
        return {"frames": 48}, {"on_water": True}

    monkeypatch.setattr(mod.rl, "score", no_crops)
    unsliced = mod.score_one(clip)
    assert unsliced["failed_checks"] == []
    assert unsliced["slice_faults"] is None
    assert mod.checks_clear(unsliced) is False

    tall = tmp_path / "harbor-night-tall.mp4"
    _touch(tall)
    monkeypatch.setattr(mod, "shape", lambda path: (1080, 1920, 48))
    monkeypatch.setattr(mod.rl, "score", score)
    portrait = mod.score_one(tall)
    assert portrait["format"] == "boat"
    assert portrait["failed_checks"] == []
    assert "slice_faults" not in portrait
    assert mod.checks_clear(portrait) is True


def test_deliver_skips_a_slice_failure_and_an_unjudged_slice(monkeypatch, tmp_path):
    mod = _score_lane()
    source = tmp_path / "in"
    source.mkdir()
    names = {
        "gas-night-h3-badge.mp4": {"format": "truck", "failed_checks": [], "slice_faults": ["no_emblem"]},
        "gas-night-h3-clean.mp4": {"format": "truck", "failed_checks": [], "slice_faults": []},
        "gas-night-h3-open.mp4": {"format": "truck", "failed_checks": [], "slice_faults": None},
        "village-h3-walk.mp4": {"format": "christmas", "failed_checks": []},
    }
    for name in names:
        _touch(source / name)
    monkeypatch.setattr(mod, "SOURCE", source)
    monkeypatch.setattr(mod, "SCORES", tmp_path / "scores.jsonl")

    def score_one(path):
        row = {"clip": path.name, "size": "1920x1088", "frames": 48, "motion_by_quarter": [0.2, 0.2, 0.2, 0.2]}
        row.update(names[path.name])
        return row

    sent = []
    monkeypatch.setattr(mod, "score_one", score_one)
    monkeypatch.setattr(mod.deliver, "deliver", lambda path, *args, **kwargs: sent.append(path.name) or {"pieces": ["x/piece_0.mp4"]})
    monkeypatch.setattr(sys, "argv", ["score_lane.py", "--deliver"])
    mod.main()
    assert set(sent) == {"gas-night-h3-clean.mp4", "village-h3-walk.mp4"}


def test_library_keeps_slice_faults_and_send_refuses_those_pieces(monkeypatch, tmp_path):
    library = _load("save_library_slice_verdicts", ROOT / "tools" / "blockout" / "save_library.py")
    sender = _load("send_to_lab_slice_verdicts", ROOT / "tools" / "blockout" / "send_to_lab.py")
    trucks = tmp_path / "trucks"
    (trucks / "post-hd").mkdir(parents=True)
    (trucks / "results.jsonl").write_text("")
    (trucks / "post-hd" / "manifest.json").write_text("[]")
    lib = tmp_path / "library"
    lib.mkdir()
    rows = [
        {"format": "truck-scenic", "scene": "lakeside", "take": "t1", "lane": "ec", "source": "/src/badge.mp4",
         "approved": True, "pieces": ["truck-scenic/delivered/lakeside__t1/piece_0.mp4"],
         "failed_checks": [], "slice_faults": ["no_emblem"], "motion_by_quarter": [0.2, 0.2, 0.2, 0.2]},
        {"format": "truck-scenic", "scene": "lakeside", "take": "t2", "lane": "ec", "source": "/src/clean.mp4",
         "approved": True, "pieces": ["truck-scenic/delivered/lakeside__t2/piece_0.mp4"],
         "failed_checks": [], "slice_faults": [], "motion_by_quarter": [0.2, 0.2, 0.2, 0.2]},
        {"format": "pov-seasonal", "scene": "xmas-lane", "take": "t1", "lane": "ec", "source": "/src/walk.mp4",
         "approved": True, "pieces": ["pov-seasonal/delivered/xmas-lane__t1/piece_0.mp4"],
         "failed_checks": [], "slice_faults": None, "motion_by_quarter": [0.4, 0.4, 0.4, 0.4]},
        {"format": "truck-scenic", "scene": "ridge", "take": "t1", "lane": "ec", "source": "/src/dark.mp4",
         "approved": True, "pieces": ["truck-scenic/delivered/ridge__t1/piece_0.mp4"],
         "failed_checks": ["brightness"], "slice_faults": [], "motion_by_quarter": [0.2, 0.2, 0.2, 0.2]},
    ]
    (lib / "delivered.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    monkeypatch.setattr(library, "TRUCKS", trucks)
    monkeypatch.setattr(library, "LIBRARY", lib)
    monkeypatch.setattr(library, "KEEP", {})
    library.main()

    manifest = json.loads((lib / "manifest.json").read_text())
    by_file = {entry["file"]: entry for entry in manifest}
    badge = by_file["truck-scenic/delivered/lakeside__t1/piece_0.mp4"]
    clean = by_file["truck-scenic/delivered/lakeside__t2/piece_0.mp4"]
    walk = by_file["pov-seasonal/delivered/xmas-lane__t1/piece_0.mp4"]
    assert badge["slice_faults"] == ["no_emblem"]
    assert badge["approved"] is False
    assert badge["failed_checks"] == []
    assert clean["slice_faults"] == [] and clean["approved"] is True
    assert walk["slice_faults"] is None and walk["approved"] is True
    page = (lib / "index.html").read_text()
    assert "slice faults: no_emblem" in page

    monkeypatch.setattr(sender, "LIBRARY", lib)
    truck_sent = [path.name for path in sender.candidates("truck-scenic", [])]
    portrait_sent = [path.name for path in sender.candidates("pov-seasonal", [])]
    assert truck_sent == ["piece_0.mp4"]
    assert Path(sender.candidates("truck-scenic", [])[0]).parent.name == "lakeside__t2"
    assert portrait_sent == ["piece_0.mp4"]
    assert "xmas-lane__t1" in str(sender.candidates("pov-seasonal", [])[0])


def test_kept_boat_master_with_slice_fault_is_skipped_before_preparation(monkeypatch, tmp_path):
    library = _load("save_library_boat_verdicts", ROOT / "tools" / "blockout" / "save_library.py")
    sender = _load("send_to_lab_boat_verdicts", ROOT / "tools" / "blockout" / "send_to_lab.py")
    (tmp_path / "post-hd").mkdir()
    (tmp_path / "post-hd" / "manifest.json").write_text("[]")
    bad = tmp_path / "harbor-night-rev__b8.mp4"
    clean = tmp_path / "harbor-dusk-rev__b7.mp4"
    _touch(bad)
    _touch(clean)
    rows = [
        {"video": bad.name, "checks": {"no_overlays": True}, "slices": [[], [], [], [], []]},
        {"video": clean.name, "checks": {"no_overlays": True}, "slices": [[], [], [], [], []]},
        {"video": bad.name, "checks": {"no_overlays": True}, "slices": [[], ["no_overlays"], [], [], []]},
    ]
    (tmp_path / "results.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    lib = tmp_path / "library"
    monkeypatch.setattr(library, "TRUCKS", tmp_path)
    monkeypatch.setattr(library, "LIBRARY", lib)
    monkeypatch.setattr(library, "KEEP", {
        "boat-lake": ("Boat", "", [("harbor-night", "b8", bad, ""), ("harbor-dusk", "b7", clean, "")]),
    })
    library.main()

    manifest = json.loads((lib / "manifest.json").read_text())
    assert manifest[0]["failed_checks"] == []
    assert manifest[0]["slice_faults"] == ["no_overlays"]
    assert manifest[1]["slice_faults"] == []
    assert "slice faults: no_overlays" in (lib / "index.html").read_text()

    monkeypatch.setattr(sender, "LIBRARY", lib)
    piece = lib / "boat-lake" / "harbor-dusk__b7.slice0.mp4"

    def prepare(path):
        assert path == lib / "boat-lake" / "harbor-dusk__b7.mp4"
        return [piece]

    monkeypatch.setattr(sender, "prepare_posted_slices", prepare)
    assert sender.candidates("boat-lake", []) == [piece]


def test_send_refuses_slice_faults_even_when_the_manifest_says_approved(monkeypatch, tmp_path):
    sender = _load("send_to_lab_slice_gate", ROOT / "tools" / "blockout" / "send_to_lab.py")
    lib = tmp_path / "library"
    lib.mkdir()
    (lib / "manifest.json").write_text(json.dumps([
        {"format": "truck-scenic", "scene": "lakeside", "file": "truck-scenic/delivered/bad/piece_0.mp4",
         "delivered": True, "approved": True, "failed_checks": [], "slice_faults": ["no_emblem"]},
        {"format": "truck-scenic", "scene": "lakeside", "file": "truck-scenic/delivered/ok/piece_0.mp4",
         "delivered": True, "approved": True, "failed_checks": [], "slice_faults": []},
    ]))
    monkeypatch.setattr(sender, "LIBRARY", lib)
    picked = sender.candidates("truck-scenic", [])
    assert [str(path.relative_to(lib)) for path in picked] == ["truck-scenic/delivered/ok/piece_0.mp4"]


def test_send_refuses_an_unjudged_delivery_even_when_approved(monkeypatch, tmp_path):
    sender = _load("send_to_lab_unjudged_gate", ROOT / "tools" / "blockout" / "send_to_lab.py")
    lib = tmp_path / "library"
    lib.mkdir()
    (lib / "manifest.json").write_text(json.dumps([
        {"format": "truck-scenic", "scene": "lakeside", "file": "truck-scenic/delivered/unknown/piece_0.mp4",
         "delivered": True, "approved": True, "failed_checks": None, "slice_faults": []},
        {"format": "truck-scenic", "scene": "lakeside", "file": "truck-scenic/delivered/missing/piece_0.mp4",
         "delivered": True, "approved": True, "slice_faults": []},
        {"format": "truck-scenic", "scene": "lakeside", "file": "truck-scenic/delivered/dark/piece_0.mp4",
         "delivered": True, "approved": True, "failed_checks": ["brightness"], "slice_faults": []},
        {"format": "truck-scenic", "scene": "lakeside", "file": "truck-scenic/delivered/ok/piece_0.mp4",
         "delivered": True, "approved": True, "failed_checks": [], "slice_faults": []},
        {"format": "pov-seasonal", "scene": "lane", "file": "pov-seasonal/kept.mp4", "failed_checks": None},
    ]))
    monkeypatch.setattr(sender, "LIBRARY", lib)
    truck = [str(path.relative_to(lib)) for path in sender.candidates("truck-scenic", [])]
    portrait = [str(path.relative_to(lib)) for path in sender.candidates("pov-seasonal", [])]
    assert truck == ["truck-scenic/delivered/ok/piece_0.mp4"]
    assert portrait == ["pov-seasonal/kept.mp4"]
