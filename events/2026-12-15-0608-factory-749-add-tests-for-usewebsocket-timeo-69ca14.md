# Add tests for useWebSocket timeout, backoff, shouldReconnect, and cleanup (#749)

- time: 06:08
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high)
- worktree: content-posting-lab/749-69ca14
- type: tests
- area: frontend/src/hooks/useWebSocket.test.ts

Added fake-timer unit tests in `frontend/src/hooks/useWebSocket.test.ts` covering
all five previously untested `useWebSocket` lifecycle paths: heartbeat timeout
closing with `(4000, 'heartbeat timeout')` and clearing the interval after 45s
without messages, `shouldReconnect` returning `false` transitioning to
`'disconnected'` with no reconnect timer, exponential reconnect backoff
(`1000 * 2**(attempt-1)` capped at `maxReconnectDelayMs`), hidden-tab 3s minimum
delay, reconnect exhaustion setting `'error'` with
`'Connection lost. Reconnect attempts exhausted.'`, `clearStartPayload()`
suppressing start-payload replay on reconnect, WebSocket constructor failure
handling, and unmount / `url` becoming `null` closing with `(1000, 'cleanup')`
and cancelling pending heartbeat and reconnect timers.
