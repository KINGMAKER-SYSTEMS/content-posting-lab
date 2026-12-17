# workflowStore: pin the notification queue rules and the legacy project-name migration

- time: 21:14
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/834-07120e
- type: test
- area: frontend/src/stores/workflowStore.ts

`frontend/src/stores/workflowStore.ts` had no unit test of its own. Page tests
only read the state it produces, so none of the notification queue's rules were
pinned by a failing test. No code changed in the store.

`frontend/src/stores/workflowStore.test.ts` is new (12 tests, `vi.useFakeTimers()`).
The store reads `localStorage` once while the module is evaluated, so each test
seeds storage, calls `vi.resetModules()` and imports the store afresh:

- Dedup: a repeat with the same `type` and `baseMessage` inside
  `DEDUP_WINDOW_MS` rewrites the one entry to `<message> (×N)` (a third repeat
  still matches, because dedup reads `baseMessage` and not the rewritten text);
  a different type or message starts a new entry; a repeat outside the window
  starts a new entry.
- Timers: a collapsed repeat moves `createdAt` to the latest repeat and leaves
  one pending timeout, so the first timeout cannot drop the entry early and it
  goes away one `NOTIFICATION_TTL_MS` after the latest repeat. A lone entry
  expires at its TTL.
- Cap: the sixth notification evicts the oldest and clears its timeout
  (`vi.getTimerCount()` is 5 afterwards), keeping the order of the rest.
- `removeNotification` clears the timer, is a no-op for an unknown id, and
  leaves the surviving entries to expire on their own schedule.
- Migration: a stored `activeProject` JSON `{name: 'x'}` becomes
  `activeProjectName='x'` and removes the legacy key; the current
  `activeProjectName` key wins over a leftover legacy value; a malformed value
  and a value with no usable `name` are removed without throwing.

Each rule was checked by breaking the store one line at a time (window check,
the two `clearTimeout` calls in `addNotification`, the one in
`removeNotification`, the cap loop, the legacy `removeItem`): every version
failed exactly the test that pins it, and the store was restored byte for byte.

Checked with `cd frontend && npm run test -- src/stores/workflowStore.test.ts`
(12 passed), `npx eslint src/stores/workflowStore.test.ts` and
`npx tsc --noEmit -p tsconfig.app.json`. This worktree had no
`frontend/node_modules`; they were installed with `npm ci` from the committed
lockfile. The shell's default Node (26) exposes no `localStorage`, which the
jsdom environment needs, so the run used Node 20, the version `tests.yml` uses.
