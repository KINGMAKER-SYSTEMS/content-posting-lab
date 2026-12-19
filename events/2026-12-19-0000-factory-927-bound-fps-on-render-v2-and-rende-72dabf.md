# Bound fps on render-v2 and render-meme requests

- time: 00:00
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/927-72dabf
- type: bug fix
- area: routers/slideshow.py

`RenderV2Request.fps` and `MemeRenderRequest.fps` were unbounded ints, so
`POST /api/slideshow/render-v2` and `POST /api/slideshow/render-meme` queued
jobs with fps 0, negative values or huge rates that failed in ffmpeg or made it
duplicate frames until the timeout. Both now use
`Field(default=30, ge=1, le=MAX_RENDER_FPS)` like `RenderRequest`, so invalid
requests get 422 before any job is created.

`tests/test_slideshow_render_input_bounds.py` posts fps 0, -1, 61 and 10000 to
both endpoints and asserts 422, no `job_id`, no job and no runner call. Verified
with `PYTHONPATH=.factory-scratch/tmp/site python3 -m pytest -q
tests/test_slideshow_render_input_bounds.py tests/test_slideshow_render_v2_errors.py`:
126 passed. (The site path held an `aiogram` install because this machine's
environment is missing it and `tests/conftest.py` imports `app`.)
