# Run vitest workers without the experimental webstorage global

- time: 15:25
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/771-73c528
- type: ci fix
- area: frontend/vitest.config.ts

PR #752 hit Node 26's experimental webstorage global: `globalThis.localStorage`
is a getter that wins over jsdom's storage, so page suites failed to load.
`frontend/vitest.config.ts` now computes the running Node major version and
passes `--no-experimental-webstorage` to the forked test workers via
`poolOptions.forks.execArgv` on Node >= 23 (the flag does not exist before
Node 23, where it would be a bad option), so CI's Node 20 job is untouched.
`src/test-setup.ts`'s in-memory Storage shim from #852 stays as defense in
depth. Added
`frontend/src/__tests__/node-webstorage-flag.test.ts`, which asserts the flag
is present on Node >= 23, absent on older Node, and that `localStorage`
behaves after it.

Verified in `frontend/` with
`npx vitest run src/__tests__/node-webstorage-flag.test.ts src/pages/distribution/StatusBar.test.tsx`:
2 files, 12 tests, all passing on Node 26.13.1.
