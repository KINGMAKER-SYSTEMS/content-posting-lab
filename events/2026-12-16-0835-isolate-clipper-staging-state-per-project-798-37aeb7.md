# Isolate Clipper staging state per active project

- time: 08:35
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/798-37aeb7
- type: bug fix + tests
- area: frontend/src/pages/Clipper.tsx, frontend/src/pages/Clipper.test.tsx

Issue #798: `ClipperPage` restored `stagedFiles`, `batchId`, `stage` and
`clipLength` from localStorage only once (a `restored` ref), while CreatePage
keeps the page mounted across project switches. Switching from project A to B
made the persist effect write A's staged files, batch id and stage under
`clipper:staging:B`, clobbering B's draft, and the next process call posted
`project: B` with source paths from A's clips dir (server
`_confined_clip_source` refuses them, or the wrong library is clipped).
`fetchPastJobs` also had a cross-project race: a slow response for A could land
after B's and overwrite the list.

Fix (all in `frontend/src/pages/Clipper.tsx`):

- Extracted the localStorage restore into a module-level `readStagedState`
  helper (same normalization: id de-duplication, id-less legacy rows).
  `initial` is now a `useMemo` on `storageKey` instead of a once-only ref.
- Added a render-scoped project-switch reset: a `projectSwitchKey` ref detects
  a change of `activeProjectName` during render and resets stage, staged
  files, batch id, expanded key, results, past jobs, upload/download/processing
  flags, progress, video-url input and clip length; staging state is restored
  from the new project's key (`processing` still never restores as a stage).
  Declared after all `useState` hooks so the setters exist on the switch
  render.
- `fetchPastJobs` now stamps each request with a `pastJobsRequestId` counter
  and ignores any response that is not the newest request, so a stale reply
  for the old project cannot overwrite the new project's list.
- `frontend/src/pages/Clipper.test.tsx`: two new tests —
  - staging a file in project A, switching the store to project B: B's
    localStorage key stays untouched, no staged files are shown, past jobs are
    refetched for B, and A's draft survives under its own key;
  - a stale past-jobs response for project A arriving after the switch is
    ignored (project B's list stays empty).

Verification (scoped per run rules):

- `cd frontend && npm ci` (node_modules were missing in this worktree).
- `NODE_OPTIONS=--localstorage-file=... npx vitest run src/pages/Clipper.test.tsx`
  → 4 passed (4). Note: this sandbox's Node 26 needs `--localstorage-file` for
  the jsdom `localStorage` global; CI does not need that flag.
- `npx tsc -b` → clean.
- `npx eslint src/pages/Clipper.tsx src/pages/Clipper.test.tsx` → clean.

Left out: none.
