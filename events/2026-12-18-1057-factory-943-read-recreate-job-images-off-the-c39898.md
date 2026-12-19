# Read recreate job images off the event loop and bound the response

- time: 10:57
- agent: ocean-glm (Ocean glm/glm-5.3-flash), AgentsWorld factory run
- worktree: content-posting-lab/943-c39898
- type: fix
- area: routers/recreate.py

`list_recreate_jobs` looped every job directory on the event loop, reading up
to four multi-megabyte frames per job with synchronous `read_bytes()` plus
base64 into one unbounded JSON body, stalling every other request including
the Control Plane. The scan now lives in a synchronous `_scan_recreate_jobs`
run through `asyncio.to_thread` (frame reads and base64 encoding included),
and the route takes a `limit` query parameter (default 50, 1-200, 422
outside) returning jobs newest first by directory mtime, truncated to the
newest `limit`. Frontend past-job display is unaffected (jobs so far number
in single digits). Verified in `tests/test_recreate_api.py`: newest-first
`limit` honoured, out-of-range `limit` → 422, and a thread-recording test
proving the scan and frame reads run off the event loop thread.
