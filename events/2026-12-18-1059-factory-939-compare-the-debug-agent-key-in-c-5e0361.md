# Compare the debug agent key in constant time

- time: 10:59
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/939-5e0361
- type: security fix
- area: routers/debug.py, tests/test_debug_api.py

`_gate_debug` compared the supplied `X-Agent-Key` with `MINIAPP_AGENT_KEY`
using `!=`, a short-circuit string compare, while `routers/miniapp.py`
`_require_agent_key` and `routers/telegram.py` `_require_admin_key` guard
the same secret with `hmac.compare_digest` on UTF-8 bytes. The debug routes
expose the log ring buffer, tracebacks and job traces, so they were the
weakest check for that key. The gate now strips the supplied key the same way
those two do and compares UTF-8 bytes with `hmac.compare_digest`. Odd input
(`None`, a non-string) is refused with 401 instead of reaching the compare.
Non-ASCII input can no longer raise the `TypeError` that `compare_digest`
raises on `str` values, which would have answered 500.

Verification: `python -m pytest -q tests/test_debug_api.py` (23 passed). New
tests hit `/api/debug/logs` with a missing, wrong and correct key (401, 401,
200), prove `hmac.compare_digest` is called on `b"s3cret", b"s3cret"`, and
exercise the gate directly with a non-ASCII and other odd values.
