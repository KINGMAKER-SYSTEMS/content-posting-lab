# Fix the mood-filter test's findByRole call

- time: 05:01
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: content-posting-lab/840-0bd0b0
- type: bug fix
- area: frontend/src/pages/Slideshow.test.tsx

CI's `npx tsc -b` failed on the new helper: `findByRole` takes the role, the
query options, and the wait options (1–3 arguments). The call passed an extra
empty object before `{ timeout: 4000 }`. The timeout now sits in the third
argument. The batch-size cap in `Slideshow.tsx` is unchanged.
