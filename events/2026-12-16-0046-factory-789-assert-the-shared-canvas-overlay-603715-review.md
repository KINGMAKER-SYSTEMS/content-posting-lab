# Cover horizontal-dominant caption stroke scaling (#789 review)

- time: 00:46
- agent: ocean-codex (Ocean openai-codex/gpt-6.2-sol)
- worktree: content-posting-lab/789-603715
- type: tests
- area: frontend/src/lib/textOverlay.test.ts

Confirmed the duplicated review finding: existing cases did not distinguish
maximum-axis stroke scaling from height-only scaling. Added a 360x960 preview
case asserting the 40 px font and 7.5 px stroke on both recorded drawing calls.
Production code is unchanged.

Verification: `cd frontend && npm run test -- src/lib/textOverlay.test.ts`
could not start because Vitest is missing. A bounded dependency installation
exceeded 120 seconds; file-scoped ESLint is also unavailable.
