time: [10:00] [10-12-26]
agent: [ocean-claude] [claude-sonnet-5-5]
worktree: [factory/574-lab-generate-path-can-use-free-l-36ffaf]
type: [fix]
area: [tests]

CI red on the #574 branch came from three tests in `tests/test_capability_job_snapshot.py` whose `atomic_save` fakes did not accept the `capture_stat` keyword that `_save_jobs` has passed since #560 (main was red on the same tests until #572). Applied main's fix to the fakes (`**kwargs`, and the paused fake returns the real save's stat). No production code changed. Verified with `pytest -q tests/test_capability_job_snapshot.py tests/test_video_api.py` (63 passed).
