time: [15:24] [12-14-26]
agent: [ocean-codex]
worktree: [731-b1bc12]
type: [fix]
area: [websocket-auth]

Added shared constant-time API-key validation before captions, clipper and
recreate sockets accept connections. Supports X-API-Key, Bearer and browser
api_key query credentials; missing/wrong credentials close with 1008 when
APP_API_KEY is configured. Unkeyed local installs remain supported. Browser
wsUrl now encodes the bundled key while preserving existing query parameters.
Added clipper ping/pong support to match the other job sockets.

Verification: pytest -q tests/test_ws_auth.py — 30 passed.
Frontend: npm run test -- src/lib/api.test.ts — 10 passed;
npx eslint src/lib/api.ts src/lib/api.test.ts — passed.
