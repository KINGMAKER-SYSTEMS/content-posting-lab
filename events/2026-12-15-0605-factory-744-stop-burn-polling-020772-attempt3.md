# Resolve Burn.test.tsx merge conflict for stop-burn polling

- time: 06:05
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5)
- worktree: content-posting-lab/744-020772
- type: merge resolution
- area: frontend/src/pages/Burn.test.tsx

Resolved the three conflict hunks in `Burn.test.tsx` by keeping both sides: the `act` import
alongside main's helpers, main's URL-restore lines plus `vi.useRealTimers()` in `afterEach`, and
main's two batch ZIP tests followed by this PR's two fake-timer polling tests. No conflict markers
remain. `npx vitest run src/pages/Burn.test.tsx` passes 8/8 (run with
`NODE_OPTIONS=--no-experimental-webstorage` because Node 26's built-in localStorage breaks jsdom).
