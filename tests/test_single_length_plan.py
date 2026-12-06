"""A page with one legal cut length still gets a full multi-clip plan.

bambisrevenge11 (pov-night-core, clip speed 0.6) has exactly one legal source
length: 5 s (a 5.5 s window would play back at 9.17 s, over the 9 s cap). The
planner's variety rule skips a window that repeats its master's last cut
length, and takes one only as a plan's first cut. With one legal length every
window on an already-cut master repeats it, so every plan stopped at one clip
and every refill job made a single clip (12-05/12-06: quantity 1 against a
30-clip deficit). With no other length to choose, repeating it is not a lapse
in variety, so the plan must fill up to the quantity asked.
"""

from dataclasses import replace

import pytest

from services.control_plane_sources import (
    CutUse,
    plan_source_cuts,
    resolve_source_recipe,
    source_cut_durations,
)
from tests.test_control_plane_source_execution import (  # noqa: F401 (fixture)
    offline_shipstream_manifest,
    publication,
)
from tests.source_dna_fixture import isolate_source_dna_registry

PAGE_MASTER_AUTHORITY = "ShipStream source-manifest.v1 exact page master"


@pytest.fixture(autouse=True)
def _isolated_source_dna(monkeypatch, tmp_path):
    isolate_source_dna_registry(monkeypatch, tmp_path)


def _recipe(clip_speed, duration_ms=600_000):
    recipe = resolve_source_recipe(
        publication(clip_speed=clip_speed, cut_duration_ms=5_000, source_start_ms=0)
    )
    assert recipe is not None
    original = recipe.masters[0]
    master = replace(
        original, duration_ms=duration_ms, source_offset_ms=0,
        provenance={**original.provenance, "authority": PAGE_MASTER_AUTHORITY},
    )
    return replace(recipe, masters=(master,)), master


def _cut_once(master):
    served = {f"{master.sha256}:0:5000"}
    return served, {f"{master.sha256}:0:5000": CutUse(100.0, 0)}


def test_one_legal_length_fills_the_whole_plan():
    recipe, master = _recipe(0.6)
    assert source_cut_durations(recipe) == (5_000,)
    served, history = _cut_once(master)

    plan = plan_source_cuts(recipe, 10, served, seed="one-length", history=history)

    assert len(plan) == 10, f"one legal length must not cap the plan at one clip: {len(plan)}"
    assert all(cut.duration_ms == 5_000 for cut in plan)
    spans = sorted((cut.start_ms, cut.start_ms + cut.duration_ms) for cut in plan)
    assert spans[0][0] >= 5_000, "the already-cut window 0..5 s is never re-cut"
    assert all(a_end <= b_start for (_, a_end), (b_start, _) in zip(spans, spans[1:])), (
        "no two cuts in one plan overlap"
    )


def test_one_legal_length_first_cut_on_a_fresh_master_still_fills():
    recipe, _ = _recipe(0.6)
    plan = plan_source_cuts(recipe, 10, set(), seed="one-length-fresh", history={})
    assert len(plan) == 10


def test_many_legal_lengths_still_avoid_repeating_the_last_length():
    # The variety rule is unchanged where there is a choice: at speed 1.0 the
    # nine lengths 5..9 s are legal, and no cut repeats the length before it.
    recipe, master = _recipe(1.0)
    assert len(source_cut_durations(recipe)) > 1
    served, history = _cut_once(master)

    plan = plan_source_cuts(recipe, 10, served, seed="many-lengths", history=history)

    assert len(plan) == 10
    lengths = [5_000] + [cut.duration_ms for cut in plan]
    assert all(a != b for a, b in zip(lengths, lengths[1:])), lengths
