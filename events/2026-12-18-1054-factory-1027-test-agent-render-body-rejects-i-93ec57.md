# Test agent render body rejects invalid UTF-8, bad JSON, bad length

- time: 10:54
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/1027-93ec57
- type: tests
- area: services/agent_renders.py, tests/test_agent_renders.py

The issue asked for coverage of two refusals and one parser behavior that had
no tests: `_decode_body` returning 400 `body must be UTF-8 JSON` /
`body must be JSON`, and `_declared_length` ignoring non-numeric and negative
`Content-Length` headers so the chunk stream stays bounded instead of being
dropped by a malformed header.

Added four tests to `tests/test_agent_renders.py`:

- `test_invalid_utf8_body_is_refused` posts non-UTF-8 bytes to
  `POST /api/agent/renders`, asserts 400 with `body must be UTF-8 JSON`,
  exactly one `bad_request` audit line, and that neither the raw bytes nor the
  token appear in `logs/agent_renders.jsonl`.
- `test_non_json_body_is_refused` posts `{not json`, asserts 400 with
  `body must be JSON`, one `bad_request` audit line, and no body or token leak
  into the log text.
- `test_declared_length_ignores_non_numeric_and_negative_headers` unit-tests
  `_declared_length`: `"abc"` and `"-1"` are `None` (the stream stays bounded),
  `None` is `None`, and `" 12 "` parses to `12`.
- `test_non_numeric_declared_length_still_accepts_a_small_body` drives
  `read_request_body` through the production app with `content-length: abc`
  and asserts a small valid shot is still accepted (202).

The route behavior itself was already correct; this change only adds tests.
Verified with `.factory-scratch/venv/bin/python -m pytest -q
tests/test_agent_renders.py`: 100 passed (96 before this change).
