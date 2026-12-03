"""A page that keeps falling back from the remix to a plain cut is alarmed once."""
import logging

import pytest

from routers import control_plane as cp


def _reset() -> None:
    cp._fallback_streak.clear()
    cp._fallback_alerted.clear()


@pytest.fixture(autouse=True)
def _clear_fallback_alarm():
    """The alarm is process-global. Do not leave a streak for a later test."""
    _reset()
    yield
    _reset()


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("scrambler_fallback_plain")]


def _alerts(caplog):
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("ALERT scrambler-fallback")]


def test_one_fallback_is_a_warning_and_a_repeat_alarms_once(caplog):
    _reset()
    caplog.set_level(logging.WARNING, logger="control_plane")
    cp.note_scrambler_fallback("acct:page", "job-1", "scrambler_unavailable: feed")
    assert _alerts(caplog) == []
    assert _warnings(caplog) == [
        "scrambler_fallback_plain page=acct:page job=job-1 reason=scrambler_unavailable: feed"
    ]
    cp.note_scrambler_fallback("acct:page", "job-2", "scrambler_unavailable: feed")
    cp.note_scrambler_fallback("acct:page", "job-3", "scrambler_unavailable: feed")
    assert _alerts(caplog) == [
        "ALERT scrambler-fallback page=acct:page job=job-2 reason=scrambler_unavailable: feed"
    ]
    assert len(_warnings(caplog)) == 3
    # Another page has its own episode.
    cp.note_scrambler_fallback("acct:other", "job-9", "scrambler_unavailable: feed")
    assert len(_alerts(caplog)) == 1


def test_a_successful_remix_ends_the_fallback_episode(caplog):
    _reset()
    caplog.set_level(logging.WARNING, logger="control_plane")
    cp.note_scrambler_fallback("acct:page", "job-1", "scrambler_unavailable: feed")
    cp.note_scrambler_fallback("acct:page", "job-2", "scrambler_unavailable: feed")
    assert len(_alerts(caplog)) == 1
    cp.note_scrambler_remix_succeeded("acct:page")
    cp.note_scrambler_fallback("acct:page", "job-3", "scrambler_unavailable: feed")
    assert len(_alerts(caplog)) == 1
    cp.note_scrambler_fallback("acct:page", "job-4", "scrambler_unavailable: feed")
    assert len(_alerts(caplog)) == 2
    assert _alerts(caplog)[-1].endswith("job=job-4 reason=scrambler_unavailable: feed")


def test_history_capacity_fallback_alarms_on_the_first_job(caplog):
    _reset()
    caplog.set_level(logging.WARNING, logger="control_plane")
    reason = "scrambler_unavailable: scrambler_history_page_rows_exceeded"
    cp.note_scrambler_fallback("acct:page", "job-1", reason)
    cp.note_scrambler_fallback("acct:page", "job-2", reason)
    assert _alerts(caplog) == [
        f"ALERT scrambler-fallback page=acct:page job=job-1 reason={reason}"
    ]
    cp.note_scrambler_remix_succeeded("acct:page")
    cp.note_scrambler_fallback(
        "acct:page", "job-3", "scrambler_unavailable: scrambler_history_capacity_exceeded",
    )
    assert len(_alerts(caplog)) == 2
    assert "scrambler_history_capacity_exceeded" in _alerts(caplog)[-1]
