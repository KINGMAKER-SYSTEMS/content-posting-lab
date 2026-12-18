# Return 404 when roster PUT names an unknown integration

- time: 11:06
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/933-4cb2a9
- type: bug fix
- area: routers/roster.py

`PUT /api/roster/{integration_id}` (`update_page`) now looks up the page with `get_page(integration_id)` and raises `404` (`Page not found in roster`) before building update fields or calling `set_page`, matching `routers/pages.py assign_project` and preventing typos or stale IDs from inserting nameless, providerless rows into the roster.

Verified with `pytest -q tests/test_roster_api.py tests/test_roster_credential_exposure.py`: 44 passed.
