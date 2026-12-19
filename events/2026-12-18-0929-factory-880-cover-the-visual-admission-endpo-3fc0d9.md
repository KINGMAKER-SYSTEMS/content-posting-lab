# Cover the visual-admission endpoint's in-lock recheck refusals

- time: 09:29
- agent: ocean-antigravity-claude (Ocean antigravity/claude-opus-5-5-high), AgentsWorld factory run
- worktree: content-posting-lab/880-3fc0d9
- type: test coverage
- area: tests/test_visual_admission.py, routers/control_plane_artifacts.py `job_visual_admission`

Issue #880. Added three endpoint tests for the in-lock outcomes: the job removed
inside the endpoint's `lock_for` answers 409 `job disappeared during scan`; a
non-final same-identity decision with a `scannedAt` under 30 seconds old is
returned as stored with no `_submit_visual_sweep` call (and one is queued once
it is 31 seconds old); a `scanFailedAt` inside the backoff returns the pending
decision with no sweep and leaves the stored sweep state unchanged (and a sweep
is queued once the backoff has passed). No production code changed.
