# Guard Pipeline runSetup against non-OK responses (#755)

- time: 07:50
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5)
- worktree: content-posting-lab/755-2165e1
- type: fix
- area: frontend/src/pages/Pipeline.tsx, frontend/src/pages/Pipeline.test.tsx

`runSetup` now reads the response as text and parses it safely. It stores
`setupResult` only when the body has an object `steps`. Any other body (a 404
`{"detail"}` or a non-JSON 502) raises an error notification with the HTTP status
and a scrubbed, truncated detail. The drawer also reads `setupResult.steps ?? {}`.
New `Pipeline.test.tsx` covers the 404, the 502 and a valid result.
