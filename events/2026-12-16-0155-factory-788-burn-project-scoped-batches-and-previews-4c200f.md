# Scope Burn batches and previews to their project (#788 second review)

- time: 01:55
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/788-4c200f
- type: fix + tests
- area: frontend/src/pages/Burn.tsx (batch list, aligned previews, Burn All), frontend/src/pages/Burn.test.tsx

Second Codex review of the out-of-order Burn workspace guard. All four
findings were correct; the first three were duplicates listed twice.

- **Batch list scoped to its project.** The batch list now records the
  project it was loaded for (`batchesProject`); the sidebar shows it only
  while that is the active project, and a project switch clears it at once.
  A rename's batch-only refresh that settles during another project's reload
  no longer leaves the earlier project's download and rename controls on
  screen. `loadData` sets the owner when it publishes its own batch list.
- **Stale previews invalidated.** Aligned previews carry paths relative to
  their project, so they record that project too (`pairsProject`). A folder
  rename that completes after a switch away no longer rewrites or keeps
  them: when the operator returns, the renamed folder shows, the previews
  are gone and `Burn All` is not offered until they align again, instead of
  submitting old paths the backend would 404. `handleBurnAll` and `hasPairs`
  read the project-scoped list.
- **Failed batch-only refresh keeps the last valid list.** It no longer
  clears the list; it still supersedes an older full load's batch read, so
  an overlapping workspace refresh cannot replace a valid list with the
  stale one or with `No batches yet`.
- **`switchToProjectB` wrapped in `act`** so the store update that the
  mounted page subscribes to no longer logs an unwrapped-update warning.

Three new deferred-response tests cover the batch list across a switch away
and back, the failed batch-only refresh, and the stale previews after a
rename away. The `act` warning is gone from the focused run.

Verified with `cd frontend && npm run test -- src/pages/Burn.test.tsx`
(20 passed) and `npx tsc -b`, both under Node 20, which CI uses; the local
Node 26 cannot load the jsdom environment for this suite. `npx eslint` on the
two files shows one pre-existing `prefer-const` error (`captions` in
`handleAlignPreview`) that is on main unchanged and is not part of this
change; eslint is not in the CI gate.
