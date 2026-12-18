# Block private and loopback hosts in the recreate video_url

- time: 13:08
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/922-97af16
- type: security fix
- area: routers/recreate.py, routers/clipper.py, routers/slideshow.py, services/video_urls.py

`validate_video_url` checked only scheme, hostname and port, so a caller could
point recreate (or clipper) at loopback, link-local, RFC1918, internal or
metadata hosts and have the Lab fetch them from inside the container.

Moved the slideshow `_public_address` / `_validate_broll_url` logic into
`services/video_urls.py` as `public_address` and `validate_public_video_url`,
leaving `routers.slideshow._validate_broll_url` as a thin wrapper. The recreate
WebSocket `start` branch and both clipper URL entry points (`POST /download-url`
and the clipper WebSocket `start` branch) now run the public-address check after
the syntax check and answer `video_url must be a public http(s) URL` before any
pipeline starts or any downloader runs.

`tests/test_recreate_public_video_url.py` covers 127.0.0.1, localhost,
169.254.169.254, 10.0.0.5 and a hostname resolving to 10.0.0.5 (patched
resolver), asserts no `download_video` / pipeline / subprocess call, a public
happy path, and the clipper refusal. Two existing tests that used the
unresolvable `example.test` host now use a global IP literal. Verified with
`PYTHONPATH=.factory-scratch/tmp/site:. python3 -m pytest -q
tests/test_recreate_public_video_url.py tests/test_ytdlp_url_safety.py
tests/test_clipper_download_staging_cleanup.py tests/test_websocket_job_reconnect.py
tests/test_slideshow_render_v2_errors.py`: 196 passed.
