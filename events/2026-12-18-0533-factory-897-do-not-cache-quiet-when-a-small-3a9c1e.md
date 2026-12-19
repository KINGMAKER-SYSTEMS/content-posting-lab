# Do not cache quiet when a small archive index is unreadable

- time: 05:33
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/897-df85bc
- type: bug fix
- area: routers/control_plane_maintenance.py (job-store compaction scheduling)

Issue #897. `maybe_compact_jobs` turned `ArchiveIndexUnreadable` into
`wanted = False` for a jobs file under `DEFAULT_SIZE_THRESHOLD_BYTES` and
stored that in `_REBUILD_QUIET`. Later ticks with the same size, mtime and
archive fingerprint returned without loading the store, so the one path that
logs `ALERT-LABJOBSTORE index_unreadable` (the handler around the
`compact_job_store` call in `run_compaction_once`) never ran again: a null
index appearing after startup on a still-small file never alerted, while job
creation stayed 503.

Fix: on `ArchiveIndexUnreadable` the small-store branch now calls
`run_compaction_once(path, now, batch_size=0)` and sets no `_REBUILD_QUIET`.
That pass raises and logs the same alert on every tick, small store or not,
and stores nothing (the file's bytes stay as they were).

Verified with `python3.12 -m pytest tests/test_job_store_compaction.py -q -p
no:cacheprovider -k "unreadable_index_alerts_on_every_tick or
non_dict_archive_index or absent_archive_index or version_mismatch"`: 5
passed. The new test fails without the change (`DID NOT RAISE
RuntimeError`). The repo declares no Python formatter or linter in CI, so
`py_compile` was the only extra check.
