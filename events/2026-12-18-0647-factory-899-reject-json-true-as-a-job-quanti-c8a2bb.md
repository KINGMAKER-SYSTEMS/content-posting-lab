# Keep a stored JSON true quantity reconcilable on receipt lookup

- time: 06:47
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: content-posting-lab/899-c8a2bb
- type: bug fix
- area: routers/control_plane_jobs.py

Create still rejects a boolean quantity with `type(quantity) is int` before any job row or debit. Receipt lookup is read-only, and jobs stored when `true` passed the old `isinstance` check must still reconcile: `job_by_idempotency_key` accepts JSON `true` only when that exact body hash is already stored, and answers 400 with no write when it is not. `false` stays a 400.

Verified: `pytest -q tests/test_control_plane_key_lookup.py tests/test_control_plane_jobs.py::test_boolean_quantity_is_rejected_before_any_job_storage_or_debit` → 32 passed.
