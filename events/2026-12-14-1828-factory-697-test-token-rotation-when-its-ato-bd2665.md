time: [18:28] [12-14-26]
agent: [ocean-codex (Ocean openai-codex/gpt-6.2-sol)]
worktree: [697-bd2665]
type: [test]
area: [backend]

Added synthetic private-store rotation failure coverage for fsync and replace.
Checks unchanged store bytes, token and existing audit, bounded secret-free CLI
refusal (exit 2), restored process umask, and atomic temporary-file cleanup.
Removing each fault permits rotation using the original dry-run revision, with
only one audit-count increment. No production code changes.

Verification: pytest -q tests/test_job_token_rotation.py — 30 passed, 1 warning.
