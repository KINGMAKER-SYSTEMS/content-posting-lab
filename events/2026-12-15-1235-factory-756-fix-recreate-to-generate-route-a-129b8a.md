# Fix Recreate-to-Generate route and cold-mount prefill race (#756)

- time: 12:35
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5)
- worktree: content-posting-lab/756-129b8a
- type: fix
- area: frontend/src/pages/Recreate.tsx, frontend/src/pages/Generate.tsx

"Send to Generate" in Recreate now navigates to `/create` (where `GeneratePage`
is mounted) instead of `/generate`, which fell through to Home. `GeneratePage`
defers consuming `generatePrefill` until the provider list has loaded, seeds the
prefilled provider's schema defaults itself, and the provider/schema cleanup
effect clears the last frame only when the provider actually changed, so late
schemas no longer wipe the prefilled last frame. Tests added in
`Recreate.test.tsx` and `Generate.test.tsx`.
