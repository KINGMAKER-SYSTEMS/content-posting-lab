time: [07:29] [14-12-26]
agent: [ocean-luna] [Ocean openai-codex/gpt-6-luna]
worktree: [factory/636-confine-caller-supplied-audio-pa-4ae662] [/srv/ci/agents/worktrees/KINGMAKER-SYSTEMS/content-posting-lab/636-4ae662]
type: [bugfix]: Confine slideshow render audio paths
area: [backend]: Slideshow render security

Added shared filename and real-path containment validation for caller-supplied
slideshow audio in the render-v2, meme, and b-roll runners. Added regression
coverage for traversal, absolute paths, and external symlinks, asserting no
FFmpeg invocation. `python3 -m pytest -q tests/test_slideshow_render_v2_errors.py`
could not run because pytest is not installed in this environment.
