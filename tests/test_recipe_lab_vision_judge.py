"""The recipe-lab vision judge must not turn a partial answer into a clean verdict.

A response that omits a requested boolean used to count as False. Fault questions
then passed, and the clip could be scored clean. An incomplete answer now raises,
which is how a clip stays unjudged.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location(
        "recipe_lab_vision_under_test", ROOT / "tools" / "recipe_lab.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _complete(**overrides) -> str:
    answer = {
        "lettering_or_decals": False,
        "badge_or_emblem": False,
        "lights_lit": False,
        "people_visible": False,
        "image_broken": False,
        "truck_visible": True,
        "lamps_visible": True,
        "open_bed_pickup": True,
        "where": "",
    }
    answer.update(overrides)
    return json.dumps(answer)


class _Resp:
    def __init__(self, content: str):
        self._content = content

    def json(self):
        return {"message": {"content": self._content}}


@pytest.fixture
def lab(monkeypatch, tmp_path):
    mod = _load()
    monkeypatch.setattr(mod.subprocess, "run", lambda *args, **kwargs: type("R", (), {"stdout": b"frame"})())
    clip = tmp_path / "truck.mp4"
    clip.write_bytes(b"not-a-video")
    return mod, clip


def _ask(mod, clip, answers: list[str], **kwargs):
    pending = list(answers)

    def post(url, body):
        return _Resp(pending.pop(0))

    mod._judge_post = post
    cfg = dict(mod.TRUCK_VISION)
    cfg["frames_at"] = kwargs.pop("frames_at", [0.5])
    return mod.vision_facts(clip, kwargs.pop("frames", 12), cfg, **kwargs)


def test_partial_json_is_not_a_clean_verdict(lab):
    mod, clip = lab
    # The reported case: only the truck question is answered. Lettering, emblem,
    # people, lights and the broken-image check were never answered.
    with pytest.raises(RuntimeError):
        _ask(mod, clip, ['{"truck_visible": true}'])


def test_non_boolean_fault_is_not_a_clean_verdict(lab):
    mod, clip = lab
    content = _complete(image_broken=0, lettering_or_decals="false")
    with pytest.raises(RuntimeError):
        _ask(mod, clip, [content])


def test_complete_answer_keeps_a_real_fault_and_a_real_pass(lab):
    mod, clip = lab
    seen = _ask(mod, clip, [_complete(lettering_or_decals=True, where="tailgate")])
    assert seen["lettering_or_decals"] is True
    assert seen["badge_or_emblem"] is False
    assert seen["image_broken"] is False
    assert seen["truck_visible"] is True
    assert seen["lamps_visible"] is True
    assert seen["open_bed_pickup"] is True
    assert seen["where"] == "tailgate"


def test_fault_in_either_frame_counts_and_a_later_omission_does_not_pass(lab):
    mod, clip = lab
    first = _complete()
    second = _complete(badge_or_emblem=True)
    seen = _ask(mod, clip, [first, second], frames_at=[0.3, 0.9])
    assert seen["badge_or_emblem"] is True
    assert seen["lettering_or_decals"] is False

    pending_ok = _complete()
    pending_short = _complete()
    short = json.loads(pending_short)
    del short["image_broken"]
    with pytest.raises(RuntimeError):
        _ask(mod, clip, [pending_ok, json.dumps(short)], frames_at=[0.3, 0.9])


def test_a_posted_slice_does_not_require_whole_frame_questions(lab):
    mod, clip = lab
    crop_answer = json.dumps({
        "lettering_or_decals": False,
        "badge_or_emblem": False,
        "lights_lit": False,
        "people_visible": False,
        "image_broken": False,
        "truck_visible": True,
        "where": "",
    })
    seen = _ask(mod, clip, [crop_answer], crop=(120, 432))
    assert seen["truck_visible"] is True
    assert "lamps_visible" not in seen
    assert "open_bed_pickup" not in seen

    with pytest.raises(RuntimeError):
        _ask(mod, clip, ['{"truck_visible": true}'], crop=(120, 432))
