time: [10:57] [11-12-26]
agent: [codex]
worktree: [factory/580-report-replicate-fallback-enable-398691]
type: [bugfix]: Issue #580 Generate fallback status follows the default provider
area: [backend]: Anonymous health Generate path status

Derived `default_engine` and `replicate_fallback_enabled` from the same
`DEFAULT_GENERATE_PROVIDER` chain. Fallback now requires a configured local
default, enabled paid fallback, and a local-to-Replicate transition in that
chain. Other providers' chains cannot enable the flag. Status adds no network
probe and preserves the existing availability field.

Updated whole-status assertions for the shipped configuration, disabled paid
fallback, absent/blank local targets, ordering off, malformed configuration,
hosted-only default chains, and unrelated local chains. Corrected the smoke
test's existing availability-field expectation and the collector documentation.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/python -m pytest -q tests/test_backend_order.py tests/test_smoke.py`
— 72 passed, 1 third-party deprecation warning in 15.08s.
`git diff --check` passed. CI defines no Python formatter or lint step.
No dependency files changed; full suite not run.
