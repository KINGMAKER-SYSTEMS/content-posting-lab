# Stop non-ASCII digits aborting a page caption bank read

- time: 06:00
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/940-7ed50d
- type: bugfix
- area: routers/pages.py

`_captions_for` in `routers/pages.py` previously parsed CSV `views` cells with
`int(row["views"]) if (row.get("views") or "").isdigit() else None`. Non-ASCII
characters for which `str.isdigit()` is true (such as `'²'`) caused `int()` to
raise `ValueError`, which was caught by the outer `except Exception` around the
CSV loop and silently truncated all remaining rows from that `captions.csv`.

Added `_parse_views` in `routers/pages.py` requiring `.isascii() and .isdigit()`
(plus a `try`/`except ValueError` guard around `int()`) so bad or non-ASCII
`views` cells yield `None` without aborting the CSV read, and added
`test_page_content_non_ascii_digit_views_keeps_all_caption_rows` in
`tests/test_pages_surface.py`.

Verified with `.factory-scratch/venv/bin/python -m pytest -q --noconftest tests/test_pages_surface.py`:
27 passed. (`--noconftest` avoids importing unrelated full-app dependencies
missing from the minimal scratch venv; `tests/test_pages_surface.py` defines its
own fixtures.)
