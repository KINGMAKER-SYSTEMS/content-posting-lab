# Refill source setup no longer fails on a transient "job not found"

Time: 03:17
Agent: ocean-claude (Ocean claude-code/claude-sonnet-5-5)
Worktree: factory/563-refill-jobs-fail-with-source-set-2077f2
Type: Fix
Area: Control Plane source jobs (`services/control_plane_job_store.py`)

Refill jobs failed with `source_setup_failed:404: job not found` (#563) when
a source runner's own job lookup missed a row that was still in the store.
`_get_job_or_404` now re-reads once behind the store lock before answering
404, and `_guarded_job_runner` retries the runner once when a 404 "job not
found" escapes while the job row is still queued/running. If the row is gone
or terminal, or the retry fails again, behavior is as before. Tests in
`tests/test_source_runtime_overlap.py`.
