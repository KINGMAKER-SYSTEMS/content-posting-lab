# Check DELETE response status before mutating Clipper and Generate history state

- time: 09:05
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/800-441d8e
- type: bug fix + tests
- area: frontend/src/pages/Clipper.tsx, frontend/src/pages/Generate.tsx (+ tests)

Issue #800: `fetchApiResponse` is a bare `fetch`, so a 4xx/5xx DELETE still
resolved normally. Both `deletePastJob` in `Clipper.tsx` and `clearHistory`
in `Generate.tsx` treated that as success: they emptied local state even when
the server kept the job/prompt history, and the data reappeared on the next
fetch (the UI lied about deletion).

Fix (small, matches the existing `handleRenameJob` pattern):

- `Clipper.tsx` `deletePastJob`: throws on `!resp.ok` (caught by the existing
  handler → `Failed to delete job` error notification), so `setPastJobs`
  filter, result-clip clearing and the ingest-stage drop-back run only after a
  real 2xx. Also wraps the caller-supplied job id in `encodeURIComponent` in
  both `deletePastJob` and `downloadAll` (clipper job ids are directory names
  callers can supply; `/`, spaces and `?` previously broke or redirected the
  URL).
- `Generate.tsx` `clearHistory`: same `!resp.ok` throw, wrapped in
  try/catch → `Failed to clear prompt history` notification; `promptHistory`
  state is left unchanged on failure.

Tests (both mock the failure and the success path):

- `frontend/src/pages/Clipper.test.tsx`: DELETE `/api/clipper/jobs/…`
  returning 500 asserts the job row stays listed, an error notification is
  raised, and the DELETE URL carries `encodeURIComponent`'d id
  (`cl_500%2Fspecial%20id`); the success case asserts removal plus the encoded
  URL.
- `frontend/src/pages/Generate.test.tsx`: DELETE `/api/video/prompts`
  returning 500 asserts `promptHistory` entries stay rendered and the error
  notification fires; the success case asserts the history clears.

Verification: `npx vitest run --config vitest.local.config.ts
src/pages/Clipper.test.tsx` (4 passed) and `... src/pages/Generate.test.tsx`
(17 passed). Note: this machine's Node 26 + jsdom 28 leaves
`window.localStorage` undefined under vitest 2.1.9, breaking store creation
for every page test; a temporary untracked `vitest.local.config.ts` +
`vitest.local-setup.ts` shim (a `Map`-backed localStorage) was used to run
these files locally. CI's vitest run does not need it. The shim files were
removed after testing; `npx eslint` on the four touched files shows only the
pre-existing Generate.tsx errors already on base.
