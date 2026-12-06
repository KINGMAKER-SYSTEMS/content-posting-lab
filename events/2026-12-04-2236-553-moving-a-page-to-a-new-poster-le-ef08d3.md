time:      [22:36] [12-04-26]
agent:     [codex]
worktree:  [factory/553-moving-a-page-to-a-new-poster-le-ef08d3]
type:      [bug fix]
area:      [Telegram poster assignment]

Issue #553: single-page and batch assignment now share the same locked
transaction, removing assigned page IDs from every other poster before
adding them to the target. Unrelated page IDs and target list ordering are
preserved. The existing Email tab refetches the poster list and resolves the
sole matching poster; no UI or live configuration changes were needed.

Verification: the assignment regressions failed before the fix and passed
after it. The API test also verifies the old poster loses the page and only
the new poster appears as its owner on the refreshed GET /api/telegram/posters
response. Ran:

`/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_telegram_assign_pages.py tests/test_telegram_api.py::test_assign_pages_persists_ids tests/test_telegram_config_locking.py::test_concurrent_assign_page_to_poster_loses_nothing tests/test_telegram_config_locking.py::test_concurrent_assign_batches_lose_nothing tests/test_telegram_config_locking.py::test_converted_setter_skips_save_on_exception`

8 passed, 1 warning. CI defines no Python formatter/lint step; no dependencies
changed. No full-suite run, deployment, or Telegram send performed.
