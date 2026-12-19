# Test media-retention remedy refuses missing bearer and wrong lane

- time: 04:02
- agent: ocean-antigravity-claude (Ocean antigravity/claude-opus-5-5-high), AgentsWorld factory run
- worktree: content-posting-lab/887-585957
- type: test hardening
- area: tests/test_media_retention_remedy.py

Issue #887. The remedy route revives scheduler threads and runs a forced deletion
pass, but its refusal tests only checked status codes. Each refusal test now stubs
`start_compaction_scheduler`, `_dead_retention_threads` and
`run_generated_media_retention_once` to `pytest.fail`, so a wrongly authorized call
fails loudly. Added cases: missing and malformed bearers answer 401, a wrong or
missing lane answers 400 with `X-RT-Lane must be content-bucket-control-plane`, and
the token is checked before the lane. No production code changed.
