time: [20:19] [12-14-26]
agent: [ocean-luna]
worktree: [733-145bb0]
type: [fix]
area: [telegram]

Changed PUT /api/telegram/bot-token to preserve the prior configured token and bot session on a failed start, restoring the previous session if needed. Added regression coverage for failure and retained success coverage.

Verification: pytest -q tests/test_telegram_api.py — blocked during conftest import because httpx is not installed.
