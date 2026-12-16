# Burn tests: resolve merge conflict with latest main (poll-hardening tests)

- time: 02:40
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/788-4c200f
- type: merge-conflict resolution + verification
- area: frontend/src/pages/Burn.test.tsx

The PR branch for #788 (out-of-order Burn workspace loads) conflicted with
main, which had landed a poll-hardening change to the same file first. The
only conflicted file was `frontend/src/pages/Burn.test.tsx` (Burn.tsx merged
cleanly).

Resolution keeps both sides in full:

- Kept main's four added tests plus the `renderAlignedPairAndStartBurn`
  helper (stop after 10 consecutive HTTP-error / rejected-fetch / malformed
  JSON status responses; reset of the failure counter by an in-progress
  `burning` status and recovery to completion).
- Kept the PR's full `describe('out-of-order workspace loads across a project
  switch')` suite (all 13 tests: workspace/assets/selection ownership on late
  A responses, stale-refresh loading guard, folder/batch rename guards,
  full-refresh vs batch-refresh ordering, finished-burn readability after
  switch away and back, reload's batch list standing in on refresh failure).
- Removed all three conflict markers; the main-side block now closes its test
  with `});` and the PR-side block opens after it.

Verification (scoped to the resolved file only, per the run rules):

- `cd frontend && NODE_OPTIONS="--localstorage-file=<scratch>/node-localstorage" npx vitest run src/pages/Burn.test.tsx --reporter=basic`
  → 26 passed (26), 0 failed. (The `NODE_OPTIONS` flag is only a local
  jsdom/localStorage quirk of Node 26 on this host; CI does not need it.)
- No other files touched; no git add/commit/checkout performed.
