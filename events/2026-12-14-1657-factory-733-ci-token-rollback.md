time: [16:57] [12-14-26]
agent: [ocean-codex]
worktree: [733-145bb0]
type: [fix]
area: [telegram]

Corrected the startup-order assumption: construct and validate a replacement Bot before closing the active session. Dispose of the replacement if closing fails. Test both an untouched session and restoration after session loss, plus real aiogram malformed-token validation and replacement cleanup. Return/log only fixed failure messages, not raw exceptions.

Verification: .factory-scratch/venv/bin/python -m pytest -q tests/test_telegram_api.py tests/test_telegram_bot_safety.py tests/test_telegram_schedule.py — 44 passed. git diff --check passed.
