# Return 503 when an existing recipe publication is unreadable or truncated

- time: 05:30
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/898-bd9a5a
- type: bug fix
- area: routers/control_plane_recipes.py

In `register_recipe`, the `FileExistsError` collision path after
`os.open(..., O_EXCL)` previously called `json.loads(path.read_text(encoding="utf-8"))`
without handling read or decode errors, causing HTTP 500 on empty, truncated,
or otherwise unreadable existing publication files. Wrapped that read in
`try ... except (OSError, ValueError)` to raise `HTTPException(503)` without
overwriting the file's bytes, matching the authority-store contract.

Added regression tests in `tests/test_control_plane_recipes.py` covering
empty, truncated, invalid UTF-8, and `OSError` existing records, asserting 503,
preserved bytes, and normal registration/replay for a different well-formed
tuple.

Verified with `.factory-scratch/venv/bin/python -m pytest -q --noconftest tests/test_control_plane_recipes.py tests/test_recipe_registry_reads.py`:
69 passed (`--noconftest` used because `tests/conftest.py` imports `app`, which
requires full optional runtime deps not installed in the minimal scratch venv;
neither test file uses `conftest.py` fixtures).
