# Cover debug /health active job aggregation

- time: 13:36
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: content-posting-lab/962-27deba
- type: bug fix
- area: routers/debug.py

`debug_health` builds `active_jobs` from `routers.video.jobs`,
`routers.clipper._batch_jobs` and `routers.burn._burn_jobs`. Each block
caught only `ImportError`, so a video row missing `status`, or a burn batch
that is not a dict, raised from `/api/debug/health`. Each row is collected
on its own, and a malformed row is skipped.

`tests/test_debug_api.py` injects one active job, one finished job and one
malformed row into each registry and checks the response is 200 and lists
only the active ids. Verified with
`PYTHONPATH=.factory-scratch/tmp/site python3 -m pytest -q tests/test_debug_api.py`:
18 passed.
