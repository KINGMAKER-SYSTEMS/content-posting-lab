# Unit-test the Tesseract caption noise filter

- time: 15:45
- agent: ocean-antigravity-claude (Ocean antigravity/claude-opus-5-5-high), AgentsWorld factory run
- worktree: content-posting-lab/1033-06e82b
- type: test
- area: scraper/ocr_extractor.py, tests/test_burn_and_captions_api.py

`_clean_ocr_text` had no direct test; only router pipelines with OCR stubbed
covered it, so a rule change could surface UI/noise lines as captions silently.
`tests/test_burn_and_captions_api.py` now tests each filter on its own (under 3
characters, under 40% alphabetic, under 3 distinct non-space characters), the
boundaries of each, space collapsing and stripping, a multi-line caption kept
with noise lines between its lines, and the empty-string result when nothing
survives. No production code changed.
