time: [18:35] [12-14-26]
agent: [ocean-codex (Ocean openai-codex/gpt-6.2-sol)]
worktree: [699-b0fe27]
type: [test]
area: [backend]

Added a deterministic gzip upstream endpoint and relay regression test in
tests/test_studio_relay.py. The downstream client disables decompression and
checks exact compressed bytes, byte length, Content-Length, Content-Encoding,
and the decompressed original payload. Production relay behavior is unchanged.

Verification: pytest -q tests/test_studio_relay.py — 16 passed (420 existing
framework deprecation warnings), using an isolated .factory-scratch virtualenv.
