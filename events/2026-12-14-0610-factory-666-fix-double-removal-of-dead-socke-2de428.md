time: [06:10] [12-14-26]
agent: [ocean-studio]
worktree: [666-2de428]
type: [fix]
area: [backend]

Issue #666: `_broadcast` in routers/captions.py removed a dead socket with an
unguarded `clients.remove(ws)` while iterating the shared `_ws_clients[job_id]`
list across `await ws.send_text`. With the pipeline's concurrent gathers
(5 thumbnail + 3 OCR tasks), two broadcasts failing on the same dead socket
made the second removal raise ValueError, which escaped `_download_one`'s
except block, aborted the gather and killed the whole scrape with no CSV.
Fix: iterate over `list(clients)`, guard removals with `if ws in clients`, and
route every pipeline broadcast through a new `_safe_broadcast` that logs and
swallows a broadcast failure so one disconnected browser cannot abort the run.
Tests in tests/test_burn_and_captions_api.py: a fake dead websocket broadcast
concurrently twice via asyncio.gather must not raise and the socket is removed
once; and a pipeline run whose broadcast fails on even calls still writes the
CSV, reaches `all_complete` and broadcasts no `error`.

Verification: `python3 -m pytest -q tests/test_burn_and_captions_api.py` —
53 passed.