# Burn: refuse symlinked leaf files in overlay and zip routes

- time: 03:00
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5), AgentsWorld factory run
- worktree: content-posting-lab/786-3c8055
- type: confinement fix + regression tests
- area: burn_server.py, tests/test_burn_server_confinement.py

`/api/burn-overlay` now refuses a pre-existing symlink at `burned_<index>.mp4`
with 400 before any copy or ffmpeg work. `/api/burn-zip/{batchId}` refuses
(400, no archive written) when the archive destination or any `burned_*.mp4`
member in the batch is a symlink, so outside bytes cannot be read into an
export. The `/ws/burn` path writes into a freshly generated batch directory and
is unchanged here.
