time: [22:28] [12-17-26]
agent: [ocean-antigravity]
worktree: [669-0affa7]
type: [test]
area: [backend, frontend]

Added caller contract tests pinning `tools/blockout/send_to_lab.py` and the
Clipper UI (`frontend/src/pages/Clipper.tsx`) against PR #647's 400
source-path confinement contract on `/api/clipper/trim-batch` and
`/api/clipper/process-batch`:
- `tests/test_clipper_job_path_safety.py`: drives `send_to_lab.send()` against
  the real `routers/clipper.py` routes to verify it sends only staged `clips/`
  paths to `trim-batch` and aborts on a 400 confinement refusal without
  recording ledger rows or running ffmpeg, and verifies `/api/clipper/stage-streamed`
  hands `process-batch` a confined path.
- `frontend/src/pages/Clipper.test.tsx`: verifies `ClipperPage` sends only
  server-staged `clips/` paths to `process-batch` across all three ingest flows
  (`download-url`, R2 `upload-complete`, and legacy `stage-streamed`) and
  handles a 400 confinement refusal by notifying, returning to `configure`, and
  never polling.
