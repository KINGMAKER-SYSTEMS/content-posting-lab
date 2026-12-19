# Test analyze_mood retry, fenced JSON, and invalid-mood fallback

- time: 10:57
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/1034-69b258
- type: tests
- area: scraper/sentiment_analyzer.py

`analyze_mood` strips markdown code fences, refuses a tag outside
`MOOD_TAGS`, turns malformed JSON into `chill`, and retries a
`RateLimitError` before falling back, but every test in
`tests/test_burn_and_captions_api.py` stubbed `analyze_mood` at the pipeline
level, so none of those branches ran.

Four async tests now drive the function directly. They monkeypatch
`_get_client` with a fake client whose `chat.completions.create` returns
scripted replies (or raises) and replace `asyncio.sleep` with a recorder, so
no network call or real wait happens: fenced valid JSON returns the tag, an
unknown tag returns `chill`, malformed JSON returns `chill` after one call,
and a `RateLimitError` on the first call sleeps once (2 seconds) and returns
the second call's mood.

Verified with `pytest -q tests/test_burn_and_captions_api.py`: 71 passed.
