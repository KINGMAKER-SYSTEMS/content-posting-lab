# Cover finished-clip `_probe` refusal branches

- time: 13:31
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/961-bd2d93
- type: tests
- area: tests/test_finished_clips.py

Added direct unit tests for `routers/finished_clips.py` `_probe` in
`tests/test_finished_clips.py` using monkeypatched `subprocess.run` returning
synthetic `ffprobe` JSON across all acceptance boundaries and refusal branches:
subprocess/JSON/schema failures (`media_probe_failed`), non-ISO containers
(`media_container_mismatch`), stream count/codec/dimension mismatches
(`media_video_mismatch`), and out-of-range duration or audio mismatch
(`media_duration_or_audio_mismatch`).

Also added real `ffmpeg`/`ffprobe` end-to-end refusal tests (skipped when
`ffmpeg` or `ffprobe` is unavailable) that generate a clip per refusal branch
(corrupt bytes, Matroska container, non-H.264 MPEG-4 codec, 1920x1080
dimensions, 2s and 31s durations, and silent-booking clip with AAC audio),
submit each through `POST /v1/finished-clips` with the real `_probe`, and
assert the HTTP 422 `detail` and that no clip, receipt, or partial file is left
in custody storage.

Verified with `.factory-scratch/tmp/venv/bin/python -m pytest -q tests/test_finished_clips.py`:
86 passed, 1 skipped (the opt-in `finished_clip_custody` check).
