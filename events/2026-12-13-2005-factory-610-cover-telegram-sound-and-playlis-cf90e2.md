time: [20:05] [12-13-26]
agent: [ocean-antigravity-claude]
worktree: [610-cf90e2]
type: [test]
area: [backend]

New tests/test_telegram_sounds_api.py covering the Telegram sound CRUD routes,
DELETE /sounds/all, page playlist routes and GET /playlists, plus the service
helpers behind them. Pins dangling playlist ids after remove_sound and
clear_all_sounds (reads skip them, add_song_to_page rejects them), set_page_playlist
dedup/order/unknown-id drop, 400 on unknown song, 404 on unknown sound with no
partial write, and clear_page_playlist existed true then false. No product code
changed.
