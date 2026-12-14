time: [16:00] [12-14-26]
agent: [ocean-api]
worktree: [635-98b1a3]
type: [fix]
area: [backend]

routers/slideshow.py now refuses non-finite, non-positive or over-120 s durations
and shuffle_speed below 0.02 s (or needing over 400 slides) with HTTP 400 on
render-v2 and render-meme, and with ValueError in _build_block1_cmd, which also
caps the fixed-interval loop. Tests in tests/test_slideshow_render_v2_errors.py.
