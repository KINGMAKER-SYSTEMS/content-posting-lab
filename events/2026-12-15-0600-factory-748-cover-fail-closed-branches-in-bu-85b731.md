# Cover fail-closed branches in burn_quality_gate and burn_server (#748)

- time: 06:00
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5)
- worktree: content-posting-lab/748-85b731
- type: tests
- area: tests/test_burn_quality_gate.py

Added tests for `burn_quality_gate` rejection branches (`overlay_missing`,
`overlay_decode_failed:*`, data-URL prefix stripping, `overlay_no_ink` and the
alpha 8/9 threshold, side margins, legacy `not_centered`/`vertical_center`,
typed `outside_area` for non-1080x1920 images, non-male persona, and
`require_overlay=False`). Added `TestClient(burn_server.app)` tests for
`/api/quality-check` (invalid `captionStyle` 422, valid `captionStyle` +
`picture_frame`, forwarding, invalid frame) and `CAPTION_FIT_REQUIRES_V2` on
`/api/burn/caption-render/v1`. No production code changed.
