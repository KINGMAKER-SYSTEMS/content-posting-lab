"""Scrambler darker-grade gating and darker-only delta bounds (issue #718)."""

from __future__ import annotations

import math

import pytest

from services import scrambler as core

# Weights that strongly favour the grade treatment, so a leaked grade draw
# would show up on almost every seed.
GRADE_HEAVY = {"none": 1, "split_swap": 1, "camera": 1, "grade": 100}
SEEDS = [f"issue-718-seed-{i}\0page-718\0job-718" for i in range(400)]


@pytest.mark.parametrize(
    "brightness, expected",
    [
        (0.0, True),
        (0.5, True),
        (0.8, True),  # the ceiling itself is allowed
        (0.8000001, False),
        (0.81, False),
        (1.0, False),
        ("0.5", True),
        ("0.9", False),
        (None, False),  # TypeError branch
        ("bright", False),  # ValueError branch
        (float("nan"), False),  # NaN <= ceiling is False
    ],
)
def test_grade_allowed_for_look_gates_at_ceiling(brightness, expected):
    assert core.grade_allowed_for_look(brightness) is expected


def test_grade_ceiling_constant_is_point_eight():
    assert core.GRADE_BRIGHTNESS_CEILING == 0.8


@pytest.mark.parametrize("seed", SEEDS)
def test_candidate_never_draws_grade_when_grade_disallowed(seed):
    draw = core._candidate(
        seed,
        previous=None,
        reverse_eligible=False,
        grade_allowed=False,
        fast_share=0.0,
        weights=GRADE_HEAVY,
    )
    assert draw is not None
    assert draw.treatment != "grade"
    assert draw.grade_brightness_delta == 0.0


@pytest.mark.parametrize("seed", SEEDS)
def test_candidate_grade_delta_bounded_when_grade_allowed(seed):
    draw = core._candidate(
        seed,
        previous=None,
        reverse_eligible=False,
        grade_allowed=True,
        fast_share=0.0,
        weights=GRADE_HEAVY,
    )
    assert draw is not None
    if draw.treatment == "grade":
        _assert_on_grade_grid(draw.grade_brightness_delta)
    else:
        assert draw.grade_brightness_delta == 0.0


def test_grade_heavy_weights_actually_produce_grade_when_allowed():
    # Guards the two tests above against passing vacuously.
    treatments = {
        core._candidate(
            seed, previous=None, reverse_eligible=False,
            grade_allowed=True, fast_share=0.0, weights=GRADE_HEAVY,
        ).treatment
        for seed in SEEDS
    }
    assert "grade" in treatments


def test_walk_exhaustive_never_draws_grade_when_grade_disallowed():
    for reverse_eligible in (False, True):
        draw = core._walk_exhaustive(
            None,
            reverse_eligible=reverse_eligible,
            grade_allowed=False,
            weights=GRADE_HEAVY,
            used_combos=frozenset(),
            used_offset_combos=frozenset(),
        )
        assert draw is not None
        assert draw.treatment != "grade"
        assert draw.grade_brightness_delta == 0.0


def test_walk_exhaustive_grade_first_when_allowed_and_bounded():
    draw = core._walk_exhaustive(
        None,
        reverse_eligible=False,
        grade_allowed=True,
        weights=GRADE_HEAVY,
        used_combos=frozenset(),
        used_offset_combos=frozenset(),
    )
    assert draw is not None
    assert draw.treatment == "grade"
    _assert_on_grade_grid(draw.grade_brightness_delta)


@pytest.mark.parametrize("seed", SEEDS)
def test_grade_delta_stays_in_range_on_thousandth_grid(seed):
    _assert_on_grade_grid(core._grade_delta(seed))


def test_grade_delta_is_deterministic_per_seed():
    for seed in SEEDS[:50]:
        assert core._grade_delta(seed) == core._grade_delta(seed)


def test_grade_delta_reaches_both_ends_of_the_range():
    values = [core._grade_delta(seed) for seed in SEEDS]
    assert min(values) < core.GRADE_DELTA_MIN + 0.01
    assert max(values) > core.GRADE_DELTA_MAX - 0.01


def _assert_on_grade_grid(delta: float) -> None:
    assert core.GRADE_DELTA_MIN <= delta <= core.GRADE_DELTA_MAX
    thousandths = delta * 1000
    assert math.isclose(thousandths, round(thousandths), abs_tol=1e-9)
