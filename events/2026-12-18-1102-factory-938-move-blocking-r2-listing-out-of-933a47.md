# Move blocking R2 listing out of async pipeline handlers

- time: 11:02
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/938-933a47
- type: bug fix
- area: routers/pipeline.py

Issue #938. `routers/pipeline.py` `get_workspace` and `page_health` are `async def`
handlers that previously called synchronous boto/HTTP helpers
`r2.list_account_objects(..., max_keys=500)` and `r2.count_account_objects(...)`
directly on the single-worker event loop, stalling concurrent requests (such as
`/api/health` and Control Plane polls) while R2 was slow. Both calls are now
wrapped in `await asyncio.to_thread(...)`, keeping the handlers `async def` and
preserving existing callers and error-handling contracts.

Added two concurrent ASGI tests in `tests/test_pipeline_api.py`
(`test_workspace_r2_list_runs_in_worker_thread_without_blocking_loop` and
`test_page_health_r2_count_runs_in_worker_thread_without_blocking_loop`) that
block the patched R2 helpers on a `threading.Event` handshake, assert they run
on a worker thread (`threading.current_thread()` differs from the event-loop
thread), and assert the event loop serves a concurrent `/api/health` request
while R2 is blocked.

Verified with:
`TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/python -m pytest -q tests/test_pipeline_api.py tests/test_pipeline_email_credential_exposure.py -p no:cacheprovider --noconftest`
— 125 passed.
