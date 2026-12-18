"""The Playwright profile-listing fallback must report the same answer on every call.

On the production image `playwright` is deliberately not installed. The first
`profile_listing_available()` answered False, but the cached flag made every
later call answer True, so `/api/health` reported the capability and a listing
request fell into the Playwright path with a bare import error instead of
`ProfileListingUnavailable`.
"""

import importlib.util

import pytest

import scraper.frame_extractor as frame_extractor


def _missing_playwright(monkeypatch, missing: bool) -> None:
    real_find_spec = importlib.util.find_spec

    def find_spec(name, *args, **kwargs):
        if missing and name in ("playwright", "playwright_stealth"):
            raise ModuleNotFoundError(f"No module named {name!r}")
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", find_spec)
    monkeypatch.setattr(frame_extractor, "_playwright_available", None)
    monkeypatch.setattr(frame_extractor, "_playwright_missing_error", None)


def test_profile_listing_available_stays_false_on_every_call(monkeypatch):
    _missing_playwright(monkeypatch, missing=True)

    assert frame_extractor.profile_listing_available() is False
    assert frame_extractor.profile_listing_available() is False
    assert frame_extractor.profile_listing_available() is False


def test_require_playwright_raises_every_time_without_playwright(monkeypatch):
    _missing_playwright(monkeypatch, missing=True)

    assert frame_extractor.profile_listing_available() is False
    with pytest.raises(frame_extractor.ProfileListingUnavailable):
        frame_extractor._require_playwright_for_profile_listing()
    with pytest.raises(frame_extractor.ProfileListingUnavailable):
        frame_extractor._require_playwright_for_profile_listing()
    # The clear message survives; the cached error is the real import failure.
    assert isinstance(frame_extractor._playwright_missing_error, ModuleNotFoundError)


def test_profile_listing_available_stays_true_when_installed(monkeypatch):
    _missing_playwright(monkeypatch, missing=False)

    assert frame_extractor.profile_listing_available() is True
    assert frame_extractor.profile_listing_available() is True
    frame_extractor._require_playwright_for_profile_listing()


@pytest.mark.asyncio
async def test_list_profile_videos_reports_unavailable_without_playwright(monkeypatch):
    _missing_playwright(monkeypatch, missing=True)

    class _FailedProcess:
        returncode = 1

        async def communicate(self):
            return b"", b"yt-dlp: unsupported url"

    async def _run(*cmd, **kwargs):
        return _FailedProcess()

    monkeypatch.setattr(frame_extractor, "_check_deps", lambda: None)
    monkeypatch.setattr(frame_extractor.asyncio, "create_subprocess_exec", _run)

    # An earlier health check must not flip the answer for this request.
    assert frame_extractor.profile_listing_available() is False
    with pytest.raises(frame_extractor.ProfileListingUnavailable):
        await frame_extractor.list_profile_videos("https://www.tiktok.com/@example")
