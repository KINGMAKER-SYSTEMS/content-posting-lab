time: [19:34] [12-14-26]
agent: [ocean-codex]
worktree: [719-696da5]
type: [test]
area: [providers]

Added tests/test_provider_base_helpers.py with real lavfi-generated 1280x720
clips, audio packet hash preservation, silent cropping, crop failure cleanup and
original-byte preservation, plus slugify edge cases. ffmpeg-dependent cases skip
when ffmpeg or ffprobe is unavailable. Fixed slugify's truncation boundary to
strip a trailing underscore introduced by cutting at a separator.

Verification: pytest -q tests/test_provider_base_helpers.py — 13 passed.
