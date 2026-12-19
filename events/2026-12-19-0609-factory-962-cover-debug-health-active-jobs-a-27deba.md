# Resolve debug health test conflict with constant-time key tests

- time: 06:09
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: content-posting-lab/962-27deba
- type: bug fix
- area: tests/test_debug_api.py

`tests/test_debug_api.py` conflicted with main after the constant-time
`MINIAPP_AGENT_KEY` checks landed. The resolved file keeps those three
tests and `test_health_lists_active_jobs_and_skips_malformed_rows`, which
checks `/api/debug/health` returns 200 and lists only active video, clipper
and burn ids when a row is missing `status`, is not a dict, or is finished.
Verified with
`PYTHONPATH=.factory-scratch/tmp/site python3 -m pytest -q tests/test_debug_api.py -p no:cacheprovider --tb=short -W ignore`:
24 passed.
