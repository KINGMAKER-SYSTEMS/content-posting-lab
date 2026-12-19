# Bound segment count, fps, crf and non-finite inputs on broll-montage

- time: 12:26
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/926-719a5b
- type: bug fix
- area: routers/slideshow.py

`start_broll_montage` validated only opacity and duration range, and every
comparison was false for `NaN`, so non-finite values reached the render worker
and failed late. `output_fps` and `crf` were unbounded, and a large duration
with a small segment duration built thousands of `-loop 1 -i` inputs and filter
chains.

The endpoint now rejects non-finite `duration`, `opacity`, `photo_fps`,
`shuffle_speed` and `broll_start`, negative `broll_start`, `output_fps` outside
`1..MAX_RENDER_FPS` (60), and `crf` outside `0..51`, each with 400 before a job
is created. It derives the same cut cadence as `_run_broll_montage` and raises
400 when `round(duration / seg_dur)` exceeds `MAX_BLOCK1_SEGMENTS` (400).

`tests/test_broll_montage_validation.py` drives `POST
/api/slideshow/broll-montage` through TestClient for each case and asserts 400
with no queued job, plus one accepted bounded request. Verified with
`PYTHONPATH=.factory-scratch/pydeps python3 -m pytest -q
tests/test_broll_montage_validation.py` (19 passed) and
`tests/test_slideshow_render_v2_errors.py` (104 passed). The scratch path held
an `aiogram` install because this machine's environment is missing it and
`tests/conftest.py` imports `app`.
