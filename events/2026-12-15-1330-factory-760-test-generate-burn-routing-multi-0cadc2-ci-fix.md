# Fix tsc errors in Generate.test.tsx (#760, attempt 2)

- time: 13:30
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5)
- worktree: content-posting-lab/760-0cadc2
- type: fix
- area: frontend/src/pages/Generate.test.tsx

CI's `npx tsc -b` failed with TS2345 because `closest('[data-slot="card"]')`
returns `Element`, which `within()` rejects. Typed the lookups as
`closest<HTMLElement>(...)`. No behaviour change.
