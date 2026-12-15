# Fix leaked URL.revokeObjectURL timers in Generate.test.tsx (#760, attempt 3)

- time: 15:28
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high)
- worktree: content-posting-lab/760-0cadc2
- type: fix
- area: frontend/src/pages/Generate.test.tsx

CI's Vitest run caught two unhandled `TypeError: URL.revokeObjectURL is not a function`
errors from `triggerBlobDownload` (`src/pages/Generate.tsx:179`). The two batch
color-correct download tests restored `URL.revokeObjectURL` to jsdom's `undefined`
in `finally` before the 1000ms `setTimeout` callbacks fired.

Enabled `vi.useFakeTimers({ shouldAdvanceTime: true })` in both download tests,
flushed the 1000ms timers after `cleanup()` while asserting `revokeObjectURL`
calls, restored real timers in `finally` and `afterEach`, and awaited completion
of the second schema-submit poll in the schema params test.
