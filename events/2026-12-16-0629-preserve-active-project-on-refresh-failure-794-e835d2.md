# Keep the active project when a projects refresh fails

- time: 06:29
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/794-e835d2
- type: bug fix + tests
- area: frontend/src/App.tsx, frontend/src/App.test.tsx

Issue #794: `fetchProjects` in `App.tsx` called `setProjects([])` on any
network/non-2xx/JSON error and set `projectsLoaded=true` in a `finally`, so the
selection reconciliation effect treated a failed fetch as authoritative
evidence that no projects exist and cleared the active project — including on
a transient `projects:changed` refresh failure after a good initial load.

Fix (small, behavioral flip only):

- `frontend/src/App.tsx` `fetchProjects`: moved `setProjectsLoaded(true)`
  into the success path only; the catch no longer empties the list, it just
  reports the error notification and leaves the last successful `projects`
  state and `projectsLoaded` untouched. A failed refresh now keeps both the
  list and the active selection; a failed first load keeps
  `projectsLoaded=false`, so reconciliation still never runs against
  unverified data.
- `frontend/src/App.test.tsx`: added a `projectsErrorStatus` knob to the
  fetch mock so the next `/api/projects` call can return an HTTP error, and
  two tests in `App startup and active project recovery`:
  - failed `projects:changed` refresh after a successful load of project A →
    A stays selected (store + localStorage + selector shows A);
  - successful refresh returning `[]` → active project still clears
    ("Select project" placeholder shows).

Verification (scoped per run rules):

- `cd frontend && npm ci` (node_modules were missing in this worktree).
- `cd frontend && npx vitest run src/App.test.tsx` → 17 passed (17).
- `cd frontend && npx tsc -b` → clean.
- `npx eslint src/App.tsx src/App.test.tsx` → 0 errors; the one
  `exhaustive-deps` warning in `App.tsx` pre-exists on main (verified via
  `git stash`), untouched by this change.

Left out: none.
