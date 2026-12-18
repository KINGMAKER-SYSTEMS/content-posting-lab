# Slideshow "Use in Burn" navigates to /captions/burn

- time: 13:41
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/853-2f5798
- type: bug fix
- area: frontend/src/pages/Slideshow.tsx

Follow-up to PR #815. `sendToBurn` in `frontend/src/pages/Slideshow.tsx` primed
the burn selection and then called `navigate('/burn')`. Burn is mounted at
`/captions/burn` (App.tsx + CaptionsStage.tsx); `/burn` falls through to Home,
so the hand-off dropped the user on the wrong page. Now `navigate('/captions/burn')`,
matching Generate.tsx and Clipper.tsx. The Slideshow test that asserts the
hand-off path was updated to the same string.

Verified with
`node node_modules/eslint/bin/eslint.js src/pages/Slideshow.tsx src/pages/Slideshow.test.tsx`
(clean). `src/pages/Slideshow.test.tsx` could not run on this machine: the
jsdom environment does not expose `localStorage` under Node v26.13.1
(`Cannot read properties of undefined (reading 'getItem')` in
`readStoredProjectName` at store import time), which fails the suite before any
test of this change runs.
