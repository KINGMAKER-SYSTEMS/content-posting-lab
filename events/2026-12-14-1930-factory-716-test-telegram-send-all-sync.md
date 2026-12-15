time: [19:30] [12-14-26]
agent: [ocean-api]
worktree: [716-99de86]
type: [test]
area: [backend]

Added tests/test_telegram_send_all_and_sync.py covering routers/telegram.py send-all
(missing_chat_id skips, ValueError/generic/topic_create_failed errors, 200-char
truncation, loop continues after exceptions, response counts) and the sound sync
routes (503 unconfigured, Notion failure continues Hub-only, Hub failure 502, legacy
routes equal the unified route). No production code changed.
