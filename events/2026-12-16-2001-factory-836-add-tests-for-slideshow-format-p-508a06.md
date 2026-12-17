# Slideshow: format-preset and Send to Burn tests

- time: 20:01
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/836-508a06
- type: test coverage
- area: frontend/src/pages/Slideshow.test.tsx

`Slideshow.test.tsx` covered only the Block 2 video picker and the two render
pollers, so the format-preset and Burn hand-off paths of `Slideshow.tsx` had no
test. No product code changed; the file grew from 10 to 19 cases.

- Save. `handleSaveFormat` POSTs `/api/slideshow/formats` with the trimmed
  `name` and a config that differs by mode: meme sends `caption_source`,
  `caption_mood` and `batch_size` and no `b1_caption`/`block2`; fan-page sends
  `b1_caption`, `b1_font_file`, `b1_font_size`, `b1_text_x`, `b1_text_y` and
  `block2` and no `caption_source`/`batch_size`. Both assert the full config,
  including the shared `images`/`duration`/`shuffle_speed`/`audio`.
- Save failure. A 500 keeps the save form open with the typed name intact and
  notifies the error; the form closes only on success.
- Load. `handleLoadFormat` applies a stored meme preset (images, duration,
  shuffle speed, caption source, mood, batch size) and a stored fan-page preset
  (mode switch, caption, font size, position, block 2, audio) to the live
  controls and summary. A preset whose saved `audio` is not a string clears the
  selected audio and the mood.
- Delete. `handleDeleteFormat` sanitizes the name before DELETE:
  `Launch Teaser (v2)` goes out as
  `/api/slideshow/formats/Launch_Teaser__v2_?project=project`.
- Use in Burn. After a batch completes with two outputs, `Use in Burn` primes
  `burnSelection` with `videos/slideshow/meme-0.mp4`,
  `videos/slideshow/meme-1.mp4` and the caption source, then navigates to
  `/burn`. When every item failed there is no button, the store is untouched and
  the page stays. The `'No videos to send.'` branch itself is unreachable from
  the UI, because the button renders only when `memeOutputs.length > 0`; the
  test states the guard's observable contract instead.

The page's `<Label>` elements have no `for`/`id`, so number inputs are located
by their current value (`numberInputWithValue`). Navigation is observed with a
`useLocation` probe, since the test router has no `/burn` route to unmount the
page.

Checked with `cd frontend && npm run test -- src/pages/Slideshow.test.tsx`
(19 passed), `npx eslint src/pages/Slideshow.test.tsx` and `npx tsc -b`.
