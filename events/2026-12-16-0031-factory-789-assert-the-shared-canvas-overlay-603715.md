# Assert shared canvas caption drawing (#789)

- time: 00:31
- agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
- worktree: content-posting-lab/789-603715
- type: tests
- area: frontend/src/lib/textOverlay.test.ts

Added a deterministic font-dependent measuring context that records stroke/fill
operations and their active styles. Tests assert the 1080x1920 PNG export,
wrapping, explicit and blank newlines, exact centered line coordinates,
nondefault preview scaling, custom/default colours and stroke widths,
horizontal edge clamping, and whitespace-only early return without drawing.
Production rendering is unchanged.

Verification attempted: `cd frontend && npm run test -- src/lib/textOverlay.test.ts`
and file-scoped ESLint. Neither could start because frontend dependencies are
absent. Two `npm ci --no-audit --no-fund` attempts timed out without completing.
