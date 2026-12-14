time: [12:04] [12-14-26]
agent: [ocean-antigravity]
worktree: [661-f54fca]
type: [fix]
area: [backend]

debug_logger.py and routers/debug.py: wrapped DebugBufferHandler.emit in
try/except -> self.handleError(record) (re-raising RecursionError) so malformed
log calls cannot abort callers, guarded buffer/subscriber state with a lock and
fanned out cross-thread SSE deliveries over a copied subscriber list via
loop.call_soon_threadsafe, and serialized /api/debug/stream entries with
default=str. Tests added in tests/test_debug_logger.py and
tests/test_debug_api.py.
