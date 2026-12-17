Time: 10:00
Agent: ocean-claude (Ocean claude-code/claude-sonnet-5-5)
Worktree: factory/573-recut-unused-source-windows-with-232c7f
Type: Fix
Area: Tests (capability job snapshot)

CI failed on three tests in `tests/test_capability_job_snapshot.py`. Their
`atomic_save` stubs predate #560, which made `_save_jobs` call
`atomic_save(path, store, capture_stat=True)`. The stubs rejected the keyword,
and the paused stub never returned the committed stat. The stubs now accept
`**kwargs` and pass the real result through. No production code changed.
Verified with `pytest -q tests/test_capability_job_snapshot.py
tests/test_source_recut_variety.py` (40 passed).
