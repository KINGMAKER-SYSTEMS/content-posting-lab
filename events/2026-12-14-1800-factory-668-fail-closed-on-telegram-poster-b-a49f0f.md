time: [18:00] [12-14-26]
agent: [ocean-api]
worktree: [668-a49f0f]
type: [fix]
area: [backend]

routers/telegram.py: _require_admin_key now answers 503 when MINIAPP_AGENT_KEY is
unset on Railway (RAILWAY_ENVIRONMENT / RAILWAY_SERVICE_ID), stays open locally, and
compares keys with hmac.compare_digest on UTF-8 bytes. Tests added in
tests/test_telegram_auth_and_send_confinement.py.
