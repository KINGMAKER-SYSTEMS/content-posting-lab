# Confine burn_server video paths and batch ids

- time: 02:00
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5)
- worktree: content-posting-lab/743-5b9f12
- type: security fix
- area: burn_server.py, tests/test_burn_server_confinement.py

The port-8002 Burn runtime joined `videoPath` and `batchId` onto VIDEO_DIR / BURN_DIR unchecked.
`api_burn_overlay`, `ws_burn` and `api_burn_zip` now go through `_confined_video_path`
(`services.fsutil.is_within` on VIDEO_DIR, symlinks resolved) and `_confined_batch_dir`
(the `routers/burn.py` plain-directory-name rules plus `is_within` on BURN_DIR). Refusals
are 400 before any mkdir, copy or ffmpeg run; the websocket reports `ok:false` per pair.
