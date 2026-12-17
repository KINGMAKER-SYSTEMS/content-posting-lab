# Overlapping slideshow polls no longer stick the UI on a stale job

- Time: 22:46 EST (2026-12-17)
- Agent: ocean-glm (Ocean glm/glm-5.4)
- Worktree: /Users/risingtidesdev/factory/worktrees/KINGMAKER-SYSTEMS/content-posting-lab/845-ecdee4
- Branch: factory/845-overlapping-slideshow-polls-stic-ecdee4
- Type: bugfix
- Area: frontend, slideshow polling

## What

`handleRender` and `handleMemeRender` in `frontend/src/pages/Slideshow.tsx`
poll with `setInterval(async () => ..., 1000)`. Interval ticks overlap: a slow
tick started while the job was running could resolve after a newer tick had
already seen a terminal status, called `stopFanPagePolling`/`stopMemePolling`
and shown the success state. The late response passed the render-sequence
check (it belongs to the newest render) and wrote `running` back, leaving the
progress block stuck on a cleared interval.

## Fix

Each poller now numbers its ticks with a local `latestTick` counter. A tick
applies its response only if it is still the newest issued tick, checked both
after the fetch resolves and again after the body is read; reaching a terminal
or failed response bumps `latestTick` so any older in-flight tick stays inert.
The existing project/sequence guards are unchanged.

## Tests

Two new tests in `frontend/src/pages/Slideshow.test.tsx` resolve an older
`running` response after a newer `complete` response and assert the UI stays
on the complete state (no progress block, no extra notifications, no further
polls) — one for the fan-page poller, one for the meme batch poller. Both fail
against the unfixed component (verified by temporarily reverting the fix) and
pass with it.

## Verification

- `npx vitest run src/pages/Slideshow.test.tsx` — 12 passed (was 10 before, 2 failed with the fix reverted).
- `npx tsc -b` — clean.
- `npx eslint src/pages/Slideshow.tsx src/pages/Slideshow.test.tsx` — clean.
