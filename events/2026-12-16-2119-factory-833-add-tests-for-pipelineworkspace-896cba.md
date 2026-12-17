# PipelineWorkspace: test the upload flow and fix the shared multi-file upload state

- time: 21:19
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/833-896cba
- type: test + bugfix
- area: frontend/src/pages/PipelineWorkspace.tsx

`PipelineWorkspace.tsx` had no test beyond the App route stub, so its whole
upload path (`handleUpload`: presign, XHR PUT to R2, refresh) was unverified.
The file input is `multiple`, but `onFilePicked` started one `handleUpload`
per file while all of them shared a single `uploading` boolean and one
`uploadProgress` pair, so the first file to finish set `uploading=false` and
cleared the progress line while the others were still in flight.
`progressPct` also divided by `r2.target` with no guard.

- `frontend/src/pages/PipelineWorkspace.test.tsx` (new): `MemoryRouter` at
  `/pipeline/<id>`, a stubbed `fetch` for `/workspace` and `/upload-presign`,
  and a stub `XMLHttpRequest` that records each PUT and lets the test drive
  progress, a load with a status, or `onerror`. It pins the three failure
  notifications (non-OK presign body, `R2 PUT failed: <status>`, `R2 PUT network
  error`), the progress line and disabled button during a PUT, the workspace
  refresh after success, `target=0` rendering a 0% bar instead of NaN, and
  that two picked files keep the still-running one's state when the first ends.
- `PipelineWorkspace.tsx`: in-flight uploads are now a `Map` keyed by a
  per-upload sequence number (not file name, so two same-named picks stay
  distinct); `uploading` derives from its size and the progress line shows the
  first upload under 100%. `handleUpload` removes only its own entry in
  `finally`. `progressPct` is `0` when `r2.target` is not positive.

Verification: `cd frontend && npm run test -- src/pages/PipelineWorkspace.test.tsx`
(8 passed). The same file against the pre-fix component fails the `target=0`
and two-file tests (6 passed, 2 failed). `npx tsc -b` and `eslint` on the two
changed files are clean. CI runs Node 20; this machine's default `node` is 26,
where jsdom's `localStorage` is undefined and every existing page test fails
at import, so the run used `~/.nvm/versions/node/v20.20.2/bin` on `PATH`.
