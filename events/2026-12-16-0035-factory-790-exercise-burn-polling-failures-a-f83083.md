# Exercise Burn polling failures and consecutive-error reset (#790)

- time: 00:35
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/790-f83083
- type: tests
- area: frontend/src/pages/Burn.test.tsx

Added fake-timer tests in `Burn.test.tsx` covering `BurnPage`'s `handleBurnAll`
`maxBadPolls` termination across repeated HTTP 503 non-OK responses, rejected
fetch requests, and malformed JSON status payloads, plus consecutive-error reset
recovery (9 mixed failures -> valid running status -> 9 more mixed failures ->
completion at poll 20). Each case asserts exact poll counts, stopped timers with
no further requests, restored `Burn All` availability, and the final burned
artifact after recovery.
