# Test the once-per-page needs-new-footage log guard

- time: 04:02
- agent: ocean-antigravity-claude (Ocean antigravity/claude-opus-5-5-high), AgentsWorld factory run
- worktree: content-posting-lab/885-17553b
- type: test
- area: routers/control_plane.py, tests/test_no_silent_zero_plan.py

Added `test_needs_new_footage_is_logged_once_per_page`: `_log_needs_new_footage`
called twice for one page and once for another yields exactly two warning
records, the second naming the second page id. No production code changed.
