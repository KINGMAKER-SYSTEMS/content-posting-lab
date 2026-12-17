"""NOTION_SYNC_INTERVAL must never break importing the sound-library refresh (#616).

app.py imports services.sound_sync inside the Starlette lifespan, so one
malformed deployment value (``15m``, or a variable left blank) used to raise
ValueError there, abort startup and restart-loop the whole Lab.
"""
from __future__ import annotations

import importlib
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from services import sound_sync

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INTERVAL = 900
MIN_INTERVAL = 1


@pytest.fixture
def reload_with(monkeypatch):
    """Set NOTION_SYNC_INTERVAL to ``value`` (None = unset) and reload the module."""
    original = os.environ.get("NOTION_SYNC_INTERVAL")

    def _reload(value):
        if value is None:
            monkeypatch.delenv("NOTION_SYNC_INTERVAL", raising=False)
        else:
            monkeypatch.setenv("NOTION_SYNC_INTERVAL", value)
        return importlib.reload(sound_sync)

    yield _reload

    # Leave the module as the rest of this session found it.
    if original is None:
        monkeypatch.delenv("NOTION_SYNC_INTERVAL", raising=False)
    else:
        monkeypatch.setenv("NOTION_SYNC_INTERVAL", original)
    importlib.reload(sound_sync)


def interval_warnings(caplog):
    return [r for r in caplog.records if "NOTION_SYNC_INTERVAL" in r.getMessage()]


@pytest.mark.parametrize("value", ["15m", "900 s", "abc", "1.5", "", "   "])
def test_malformed_or_blank_value_keeps_default_with_one_warning(reload_with, caplog, value):
    with caplog.at_level(logging.WARNING, logger="services.sound_sync"):
        module = reload_with(value)
    assert module.NOTION_SYNC_INTERVAL == DEFAULT_INTERVAL
    assert len(interval_warnings(caplog)) == 1


@pytest.mark.parametrize("value", ["0", "-60", "-1"])
def test_non_positive_value_is_clamped_to_positive_minimum(reload_with, caplog, value):
    with caplog.at_level(logging.WARNING, logger="services.sound_sync"):
        module = reload_with(value)
    assert module.NOTION_SYNC_INTERVAL == MIN_INTERVAL
    assert len(interval_warnings(caplog)) == 1


@pytest.mark.parametrize("value,expected", [("900", 900), (" 3600 ", 3600), ("+120", 120), ("1", 1)])
def test_valid_value_is_used_without_warning(reload_with, caplog, value, expected):
    with caplog.at_level(logging.WARNING, logger="services.sound_sync"):
        module = reload_with(value)
    assert module.NOTION_SYNC_INTERVAL == expected
    assert not interval_warnings(caplog)


def test_unset_keeps_default_without_warning(reload_with, caplog):
    with caplog.at_level(logging.WARNING, logger="services.sound_sync"):
        module = reload_with(None)
    assert module.NOTION_SYNC_INTERVAL == DEFAULT_INTERVAL
    assert not interval_warnings(caplog)


def test_malformed_value_does_not_break_a_fresh_import():
    """`NOTION_SYNC_INTERVAL=15m python -c 'import services.sound_sync'` exits 0."""
    proc = subprocess.run(
        [sys.executable, "-c", "import services.sound_sync"],
        cwd=REPO_ROOT,
        env={**os.environ, "NOTION_SYNC_INTERVAL": "15m"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
