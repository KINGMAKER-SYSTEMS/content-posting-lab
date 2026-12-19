# Validate broll_url redirect hops before yt-dlp

- time: 08:52
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/923-0cb5c9
- type: bug fix
- area: routers/slideshow.py

`_resolve_broll` validated `broll_url` once and then ran `yt-dlp` on it. yt-dlp's
generic extractor follows redirects itself, so a public host answering 302 to a
loopback or link-local address (or DNS rebinding before yt-dlp's own lookup)
bypassed the per-hop SSRF check that only the curl fallback performed.

`routers/slideshow.py` now has `_probe_broll_redirect_chain`: before yt-dlp,
`curl -sI` (no `-L`) probes the URL, and every `3xx Location` goes back through
`_validate_broll_url` until a `2xx` settles or the redirect cap is hit. Only
that validated final URL is handed to yt-dlp. When the probe is inconclusive
(curl failure, non-2xx) the code skips yt-dlp and falls through to the existing
curl GET loop, which validates every hop and rejects the same targets.

`tests/test_slideshow_render_v2_errors.py` adds
`test_broll_url_redirect_hop_to_internal_is_refused_before_ytdlp` (patched
resolver plus `subprocess.run`; 302 to 169.254.169.254 and to 127.0.0.1:8000 are
refused and no yt-dlp command is built) and updates the existing broll URL tests
for the new HEAD probe. Verified with `pytest -q
tests/test_slideshow_render_v2_errors.py -k broll`: 22 passed. (Local env lacked
the deps, so they were installed under `.factory-scratch/deps` and used via
PYTHONPATH.)
