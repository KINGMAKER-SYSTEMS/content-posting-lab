# Home: project create and delete flow tests

- time: 17:41
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/822-a27866
- type: test coverage
- area: frontend/src/pages/Home.test.tsx

`Home.test.tsx` covered only the summary cards and one pipeline badge, so the
project mutations in `frontend/src/pages/Home.tsx` had no test. No product code
changed; the suite grew from 3 to 10 cases:

- Create. Entering `"  new-campaign  "` POSTs `/api/projects` with the trimmed
  `{ name: "new-campaign" }`, activates the created project, shows the success
  notification, closes and clears the inline create row, and dispatches
  `projects:changed`. A whitespace-only name sent through the input's Enter
  handler (the Create button is disabled for a blank name) sends no POST and
  records no notification. A failed POST notifies the error and leaves the
  project list, active project and stats untouched.
- Delete. The confirm modal is reachable only from the expanded "All Projects"
  list, so both delete cases start with two projects. Deleting the active
  project sends `DELETE /api/projects/second%20one` and clears
  `activeProjectName` (recorded with a store subscription, because the
  `projects:changed` reload immediately selects the remaining project again);
  deleting a non-active project never clears it.
- Delete failure. The error is notified and the list, active project and stats
  stay intact, but the confirm modal still closes: `handleDelete`'s
  `finally { setProjectToDelete(null) }` runs even when the DELETE failed, and
  the test states that explicitly.
- The `projects:changed` listener effect reloads the project list when another
  surface dispatches the event.

`fetchMock` keeps its default answers; each mutation test installs a small
stateful mock so a reload after a mutation reflects what the server kept.

Checked with `cd frontend && npx vitest run src/pages/Home.test.tsx` (10 passed)
and `npx tsc -b` on the frontend. This host runs Node 26, where the global
`localStorage` is unavailable unless `--localstorage-file` is passed, so the
run used `NODE_OPTIONS=--localstorage-file=<tmp>`; CI uses Node 20 as before.
