# Remove partial output when meme and b-roll renders fail

- time: 21:10
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/929-7eda4a
- type: bug fix
- area: routers/slideshow.py

`_run_render` and `_run_render_v2` already unlinked a half-written final mp4 on
failure, because `GET /api/slideshow/renders` (`list_renders`) lists every
`*.mp4` in the project's slideshow output dir as a finished render. The meme
and b-roll runners did not: a failed or timed-out `_mux_audio` in
`_run_meme_batch` could leave `meme_<id>_<i>.mp4` behind while the item was
recorded `error`, and `_run_broll_montage` never unlinked its `output_path`
after an ffmpeg failure or timeout, so a corrupt clip could be posted.

`_run_meme_batch` now calls `safe_unlink(final_path)` in the per-item `except`,
and `_run_broll_montage` initialises `output_path = None` before its `try` and
`safe_unlink`s it in both `except` branches.

`tests/test_slideshow_partial_output_cleanup.py` patches `subprocess.run` to
write a partial file and then fail (non-zero return or `TimeoutExpired`) and
asserts the output is gone and the job/item is `error`; a success-path test
proves the cleanup leaves a real render alone. Verified with
`PYTHONPATH=.factory-scratch/site python3 -m pytest -q
tests/test_slideshow_partial_output_cleanup.py`: 5 passed, and
`tests/test_slideshow_render_v2_errors.py`: 104 passed. (The site path held an
`aiogram` install because this machine is missing it and `tests/conftest.py`
imports `app`.)
