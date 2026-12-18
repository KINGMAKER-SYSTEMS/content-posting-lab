# Keep the clipper bounds test offline under the public-host guard

- time: 15:55
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/922-97af16
- type: test fix
- area: tests/test_clipper_job_path_safety.py

The public-host guard added to the clipper WebSocket `start` branch resolves
the URL's hostname before the clip bounds are checked, so
`test_ws_rejects_invalid_clip_bounds_with_error_event` (`start` cases) hit
`socket.getaddrinfo('example.com')` and the offline guard in `tests/conftest.py`
failed all six at teardown. That test exercises the bounds, not the URL, so it
now sends a global IP literal, which the guard accepts without DNS.

Verified with `python -m pytest -q -p no:cacheprovider -W ignore
tests/test_clipper_job_path_safety.py tests/test_recreate_public_video_url.py
tests/test_clipper_download_staging_cleanup.py tests/test_websocket_job_reconnect.py
tests/test_ytdlp_url_safety.py tests/test_slideshow_render_v2_errors.py
tests/test_recreate_api.py`: 292 passed.
