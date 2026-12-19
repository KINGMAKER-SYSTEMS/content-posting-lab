# Agent render accept no longer records a job when the audit append fails

- time: 21:10
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/968-3b1c7d
- type: bug fix
- area: services/agent_renders.py

`accept()` recorded `_jobs[job_id]` before calling `_append_unlocked(...)`
under the same lock. An `OSError` from the audit log path (unwritable or
missing log directory, full disk, read-only volume) propagated out of
`accept()` before the router could call `schedule()`, leaving a forever-queued
job that consumed one of the requester's `AGENT_RENDER_MAX_ACTIVE` slots with
no audit line. The append now runs first, so a failed append records nothing
and `_active(requester)` stays unchanged.

`tests/test_agent_renders.py::test_accept_audit_failure_leaves_no_job_or_active_slot`
points `AGENT_RENDER_LOG` below a regular file, asserts `accept()` raises
`OSError`, and checks `_jobs == {}` and `_active("rt-ops") == 0`. Verified with
`PYTHONPATH=.factory-scratch/tmp/stubs python3 -m pytest -q
tests/test_agent_renders.py`: 97 passed. (The stub path supplied `aiogram`,
which this machine's environment lacks and `tests/conftest.py` imports via
`app`.)
