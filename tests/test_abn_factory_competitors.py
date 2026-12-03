"""Cycle-level competitor refresh, with no network, publishing or production work."""
import asyncio
import threading
from unittest.mock import AsyncMock

import pytest

from services import abn_competitors as comp
from services import abn_factory as factory
from services.json_store import atomic_save


@pytest.mark.parametrize("cache_age", [None, 0, comp._CACHE_TTL + 1])
async def test_cycle_refreshes_off_thread_before_production_and_honors_ttl(
    monkeypatch, tmp_path, cache_age
):
    monkeypatch.setattr(comp, "INTEL_FILE", tmp_path / "intel.json")
    now = 100_000
    monkeypatch.setattr(comp.time, "time", lambda: now)
    if cache_age is not None:
        atomic_save(comp.INTEL_FILE, {
            "ts": now - cache_age,
            "videos": [{"channel": "cached", "title": "cached winner"}],
            "findings": comp.FINDINGS,
        })
    loop_thread = threading.get_ident()
    scraped = []

    def scrape(handle, n=8):
        assert threading.get_ident() != loop_thread
        scraped.append(handle)
        return [{"channel": handle, "title": "fresh winner"}]

    monkeypatch.setattr(comp, "_scrape_channel", scrape)
    expected_title = "cached winner" if cache_age == 0 else "fresh winner"
    produced = []

    async def produce(**kwargs):
        assert expected_title in comp.title_playbook()
        produced.append(True)
        return "episode"

    # Run two cycles; the second refresh must reuse the first cycle's fresh cache.
    await _run_cycles(monkeypatch, produce, cycles=2)
    assert len(produced) == 2
    assert scraped == ([] if cache_age == 0 else comp.COMPETITORS)


@pytest.mark.parametrize("fails", [False, True])
async def test_empty_or_failed_refresh_emits_event_and_still_produces(monkeypatch, fails):
    def refresh():
        if fails:
            raise OSError("cache unreadable")
        return {"videos": []}

    monkeypatch.setattr(comp, "refresh", refresh)
    produce = AsyncMock(return_value="episode")
    events = await _run_cycles(monkeypatch, produce)
    produce.assert_awaited_once()
    action = "competitor.error" if fails else "competitor.empty"
    assert any(e[0][:2] == ("research-agent", action) for e in events)


async def _run_cycles(monkeypatch, produce, cycles=1):
    events = []
    pause = asyncio.Event()
    pause.set()
    monkeypatch.setattr(factory, "_PAUSE", pause)
    monkeypatch.setattr(factory, "STATE", dict(factory.STATE))
    monkeypatch.setattr(factory.BUS, "emit", lambda *a, **k: events.append((a, k)))
    monkeypatch.setattr(factory.db, "list_videos", AsyncMock(return_value=[]))
    monkeypatch.setattr(factory, "_mem_episodes", lambda: 0)
    monkeypatch.setattr(factory, "produce_one_episode", produce)
    sleeps = 0

    async def sleep(delay):
        nonlocal sleeps
        assert delay == 15, "unexpected error/backoff path"
        sleeps += 1
        if sleeps == cycles:
            raise asyncio.CancelledError

    monkeypatch.setattr(factory.asyncio, "sleep", sleep)
    await factory.run_factory_loop()
    return events


def test_missing_cache_playbook_reads_never_refresh(monkeypatch, tmp_path):
    monkeypatch.setattr(comp, "INTEL_FILE", tmp_path / "missing.json")

    def forbidden(*args, **kwargs):
        pytest.fail("playbook reads must not refresh or scrape")

    monkeypatch.setattr(comp, "refresh", forbidden)
    monkeypatch.setattr(comp, "_scrape_channel", forbidden)
    assert comp.title_playbook() == ""
    assert comp.FINDINGS["hook_rule"] in comp.hook_playbook()
    assert comp.topic_signals() == []
