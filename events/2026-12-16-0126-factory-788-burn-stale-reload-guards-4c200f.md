# Burn stale project reloads and batch refresh generations (#788 follow-up)

- time: 01:26
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/788-4c200f
- type: fix + tests
- area: frontend/src/pages/Burn.tsx (loadData, loadBatches, handleRenameSourceFolder), frontend/src/pages/Burn.test.tsx

Review follow-up to the out-of-order Burn workspace guard.

- A folder rename started in project A and completing after a switch to B
  called its captured `loadData`, which took a newer generation than B's
  in-flight load and let A's workspace win. `loadData`, `loadBatches` and the
  rename handler now compare the project they were issued for with the store's
  current `activeProjectName` (read at call time, not from render state) and
  return before advancing a generation or publishing.
- `loadBatches` shared `loadData`'s generation, so a batch rename landing
  mid-refresh cancelled the full load and left `isLoading` on. Batch-only
  refreshes now keep their own `batchGenRef`; a full load publishes its batch
  list only when no batch refresh landed meanwhile, and a batch refresh
  landing after a full load still shows the renamed batch.
- The loading-guard test now starts from a populated workspace with a folder
  already selected, so `Align & Preview` can only be disabled by `isLoading`.

Five new deferred-response tests cover those paths; each fails with its guard
removed. Verified with `cd frontend && npm run test -- src/pages/Burn.test.tsx`
(17 passed) under Node 20, which CI uses; the local Node 26 cannot load the
jsdom environment for this suite.
