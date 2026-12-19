# Reject JSON `true` as a Control Plane job quantity before any debit

- time: 05:22
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/899-c8a2bb
- type: bug fix
- area: routers/control_plane_jobs.py

`_create_job_impl` and `job_by_idempotency_key` accepted `"quantity": true` because
`bool` is an `int` subclass, so boolean quantities reached recipe planning and
could store/admit a job, answer 500 on a sourced recipe, or report false slideshow
exhaustion. Both checks now use `type(quantity) is int`, matching
`reserve_photo_plan`, so the request is 400 before the jobs store or paid ledger is
touched.

Verified with `.factory-scratch/venv/bin/python -m pytest -q tests/test_control_plane_jobs.py`:
63 passed.
