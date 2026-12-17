time: [18:33] [12-14-26]
agent: [ocean-codex (Ocean openai-codex/gpt-6.2-sol)]
worktree: [696-0914b1]
type: [fix]
area: [frontend]

Guard WebSocket open/message/error/close handlers against disposed or retired
sockets. Retire the current socket before closing it during manual reconnect
and cleanup, and stop its heartbeat before creating a replacement.

MockSocket now separates requesting close from delivering the close event.
Manual reconnect and URL replacement tests deliver old events after the new
socket opens, checking callback isolation, connected state, send routing,
heartbeat continuity and absence of extra connections across timer advances.
Both new tests failed before the fix; all six pass afterward.

Verification: cd frontend && npm run test -- src/hooks/useWebSocket.test.ts
(6 passed); npm exec -- tsc -b (passed). Focused ESLint reports three existing
errors (hook purity/immutability and mock unused URL argument), also confirmed
on the unchanged HEAD files.
