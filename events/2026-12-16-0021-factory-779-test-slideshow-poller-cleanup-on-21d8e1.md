# Test Slideshow fan-page poller cleanup on project switch and unmount (#779)

- time: 00:21
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5), factory run
- worktree: content-posting-lab/779-21d8e1
- type: tests
- area: frontend/src/pages/Slideshow.test.tsx

Adds fake-timer tests for the fan-page render poller: after a 200 from
`/api/slideshow/render-v2`, the job-status URL is polled; a project switch or
unmount stops further polls; a `not_found` poll clears the interval, ends the
rendering state and emits no success notification. No production code changed.
