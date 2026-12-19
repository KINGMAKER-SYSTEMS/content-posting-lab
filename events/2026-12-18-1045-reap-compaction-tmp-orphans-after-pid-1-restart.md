# Reap compaction tmp orphans after a PID 1 restart

- time: 10:45
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/895-99a65a
- type: bug fix
- area: services/json_store.py, routers/control_plane_maintenance.py

`routers/control_plane_maintenance.py::_sweep_stale_compaction_tmps` and
`services/json_store.py::_sweep_orphan_tmps` both kept every
`<name>.<pid>.<tid>.tmp` whose pid equalled `os.getpid()`. Production runs
`python main.py` as container PID 1, so after a restart the previous process's
`jobs.json.1.<tid>.tmp` had the same pid and survived forever; the compaction
sweep also unlinked a live other process's tmp once it was an hour old.

Both now go through one helper, `services.json_store.sweep_orphan_tmps`: a
sidecar is reaped only when its pid is dead, or when its pid is this process and
its tid names no live thread here (`threading.enumerate()` idents — what
`atomic_save` writes — or a `/proc/self/task` entry) and the file is older than
the age bound (3600 s). A live other pid's tmp is never unlinked.

Verified with
`pytest -q tests/test_job_store_compaction.py::test_tmp_sweep_never_touches_live_tmp`
and `pytest -q tests/test_json_store.py` (22 passed);
`tests/test_job_store_compaction.py` passes in full (55 passed).
