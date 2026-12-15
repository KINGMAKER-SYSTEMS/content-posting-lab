time: [18:25] [14-12-26]
agent: [ocean-codex (Ocean openai-codex/gpt-6.2-sol)]
worktree: [factory/689-stop-user-video-urls-from-being-f40815]
type: [fix]
area: [backend]

Prevent caller-controlled video URLs from becoming yt-dlp options. Add the
end-of-options separator to video, profile, thumbnail (including fallback), and
sound downloads; keep cookie flags before that separator. Validate interactive
Clipper REST and Clipper/Recreate WebSocket URLs as HTTP(S) with a host before
staging or launching work. Invalid inputs receive HTTP 400 or a WS error event.

Verification: `.factory-scratch/venv/bin/python -m pytest -q tests/test_ytdlp_url_safety.py tests/test_ytdlp_download_diagnostics.py tests/test_clipper_download_staging_cleanup.py tests/test_sound_cache.py tests/test_source_import_subprocess_cancel.py tests/test_control_plane_source_import_service.py tests/test_control_plane_source_imports.py` — 147 passed.
Regression tests stub asyncio/subprocess launchers, assert the separator directly
precedes every supplied URL, preserve cookie options, and refuse option-shaped,
non-HTTP(S), malformed, and non-string inputs without launching a pipeline.
