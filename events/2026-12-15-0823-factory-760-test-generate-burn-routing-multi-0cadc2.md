# Test Generate Burn routing, multi-crop selection, submit errors, and delete (#760)

- time: 08:23
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high)
- worktree: content-posting-lab/760-0cadc2
- type: fix
- area: frontend/src/pages/Generate.tsx, frontend/src/pages/Generate.test.tsx

Fixed `sendSelectedToBurn` and `sendSelectionToBurn` in
`frontend/src/pages/Generate.tsx` to navigate to `/captions/burn` instead of
`/burn` (which `AppShell` fell back to Home on), extracted a shared
`doneVideoPaths` helper so `sendSelectionToBurn`, `selectAllFromJob`,
`selectAllVideos`, and the `Select Job` / `Select All` toggle labels expand
`video.crops` consistently with `allDoneVideoPaths` and `routers/video.py`, and
replaced the hardcoded `'quick-test'` delete fallback in `renderJobCard` with
`activeProjectName` (while keeping `vv.file`/`vv.url` in sync when removing one
crop from a multi-crop video).

Expanded `frontend/src/pages/Generate.test.tsx` to assert navigation to
`/captions/burn` for both `Use in Burn` and select-mode `Send N to Burn`,
multi-crop expansion across `Use in Burn` / `Select Job` / `Select All`,
`handleSubmit` non-OK error preservation and schema `extraParams` overrides
(including `crop_mode=none` omission), `runBatchColorCorrect` 50-item chunking,
auto-archiving, and partial failure handling, and single-video / crop deletion
success and failure with `activeProjectName` fallback.
