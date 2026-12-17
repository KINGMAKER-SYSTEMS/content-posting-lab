# Refuse symlinked burn batches and outputs on the hosted router

- time: 04:10
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/857-efcefd
- type: bug fix
- area: routers/burn.py

`burn_overlay` and `download_burn_zip` accepted a `batch_id` that passed
`_is_safe_batch_id` and then trusted it: `mkdir`, `ffmpeg -y`, `glob("burned_*.mp4")`
and `ZipFile.write` all follow symlinks, so a symlinked batch directory (or a
symlinked `burned_NNN.mp4` leaf) was followed — an overlay could overwrite the
symlink target and a zip could archive bytes outside the batch.

`_confined_batch_dir(burn_dir, batch_id)` now also requires
`services.fsutil.is_within(batch_dir, burn_dir)` (real paths), and
`_is_symlink_leaf` refuses a symlinked `burned_NNN.mp4` before any work: the
overlay answers 400 `Invalid batch id` / `Invalid output path`, the zip answers
400 `Invalid batch id` / `Unsafe path in batch`. Same rules as `burn_server.py`'s
port-8002 routes. Four new tests in `tests/test_burn_and_captions_api.py` cover a
symlinked batch dir and a symlinked `burned_000.mp4` on both routes, asserting a
400 and that the outside target is byte-unchanged. Verified with
`.factory-scratch/venv/bin/python -m pytest -q tests/test_burn_and_captions_api.py`
(67 passed); the four new tests fail without the router change.
