time: [19:00] [12-14-26]
agent: [ocean-api]
worktree: [692-04dabf]
type: [fix]
area: [backend]

routers/slideshow.py: POST /api/slideshow/render refuses fps outside 1-60 (422), more
than 200 slides (422) and any slide duration that fails _check_duration (422, before
queuing). _run_render unlinks its output mp4 on any failure, so a timed-out or failed
ffmpeg run no longer leaves a half-written file that GET /renders lists. Tests in
tests/test_slideshow_render_input_bounds.py.
