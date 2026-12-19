# Test agent render cap env malformed or negative answers 503

- time: 15:45
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/1028-e712bf
- type: test
- area: tests/test_agent_renders.py

`services/agent_renders.py` `_cap` answers `AgentError(503, "<name> is
misconfigured", "unconfigured")` for a non-integer or negative
`AGENT_RENDER_MAX_ACTIVE` / `AGENT_RENDER_DAILY`, but the tests only set valid
values. Added `test_malformed_or_negative_cap_answers_503`, parametrized over
`"abc"` and `"-1"` for both variables: it POSTs a valid shot and asserts 503
with the variable name in `detail`, the audit line's result is `unconfigured`
with no job id, no job was queued (`renders._jobs` empty, the list route is
empty), and neither the active nor the daily cap was consumed.

Verified with `PYTHONPATH=.factory-scratch/tmp/site312 python3.12 -m pytest -q
tests/test_agent_renders.py`: 100 passed. (The site path held the pinned
requirements installed for this host's python3.12; the system python3.14 is not
supported by requirements.txt.)
