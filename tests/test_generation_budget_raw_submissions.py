"""Raw generation calls create new predictions, even for identical inputs."""

import asyncio

import pytest

from providers import replicate
from services import generation_budget


@pytest.mark.parametrize("emergency_stop", [False, True])
def test_repeated_lama_input_cannot_bypass_budget(monkeypatch, tmp_path, emergency_stop):
    store = tmp_path / "jobs.json"
    monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", "0.81")
    monkeypatch.setattr(generation_budget, "jobs_store_path", lambda: store)
    monkeypatch.setitem(replicate.API_KEYS, "replicate", "fixture-token")
    monkeypatch.setattr(replicate, "_generate_text_mask", lambda _: "fixture-mask")
    posts = []

    class Response:
        status_code = 201

        def json(self):
            return {"id": f"prediction-{len(posts)}"}

    class Client:
        async def post(self, *args, **kwargs):
            posts.append(kwargs["json"])
            return Response()

    async def poll(*args, **kwargs):
        return "https://fixture.example/output.png"

    monkeypatch.setattr(replicate, "_poll_prediction", poll)
    image = "data:image/png;base64,same-image"
    asyncio.run(replicate.remove_text(image, Client()))
    if emergency_stop:
        monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", "0")
    else:
        asyncio.run(replicate.remove_text(image, Client()))
    with pytest.raises(RuntimeError, match="generation_daily_budget_reached"):
        asyncio.run(replicate.remove_text(image, Client()))
    expected_posts = 1 if emergency_stop else 2
    assert len(posts) == expected_posts
    assert generation_budget.spent_usd_at(store) == expected_posts * 0.405


def test_lama_refuses_before_post_at_prior_underestimate(monkeypatch, tmp_path):
    monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", "0.02")
    monkeypatch.setattr(generation_budget, "jobs_store_path", lambda: tmp_path / "jobs.json")
    monkeypatch.setitem(replicate.API_KEYS, "replicate", "fixture-token")
    monkeypatch.setattr(replicate, "_generate_text_mask", lambda _: "fixture-mask")
    posts = []

    class Client:
        async def post(self, *args, **kwargs):
            posts.append(kwargs)
            raise AssertionError("a refused paid request must never be sent")

    with pytest.raises(RuntimeError, match="generation_daily_budget_reached"):
        asyncio.run(replicate.remove_text("data:image/png;base64,fixture", Client()))
    assert posts == []
    assert generation_budget.spent_usd_at(generation_budget.jobs_store_path()) == 0
