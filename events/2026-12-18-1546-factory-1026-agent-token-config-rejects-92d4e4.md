# Test agent token config rejects duplicate requester and bad names

- time: 15:46
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/1026-92d4e4
- type: test coverage
- area: tests/test_agent_renders.py

Issue #1026: `services.agent_renders._tokens` already fails closed (503
`unconfigured`) for duplicate requester names and requesters that do not match
`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`, but the suite only exercised a missing
separator and duplicate tokens. The parametrized
`test_unset_or_malformed_tokens_answer_503` gains the issue's cases —
`rt-ops=a,rt-ops=b` (duplicate requester), `bad name=tok` (space), `-bad=tok`
(leading hyphen) and `=tok` (empty name) — each asserting
`POST /api/agent/renders` answers 503, the log line's `result` is
`unconfigured`, and the rendered log never echoes either configured token.

No production change: `_tokens` already rejects all of these. Verified with
`pytest -q tests/test_agent_renders.py`: 100 passed.
