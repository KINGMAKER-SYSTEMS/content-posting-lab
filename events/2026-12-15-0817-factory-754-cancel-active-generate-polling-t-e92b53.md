# Cancel active Generate polling timers on project switch and unmount

- time: 08:17
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high)
- worktree: content-posting-lab/754-e92b53
- type: bugfix
- area: frontend/src/pages/Generate.tsx

Replaced the module-level `activePolls` Set in `Generate.tsx` with a cancellation map tracking each job's pending `timerId`, `AbortController`, and `cancelled` flag, plus a `stopAllPolling()` helper that clears pending timeouts, aborts in-flight poll fetches, and clears `pollStatus`. Updated `startPolling` to pass the `AbortSignal` and check cancellation before and after awaiting the response and JSON body (and in `catch`), and updated the recovery `useEffect` to abort in-flight recovery and call `stopAllPolling()` on project switch and unmount. Added fake-timer Vitest tests in `Generate.test.tsx` covering project switch before the 2s tick, stale in-flight poll responses resolving after project switch, and unmount cleanup.
