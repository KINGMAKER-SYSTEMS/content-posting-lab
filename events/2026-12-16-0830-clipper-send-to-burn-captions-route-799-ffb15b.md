# Clipper: fix Send to Burn navigating to a non-existent /burn route

- time: 08:30
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/799-ffb15b
- type: bug fix
- area: frontend/src/pages/Clipper.tsx

`ClipperPage.sendToBurn` called `navigate('/burn')`, a path App.tsx never
maps to a stage, so `activeStage` fell through to `'home'`: after "Use in
Burn" primed the clip selection the user landed on the Home dashboard and
Burn was never shown. Every other caller (`Generate.tsx` twice, `Captions.tsx`
twice, Home.tsx quick actions) already uses `/captions/burn`.

Changed the one line to `navigate('/captions/burn')`. Slideshow.tsx line 456
has the same typo but the issue scopes it out of this sweep.

Test: added `ClipperPage Send to Burn routing` in Clipper.test.tsx. It mocks
`/api/clipper/jobs` with one past job, opens it to reach the results stage,
clicks "Use in Burn", and asserts the router pathname becomes
`/captions/burn` and `burnSelection.videoPaths` holds the clipped path
(`clips/...`). To render the pathname probe it moved `mockFetchWithDownloads`
to module scope (deleting the old describe-local copy unchanged) and added a
shared `LocationDisplay`, the same pattern Generate.test.tsx uses.

Red/green checked: with the fix reverted to `/burn` the new test fails with
`expected '/burn' to be '/captions/burn'`; with the fix it passes.

Verification: `npx vitest run src/pages/Clipper.test.tsx` 3/3 pass;
`npx eslint` on both changed files and `npx tsc -b` clean.
