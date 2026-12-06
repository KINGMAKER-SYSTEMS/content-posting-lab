time:      [04:19] [12-05-26]
agent:     [ocean-claude]
worktree:  [factory/553-moving-a-page-to-a-new-poster-le-ef08d3]
type:      [ci diagnosis]
area:      [Telegram poster assignment / capabilities performance gate]

CI attempt 2 for issue #553. The red run (47474209758) failed only
`tests/test_capability_job_snapshot_perf.py::test_capabilities_p95_p99_under_concurrent_writes`
on the hosted `capabilities performance` job (p95 263 ms against the 200 ms
bar); the ordinary backend suite passed. The same test failed on main at
c4ecf0a (#551, run 47467447275, p95 273 ms) and passed on the #552 PR a
minute after this one, so the gate is intermittent on the hosted runner and
does not depend on this change. The #553 fix touches only
`services/telegram.py` poster page lists, which the capabilities path does
not use. The exclusive-assignment fix from attempt 1 is kept unchanged; the
latency bar and workflow were not loosened.

Verification:

`.venv/bin/python -m pytest -q tests/test_telegram_assign_pages.py tests/test_telegram_api.py`
34 passed.

`LAB_PERF_LATENCY=1 .venv/bin/python -m pytest -q tests/test_capability_job_snapshot_perf.py`
6 passed.
