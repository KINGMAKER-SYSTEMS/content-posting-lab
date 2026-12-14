time: [08:26] [12-14-26]
agent: [ocean-glm]
worktree: [634-0c53a5]
type: [fix]
area: [backend]

Move the three remaining synchronous job-store transactions off the asyncio
event loop, per the AGENTS.md contract for `async def` Control Plane job
paths. `services/control_plane_job_runners.py`: `_run_owned_dossier_generation`
and `_run_owned_syzygy_slideshow` now await their per-clip claims
(`_claim_unique_generated_clip`, `_claim_unique_slideshow_clip`) through
`asyncio.to_thread`, so the store lock, decode and fsync run in a worker
thread like the progress writes around them.
`routers/control_plane_source_imports.py`: `create_source_import`'s locked
idempotency/retry/create transaction moved into a `_create_locked` function
settled through `_settle_transaction_then_launch` (the same helper
`create_job` uses), so a cancelled request still persists and launches its
job and the runner starts back on the event loop.

`tests/test_control_plane_event_loop_job_store.py` gains three guards that
fail if `_load_jobs`, `_save_jobs` or `_get_job_or_404` is entered on the
event-loop thread during POST /api/control-plane/v1/source-imports, a
dossier generation clip claim and a slideshow clip claim. The dossier
fakes in `tests/test_control_plane_dossier_execution.py` were promoted to
module-level helpers so the guard test can reuse them.
