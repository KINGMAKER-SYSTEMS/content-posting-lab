# Test clip transforms on silent clips for reverse and loop-swap

- time: 16:29
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/1022-3cfe00
- type: test coverage
- area: tests/test_clip_transforms.py

`_reverse_chunked` and `_loop_swap` in `services/clip_transforms.py` each
branch on `has_audio`, but every ffmpeg fixture in `tests/test_clip_transforms.py`
and `tests/test_clip_loop_swap.py` built a clip with a sine audio track, so the
concat-only and video-only paths (`has_audio=False`) were never executed by a
test. `tests/test_clip_transforms.py` gains `_silent_clip` (the same gradient
picture, encoded with `-an`) and a parametrized `test_reverse_and_loop_swap_keep_a_silent_clip_silent`
over `CutTransforms(reverse=True)`, `CutTransforms(loop_swap=True)` and both.
Each case asserts the size and length are kept, the result still has no audio
stream, and the `.transforms` work directory is removed; the fixture skips
when ffmpeg is unavailable, as the other fixtures do. No service code changed.

Verified with `/usr/local/bin/python3 -m pytest -q tests/test_clip_transforms.py
tests/test_clip_loop_swap.py`: 27 passed (3 new).
