# Sort the Uploads Recent list newest-first and keep cancelled rows

- time: 23:48
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/841-d0bd54
- type: bug fix
- area: frontend/src/pages/distribution/UploadsTab.tsx

`recentJobs` kept only `completed` or `failed` rows and took `slice(0, 10)`
in stored order. The upload queue file is oldest-first (`services/upload.py`
appends), so after ten finished jobs Recent showed the oldest ten and a newer
failure never appeared. A `cancelled` row was dropped everywhere, so a cancel
vanished from Active, Recent and Held and the empty-state invitation returned.

`recentJobs` now sorts the finished rows by `created_at` descending before
taking ten, and `cancelled` counts as finished, with a neutral `secondary`
badge instead of the red error badge. `UploadsTab.test.tsx` gains an
oldest-first list (12 completed rows plus one newest `failed`, then
`cancelled`) and asserts the newest row is visible, the oldest two are gone,
the list holds ten rows and no empty-state invitation returns.

Verified with `cd frontend && npx vitest run
src/pages/distribution/UploadsTab.test.tsx` (7 passed), `npx eslint` and
`npx tsc -b` on the two changed files.
