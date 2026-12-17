# Pages: library assignment and clip move tests

- time: 18:10
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/819-08bdd6
- type: test coverage
- area: frontend/src/pages/Pages.test.tsx

`Pages.tsx` had no test file although it is the only page that reassigns a
page's library (`assignProject`) and moves clips between libraries
(`moveClip`). One new file, `frontend/src/pages/Pages.test.tsx` (6 cases),
stubs `fetch` the way `Home.test.tsx` does and changes no product code:

- Library assignment. Choosing "none (page goes dark)" posts
  `{ project: null }`. A 500 from `POST /api/pages/{id}/project` raises the
  server's own text as an error notification, never reports "Library switched",
  and does not refetch pages or content (those reloads run only on success).
- Clip moves. A 500 from `POST /api/pages/{id}/clips/move` notifies an error,
  and the `finally` clears `movingClip` so the select is enabled again and
  reads "Move to…" rather than "Moving…".
- Content loading. A failed `loadContent` shows the server's error text in the
  banner and clears the previous page's clips and Library select; a later
  successful load clears the banner again.
- Escaping. Both POST URLs and the content URL carry the page id through
  `encodeURIComponent` (the fixture id is `page/one & two`).

Checked by running the file and mutating the code under test: dropping the
`|| null`, unescaping either id, dropping `setMovingClip(null)`, keeping the old
content, dropping `setError(...)`, dropping `setError(null)` and moving either
success toast ahead of its awaited POST each made the file fail; restored, all
six pass. `tsc -b` and `eslint` on the file are clean.

Note for anyone running this on the studio Mac: the Homebrew `node` is v26,
whose built-in `localStorage` is not the DOM one and makes every jsdom test
fail at import in `workflowStore.ts`. CI uses Node 20; run vitest under that.
