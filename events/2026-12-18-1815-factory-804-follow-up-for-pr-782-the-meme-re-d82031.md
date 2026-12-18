# Meme batch poller stop tests

- time: 18:15
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5), AgentsWorld factory run
- worktree: content-posting-lab/804-d82031
- type: test
- area: frontend/src/pages/Slideshow.test.tsx

The meme batch poller (`handleMemeRender` / `memePollingRef`) already had tests for
not_found, a failing poll, a superseded POST and a stale tick, but none for stopping
on a project switch or unmount, which the fan-page poller already covers. Two tests
now assert that `/api/slideshow/job/{id}` polling stops in both cases. No product
code changed. Verified with `npx vitest run src/pages/Slideshow.test.tsx` (25 passed).
