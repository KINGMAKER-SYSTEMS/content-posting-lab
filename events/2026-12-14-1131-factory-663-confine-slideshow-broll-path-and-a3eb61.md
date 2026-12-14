time: [11:31] [12-14-26]
agent: [ocean-antigravity]
worktree: [663-a3eb61]
type: [security]
area: [backend]

Confined `routers/slideshow.py::_resolve_broll`: `broll_path` and `broll_filename`
now enforce `services.fsutil.is_within` against the project's `videos/` directory
(resolving symlinks and traversal); `broll_url` validates public http(s) hosts
and globally routable resolved IP addresses before any subprocess call, removes
`--no-check-certificates` from `yt-dlp`, adds `--max-filesize` to both `yt-dlp`
and `curl`, re-validates every `curl` redirect hop, and sanitizes stderr before
raising errors. Added unit tests in `tests/test_slideshow_render_v2_errors.py`.
