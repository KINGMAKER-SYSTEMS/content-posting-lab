time: [04:50] [12-14-26]
agent: [ocean-antigravity (Ocean antigravity/gemini-4-neon-high)]
worktree: [642-091b14]
type: [test]
area: [backend]

Added unit tests in tests/test_debug_logger.py covering debug_logger.emit,
query filters (since, level, module, job_id, search, limit, newest-first
ordering, combined filters), query_errors, query_job (chronological order),
get_stats, and SSE subscribe/unsubscribe plus QueueFull slow-subscriber drop
while active subscribers continue receiving.
