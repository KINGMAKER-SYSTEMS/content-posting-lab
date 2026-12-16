# Burn: keep finished burn results and recover batches across project switches (#788 third review)

- time: 02:25
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/788-4c200f
- type: fix + tests
- area: frontend/src/pages/Burn.tsx (handleBurnAll, loadData, loadBatches, results panel), frontend/src/pages/Burn.test.tsx

Third Codex review of the out-of-order Burn workspace guard. Both findings
were correct (each was listed twice).

- **Finished burn results survive a project switch.** A burn started in A and
  still polling when the operator switched to B and back published its
  completed pairs into `pairs`, but the switch had already cleared
  `pairsProject`, so the workspace showed "Done! 1/2 burned." beside
  "No Pairs Yet". `handleBurnAll` now also records the completed pairs with
  their project and batch id (`burnResults`). When that project shows none
  of its own previews, a read-only results card lists each clip as burned or
  with its error text, and the batch id. It never feeds `usablePairs`, so
  `Burn All` stays unavailable until the operator aligns again; a new
  alignment in that project clears the card.
- **Batch list recovered when the newer refresh fails.** The batch owner is
  now also kept in a ref so an in-flight load reads the current owner. When a
  batch-only refresh (a rename) was issued during a full reload and the
  project shows none of its own list (the operator switched away and back,
  which cleared it), the reload publishes its batch read as a stand-in; the
  refresh replaces it when it lands, and a failed refresh leaves that real
  list instead of `No batches yet`. A failed batch-only refresh no longer
  clears anything.

Two new deferred-response tests cover the burn finishing after a switch away
and back during its poll, and the failed rename refresh after a switch back;
each fails with its guard removed (checked by mutation). The existing
"switch away and back" batch test now expects the stand-in list. `makeProjectFetcher`
records each overlay submission's batch id.

Verified with `cd frontend && npm run test -- src/pages/Burn.test.tsx` (22
passed) and `npx tsc -b`, under Node 20, which CI uses; the local Node 26
cannot load the jsdom environment for this suite. `npx eslint` on the two
files shows only the pre-existing `prefer-const` error (`captions` in
`handleAlignPreview`) that is on main unchanged; eslint is not in the CI gate.
