# Cover find_campaign_by_label matching and blank-label short-circuit

- time: 10:52
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/1036-ba174e
- type: tests
- area: services/campaign_hub.py, tests/test_sound_cache.py

`services/campaign_hub.py` `find_campaign_by_label` trims its label, returns
`None` without calling `fetch_all_campaigns` when the trimmed label is empty,
matches campaign titles case-insensitively after trimming, and returns `None`
when nothing matches. The sound-cache tests monkeypatched
`find_campaign_by_label` itself, so none of that was exercised.

Added two tests to `tests/test_sound_cache.py` that monkeypatch
`services.campaign_hub.fetch_all_campaigns` with titled campaigns:

- `test_find_campaign_by_label_matches_after_trimming_case_insensitively`
  asserts `" artist - song "` and `"OTHER TRACK"` match (the stored title also
  carries whitespace) and an unknown label returns `None`.
- `test_find_campaign_by_label_blank_skips_fetch` parametrises `""`, `"  "`,
  `"\t\n "` and `None` and asserts each returns `None` while
  `fetch_all_campaigns` is never called.

Verified with `pytest -q tests/test_sound_cache.py
tests/test_no_production_url_defaults.py`: 42 passed.
