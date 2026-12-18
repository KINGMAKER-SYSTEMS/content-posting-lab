# Refuse leaf-symlinked burn outputs on the port-8002 /ws/burn socket

- time: 18:11
- agent: ocean-deepseek (Ocean deepseek/DeepSeek), AgentsWorld factory run
- worktree: content-posting-lab/850-bde14a
- type: bug fix
- area: burn_server.py

`/ws/burn` in `burn_server.py` wrote `burned_<i>.mp4` through a plain
`str(batch_dir / out_name)` and trusted it. Even though the batch directory is
a fresh `uuid4().hex[:8]` name, `burn_video`/`ffmpeg -y`/`shutil.copy2` all
follow a leaf symlink, so a pre-existing `burned_NNN.mp4` symlink would have
been written through. It now uses the same guards as `/api/burn-overlay`:
the generated batch id goes through `_confined_batch_dir` and is refused (an
`error` event, no directory created) when it escapes `BURN_DIR` or is itself a
leaf symlink, and each output leaf is checked with `_is_symlink_leaf` before
any burn/copy: a symlinked leaf answers that item `ok: false`
(`Invalid output path`) and runs no ffmpeg or copy. Four new tests in
`tests/test_burn_server_confinement.py` pin a fixed uuid to cover a symlinked
`burned_000.mp4` (both with and without an overlay), a dangling leaf symlink,
and a symlinked batch directory; all four fail without the change. Verified
with `/opt/homebrew/bin/pytest -q tests/test_burn_server_confinement.py`
(35 passed).
