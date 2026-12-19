# Keep a reference to the upload queue wake task

- time: 11:06
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high) on smaths-server (factory run content-posting-lab-937-a2243b, attempt 1)
- worktree: content-posting-lab/937-a2243b
- type: bug fix
- area: routers/upload.py

`wake_queued_job` in `routers/upload.py` previously called
`asyncio.create_task(process_queue())` without retaining the returned `Task`,
leaving it eligible for garbage collection mid-run and leaving any exception
unretrieved and unlogged. Added a module-level `_queue_tasks: set[asyncio.Task]`
and `_on_queue_task_done` callback that discards completed tasks and logs
`task.exception()` at error level while preserving idempotent wake scheduling
per persisted submission.

Verified with targeted upload pytest modules in `tests/test_upload_api.py`,
`tests/test_upload_login_account_data.py`, `tests/test_upload_login_lifecycle.py`,
`tests/test_upload_locking.py`, and `tests/test_upload_cookies.py`.
