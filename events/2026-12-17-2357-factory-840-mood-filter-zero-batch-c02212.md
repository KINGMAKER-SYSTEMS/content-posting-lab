# Cap the meme batch to the filtered caption count, including zero

- time: 23:57
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/840-0bd0b0
- type: bug fix
- area: frontend/src/pages/Slideshow.tsx

`effectiveBatchSize` capped with `filteredCaptions.length || batchSize`, so a
selected caption source whose mood filter matched nothing (length 0) fell back
to the full batch size: the screen said "0 captions available" while the render
button still offered the whole batch. The cap is now
`selectedCaptionSource ? filteredCaptions.length : batchSize`, so a selected
source always caps to its filtered count, including 0; `canRenderMeme` already
required `effectiveBatchSize > 0`, so the render button now disables itself and
`handleMemeRender`'s guard stops the POST. The pre-existing caption-source/mood
fixtures in `Slideshow.test.tsx` were extended with a no-match case (button
disabled, "Render 0 Memes", no `/slideshow/render-meme` POST even after a click)
and a partial-match case (capped at the matching count with the "Capped to"
warning). Verified with `npx vitest run src/pages/Slideshow.test.tsx`: 12/12.
