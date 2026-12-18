"""Regression tests for scraper.sentiment_analyzer.analyze_moods_batch alignment."""

import asyncio
import json
import types

import scraper.sentiment_analyzer as sa


def _fake_client(moods):
    payload = json.dumps({"moods": moods})

    async def create(**kwargs):
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=payload))]
        )

    return types.SimpleNamespace(
        chat=types.SimpleNamespace(
            completions=types.SimpleNamespace(create=create)
        )
    )


def test_analyze_moods_batch_aligns_with_original_positions(monkeypatch):
    monkeypatch.setattr(sa, "_client", _fake_client(["funny", "sad", "hype"]))

    captions = ["funny one", "", "sad one", "hype one"]
    moods = asyncio.run(sa.analyze_moods_batch(captions))

    assert moods == ["funny", "chill", "sad", "hype"]


def test_analyze_moods_batch_prompt_numbers_only_non_blank(monkeypatch):
    captured = {}

    async def create(**kwargs):
        captured["messages"] = kwargs["messages"]
        payload = json.dumps({"moods": ["love", "sad"]})
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=payload))]
        )

    client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
    )
    monkeypatch.setattr(sa, "_client", client)

    moods = asyncio.run(sa.analyze_moods_batch(["a", "   ", "b", "", "c"]))

    prompt = captured["messages"][1]["content"]
    assert '1. "a"' in prompt and '2. "b"' in prompt and '3. "c"' in prompt
    assert moods == ["love", "chill", "sad", "chill", "chill"]
