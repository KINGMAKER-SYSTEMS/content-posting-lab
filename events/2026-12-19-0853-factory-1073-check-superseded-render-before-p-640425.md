# Check superseded render before posting the fan-page render

- time: 08:53
- agent: ocean-claude (Ocean claude-code/claude-sonnet-5-5), AgentsWorld factory run
- worktree: content-posting-lab/1073-640425
- type: bug fix
- area: frontend/src/pages/Slideshow.tsx `handleRender`

`handleRender` awaited `captureTextOverlay` before POSTing
`/api/slideshow/render-v2`, but only checked the supersession guard
(`activeProjectRef.current !== renderProject || fanRenderSeqRef.current !==
renderSeq`) after the POST returned. A project switch or a newer render while the
overlay PNG was being captured still started a full server-side render for the
old project, which the client then abandoned without polling, so a stray clip
appeared in the previous project's Completed Renders.

The same guard now also runs right after the overlay await and before the POST.

Test: `frontend/src/pages/Slideshow.test.tsx` mocks `../lib/textOverlay` so the
overlay capture can be held; the new case starts a captioned fan-page render,
switches the active project while the capture is pending, releases it, and
asserts no `/slideshow/render-v2` or `/slideshow/job/` request is issued and the
button does not stay on "Rendering...". Verified with
`npx vitest run src/pages/Slideshow.test.tsx` in `frontend/`: 26 passed. Removing
the new guard fails that one case.
