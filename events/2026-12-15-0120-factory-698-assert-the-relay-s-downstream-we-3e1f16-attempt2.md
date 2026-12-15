# Fix racy relay subprotocol test (CI red on attempt 1)

- time: 01:20
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5)
- worktree: content-posting-lab/698-3e1f16
- type: test fix
- area: tests/test_studio_relay.py

The module-scoped `seen` dict kept `ws_protocol` from the earlier `lab.v1` case, and the
upstream records it on its own thread, so the no-overlap case read a stale value in CI.
The test now clears the recorded keys first and checks `ws_protocol` after frames have
crossed both legs. Relay code unchanged.
