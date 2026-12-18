# Cap beat-synced meme segments instead of halving the beat list once

- time: 12:24
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/928-e81613
- type: bug fix
- area: routers/slideshow.py

`_build_block1_cmd`'s beat-synced branch thinned `usable_beats` once
(`usable_beats[::2]`), so a 120 s sound's dense beat list, or a caller sending
thousands of floats in `(0, duration]`, still produced thousands of
`-loop 1 -i` inputs in one ffmpeg command and failed per batch item.
`_validate_block1_timing` also skipped its segment check whenever `beats` was
non-empty, and `MemeRenderRequest.beats` had no length bound.

Now the thinning loops until `len(usable_beats) <= MAX_BLOCK1_BEAT_SEGMENTS`
(100), so a beat-synced block 1 never exceeds 100 beat cuts plus the one tail
segment. `_validate_block1_timing` refuses more than `MAX_REQUEST_BEATS` (1000)
beat timestamps (route answers 400), and `MemeRenderRequest.beats` carries a
pydantic `max_length=MAX_REQUEST_BEATS_PAYLOAD` (5000) so an unbounded list is
refused during parsing before it is decoded.

Verified with `python3 -m pytest -q tests/test_slideshow_render_v2_errors.py`:
107 passed. New tests cover a 1000-beat `_build_block1_cmd` call whose command
has at most 101 `-i` occurrences, a direct 400 for an oversize beats list, and
a TestClient 400 on `POST /api/slideshow/render-meme`.
