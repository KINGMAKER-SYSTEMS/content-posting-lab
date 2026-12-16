# Captions: bind scrape start, completion and exports to the originating project

- time: 07:49
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/792-998fe4
- type: bug fix
- area: frontend/src/pages/Captions.tsx

`CaptionsPage` stays mounted while the global project selector changes, and the
socket only depends on `isScraping`/`jobId`. The start payload, the
`all_complete` bookkeeping and both CSV export paths read the live
`activeProjectName`, so starting a scrape in project A and switching to B while
it ran made the backend write A's captions while Download CSV requested B's
export — a 404, or a silent download of an unrelated existing B CSV for the
same username. The table's Export CSV after a switch had the same bug.

Fix: a `scrapeProjectRef` captures `activeProjectName` in `handleStart` and is
the single identity for the run. `onOpen` sends it as the start payload's
`project`, the `all_complete` branch builds `csvExport` and the export/exportCsv
table action build their export URLs from it (falling back to the live
selection only when the ref is unset, which keeps every existing flow and the
render-time guard identical). The table action follows the same binding, so the
export always targets the project that produced the displayed rows.

Verification: added two Captions.test.tsx cases — switching A→B before
`all_complete` (asserting the start payload and both export calls stay on
`project=project-a`) and switching A→B after completion (asserting both export
calls stay on `project=project-a`). With the fix stashed, both new tests fail
on the old code with a B-project URL; with the fix they pass: `npx vitest run
src/pages/Captions.test.tsx` 16/16, `npx tsc -b` clean. Note: eslint on
Captions.tsx reports a pre-existing `react-hooks/refs` error on
`isScrapingRef.current = isScraping` (line ~284), untouched by this change; CI's
frontend job runs only tsc + vitest, no eslint. Local Node 26 vitest fails at
store import (`localStorage`) — a pre-existing toolchain mismatch; tests were
run on Node 20, the version CI uses.
