# Test extract_caption NO_CAPTION handling and rate-limit retry

- time: 21:15
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/1035-a2eaa1
- type: test
- area: scraper/caption_extractor.py

Added async unit tests in `tests/test_burn_and_captions_api.py` that call the
real `scraper.caption_extractor.extract_caption` with `_get_client` and
`asyncio.sleep` monkeypatched. They cover `NO_CAPTION` mapping to an empty
string, stripped normal text, one `RateLimitError` (built with a dummy httpx
Request/Response) followed by success, and retries exhausting so the final
`RateLimitError` is re-raised after the expected backoff sleeps.

Verified with `pytest -q tests/test_burn_and_captions_api.py`: 71 passed.
