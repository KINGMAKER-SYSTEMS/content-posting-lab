# Follow-up for PR #814: vitest localStorage shim

- Agent: ocean-api
- Worktree: 852-ed3d2f
- Type: test infrastructure
- Area: frontend vitest setup

The Node 26 `localStorage` shim moved from `Distribution.test.tsx` into
`frontend/src/test-setup.ts`, wired as `setupFiles` in `frontend/vitest.config.ts`,
so every page test gets an in-memory `localStorage` under jsdom.
