"""CONTENT_LAB_OCR_LONG_EDGE must never break importing visual admission (#617)."""
from __future__ import annotations

import importlib
import logging

import pytest

import services.visual_admission as visual_admission


@pytest.fixture
def reload_with(monkeypatch):
    def _reload(value):
        if value is None:
            monkeypatch.delenv("CONTENT_LAB_OCR_LONG_EDGE", raising=False)
        else:
            monkeypatch.setenv("CONTENT_LAB_OCR_LONG_EDGE", value)
        return importlib.reload(visual_admission)

    yield _reload
    monkeypatch.delenv("CONTENT_LAB_OCR_LONG_EDGE", raising=False)
    importlib.reload(visual_admission)


@pytest.mark.parametrize("value", ["720p", "abc", "9.5", "-960", "-1"])
def test_bad_value_falls_back_to_native_with_one_warning(reload_with, caplog, value):
    with caplog.at_level(logging.WARNING, logger="services.visual_admission"):
        module = reload_with(value)
    assert module.OCR_LONG_EDGE == 0
    warnings = [r for r in caplog.records if "CONTENT_LAB_OCR_LONG_EDGE" in r.getMessage()]
    assert len(warnings) == 1
    assert "using 0" in warnings[0].getMessage()


@pytest.mark.parametrize("value,expected", [("960", 960), (" 1280 ", 1280), ("0", 0)])
def test_valid_value_is_used(reload_with, caplog, value, expected):
    with caplog.at_level(logging.WARNING, logger="services.visual_admission"):
        module = reload_with(value)
    assert module.OCR_LONG_EDGE == expected
    assert not [r for r in caplog.records if "CONTENT_LAB_OCR_LONG_EDGE" in r.getMessage()]


@pytest.mark.parametrize("value", [None, "", "   "])
def test_unset_or_blank_is_native_without_warning(reload_with, caplog, value):
    with caplog.at_level(logging.WARNING, logger="services.visual_admission"):
        module = reload_with(value)
    assert module.OCR_LONG_EDGE == 0
    assert not [r for r in caplog.records if "CONTENT_LAB_OCR_LONG_EDGE" in r.getMessage()]
