# Create: sub-tab mounting and badge tests

- time: 17:41
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/820-1e6444
- type: test coverage
- area: frontend/src/pages/Create.test.tsx

`Create.tsx` mirrored `CaptionsStage.tsx` (lazy mount from the `visited` set,
`display: none` for visited-but-inactive tabs, conditional badges) but had no
test file. One new file, `frontend/src/pages/Create.test.tsx` (4 cases, no
change to the component), pins the behaviour the issue names, with
`./Generate`, `./Clipper`, `./Recreate` and `./Slideshow` mocked to test ids and
the store driven through `useWorkflowStore.setState`:

- Lazy mount and retention. From `/create` only Generate is in the document.
  Visiting Clipper, Recreate and Slideshow mounts each one and hides the
  earlier ones with `display: none`; returning to Generate shows the same
  element instance that was mounted at the start, so in-progress generation
  state survives the round trip.
- Direct entry. `/create/clipper` mounts Clipper only; Generate is not in the
  document until its tab is clicked, and Clipper then stays mounted hidden.
- Badges. With nothing running neither Generate nor Recreate carries a badge.
  Setting `videoRunningCount: 2` and `recreateJobActive: true` shows `2` on
  Generate as a `default` badge and `LIVE` on Recreate as a `success` badge
  (read from the Badge's own `data-variant`); setting both back shows neither
  badge again.

Checked with `cd frontend && npx vitest run src/pages/Create.test.tsx`
(4 passed), `npx eslint src/pages/Create.test.tsx` and `npx tsc -b` (both
clean). The store updates are wrapped in `act` because they happen outside a
React event; without it the badge assertions read the pre-update render.
