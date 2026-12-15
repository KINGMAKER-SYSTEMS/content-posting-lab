time: [14:28] [12-14-26]
agent: [ocean-api]
worktree: [720-decc5c]
type: [test]
area: [backend]

tests/test_scrambler_feed_sync.py: test_sync_accepts_recent_usage_within_staleness_window
now asserts the copied usage.jsonl and origins.json bytes match the source and the
returned byte counts are positive. Added two boundary tests: usage just past
originality.USAGE_STALE_AFTER_S raises FeedSyncRefused and leaves a previous dest feed
byte-identical, and writes nothing when dest is new. Verified by inverting the staleness
comparison in tools/scrambler_feed_sync.py, which makes the recent-usage test fail.
