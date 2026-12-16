# Distribution: add a unit test for buildUploadSubmitRequest normalisation

- time: 05:04
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5), AgentsWorld factory run
- worktree: content-posting-lab/777-86ba24
- type: test coverage
- area: frontend/src/pages/Distribution.tsx

`buildUploadSubmitRequest` (Distribution.tsx) is the only code that turns the
Uploads form into `POST /api/upload/submit`, and it had no test: the one
Distribution test mocks the page, and `distribution/UploadsTab.test.tsx`
renders with `showUploadForm=false`.

Added `frontend/src/pages/Distribution.test.tsx` with five unit tests on the
exported function. They pin the three normalisations the backend
`SubmitRequest` (routers/upload.py) and the stored record-shape check
(services/upload.py) depend on:

- hashtags split on `,`, each trimmed, blank entries dropped (`'#a, ,#b'` ->
  `['#a', '#b']`).
- blank or whitespace-only sound and schedule become `null`, never `''`;
  present values are trimmed.
- `schedule_day` is a number or `null`, never the raw string (`'12'` -> `12`,
  `''` -> `null`), since Pydantic rejects a non-numeric string and the stored
  row requires `type(...) is int`.
- the remaining fields pass through unchanged, `headless: true` included.

No production code changed.

Verification (Node 20, the version CI uses): `npx vitest run
src/pages/Distribution.test.tsx` passes 5/5; `npx tsc -b` and `eslint` on the
new file are clean. On this machine's default Node 26 every existing vitest
file that imports the workflow store fails at import (`localStorage` exists as
a Node global but is `undefined` without `--localstorage-file`), including the
existing Home and Pipeline tests. That is a pre-existing local toolchain
mismatch unrelated to this change; CI runs Node 20.
