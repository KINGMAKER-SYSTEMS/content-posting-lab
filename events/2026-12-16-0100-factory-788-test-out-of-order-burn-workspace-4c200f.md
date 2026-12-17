# Test out-of-order Burn workspace loads across project switches (#788)

- time: 01:00
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/788-4c200f
- type: fix + tests
- area: frontend/src/pages/Burn.tsx (loadData, loadBatches), frontend/src/pages/Burn.test.tsx

`loadData` captured `activeProjectName`, fetched four resources and published
them unconditionally. Its effect had no cancellation or generation guard, so
when project A's request settled after a switch to project B, A's videos,
caption sources, fonts and batches replaced B's workspace (or A's rejection
cleared it and raised an error) while later submissions used B. The same held
for `loadBatches` after a burn.

Both loads now take a generation from one `loadGenRef`. A completion or
failure whose generation is not the current one publishes nothing, clears
nothing and does not touch `isLoading`; the newer load owns the loading flag.
`cd frontend && npm run test -- src/pages/Burn.test.tsx` adds four
deferred-response tests (a `makeProjectFetcher` helper settles each load round
by hand): B resolves then A resolves, B resolves then A rejects, A resolves
before B lands, and a burn submitted after the race goes to project B. All
four fail on the unguarded code and pass with the guard.
