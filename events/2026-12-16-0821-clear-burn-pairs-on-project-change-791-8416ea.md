# Fix Burn completion banner vanishing after a project switch (attempt 2)

- time: 08:21
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5), AgentsWorld factory run
- worktree: content-posting-lab/791-8416ea
- type: bug fix
- area: frontend/src/pages/Burn.tsx

Attempt 1 gated the "Last burn" banner on a `completionBannerProject` state
that an effect cleared as soon as the banner rendered, so the banner
disappeared on the next render and the existing test "keeps a finished burn
readable after a switch away and back during its poll" failed. Removed that
state; the banner is again gated by `burnResults.project === projectName`
(results are read-only evidence), while the export bar / batch download stays
gated by `exportProject === projectName`, which is cleared on project change.

Verification: `cd frontend && NODE_OPTIONS=--no-experimental-webstorage npx vitest run src/pages/Burn.test.tsx` -> 26 passed; `npx tsc --noEmit -p .` clean.
