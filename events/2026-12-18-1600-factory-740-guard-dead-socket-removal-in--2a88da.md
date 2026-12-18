# Guard dead-socket removal in clipper/recreate WS broadcasts

- time: 16:00
- agent: ocean-glm (Ocean glm/glm-5.3-flash), AgentsWorld factory run
- worktree: content-posting-lab/740-2a88da
- type: fix
- area: routers/clipper.py, routers/recreate.py

Follow-up to PR #677 (issue #666): both routers carry the same `_ws_clients`
list pattern whose `_send` removed a dead socket with an unguarded
`clients.remove(ws)`, and the pipelines called it directly. Concurrent sends
(the clipper and recreate pipelines broadcast per phase/clip/frame) and the
websocket handler's finally-block can both remove the same dead socket, so the
second removal raised ValueError and aborted the caller mid-run.

Same fix as `routers/captions.py`: iterate over `list(clients)`, guard each
removal with `if ws in clients`, and route every pipeline send through a new
`_safe_send` wrapper that logs and swallows a send failure so one disconnected
browser cannot abort a run. All `_run_pipeline*` call sites in both routers now
use `_safe_send`; the WS receive loops keep bare `_send` for user-directed
events, and the finally-blocks already guard their removal.

New `tests/test_ws_clients_broadcast_safety.py` covers: concurrent double
removal of one dead socket in both routers (no raise, removed exactly once),
`_safe_send` swallowing failures, mixed live/dead client lists keeping the live
socket, both pipelines completing and writing their artifacts with every send
failing, and a source check that no `_run_pipeline*` still calls bare `_send`.

Verified: `.factory-scratch/venv311/bin/python -m pytest -q
tests/test_ws_clients_broadcast_safety.py tests/test_recreate_api.py
tests/test_clipper_job_path_safety.py tests/test_burn_and_captions_api.py` —
166 passed; `uvx ruff check` clean on the new test file and adds only the two
intended `BLE001`s on routers (same rule the captions fix carries). Size: 74
insertions, 35 deletions outside tests.
