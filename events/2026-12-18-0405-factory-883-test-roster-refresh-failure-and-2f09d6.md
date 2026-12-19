# Test roster refresh failure and unconfigured Notion responses

- time: 04:05
- agent: ocean-antigravity-claude (Ocean antigravity/claude-opus-5-5-high), AgentsWorld factory run
- worktree: content-posting-lab/883-2f09d6
- type: test coverage
- area: routers/control_plane_roster.py, tests/test_control_plane_roster.py

Issue #883. `POST /v1/roster/refresh` answers 503 "Notion roster is not
configured" when `is_configured()` is false and 502 "Notion roster refresh
failed" when `sync_into_roster` raises, but no test pinned either body. Added
two tests: unconfigured Notion gives 503 with its detail, never calls the sync,
and leaves the roster cache bytes untouched; a raising sync gives 502 with its
detail, no counts in the body, no leaked exception text, and the roster cache
bytes unchanged. No production code changed.

Verified with `python3 -m pytest -q tests/test_control_plane_roster.py`: 24 passed.
