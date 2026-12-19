# Resolve analyze_mood tests against main's caption extractor tests

- time: 17:19
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: content-posting-lab/1034-69b258
- type: tests
- area: tests/test_burn_and_captions_api.py

Main had already appended Tesseract OCR noise-filter tests and
`extract_caption` retry tests at the end of
`tests/test_burn_and_captions_api.py`. This branch appends the four
`analyze_mood` tests. Git conflicted on the shared tail, including two
`_FakeClient` classes and two URLs inside `_rate_limit_error`.

Kept main's caption extractor tests and `_FakeClient`, then the mood tests.
The mood stand-in is `_MoodFakeClient` so it does not replace the caption
client. Both sides share `_rate_limit_error` with main's
`api.example.test` request URL. No test from either side was dropped.

Verified with `pytest -q tests/test_burn_and_captions_api.py`: 90 passed.
