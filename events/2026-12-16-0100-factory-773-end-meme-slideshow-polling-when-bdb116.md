# End slideshow render polling when the job is gone (#773)

- time: 01:00
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5), AgentsWorld factory run
- worktree: content-posting-lab/773-bdb116
- type: fix + tests
- area: frontend/src/pages/Slideshow.tsx, frontend/src/pages/Slideshow.test.tsx

handleMemeRender and handleRender polled forever when GET /api/slideshow/job/{id}
answered `not_found` (a server restart) or a non-OK status. Both loops now treat
not_found and a non-OK poll as terminal: clear the interval, drop the rendering
flag and show an error. A render sequence ref and an active-project ref make a
POST that resolves after a project switch (or after a newer render) start no
poller and write no state. Slideshow.test.tsx covers meme and fan-page
not_found, a 500 poll, and a project change before the POST resolves.
