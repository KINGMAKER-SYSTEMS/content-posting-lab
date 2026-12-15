# Key Clipper staged files uniquely to prevent index collisions (#757)

- time: 06:45
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high)
- worktree: content-posting-lab/757-26072b
- type: bugfix
- area: frontend/src/pages/Clipper.tsx

Added a unique client-side `id` to `StagedFile` in `frontend/src/pages/Clipper.tsx`
(`createStagedFileId(path)`) across `handleUpload`, `handleUploadLegacy`,
`handleDownloadUrl`, and `localStorage` restoration (backfilling unique IDs for
legacy persisted entries without `id`). Replaced `expandedIndex` with
`expandedKey` and switched `updateTrim`, `removeStagedFile`, the Trim grid item
`key`, and the Configure breakdown table row `key` to use `file.id` instead of
the server-supplied per-batch `file.index`.

Added `frontend/src/pages/Clipper.test.tsx` covering two separate
`/api/clipper/download-url` responses returning duplicate `index: 0` with
distinct `path` values (verifying no duplicate-key React errors, independent
expansion, independent trim updates beyond the first video's duration, and
independent removal) plus legacy `localStorage` restoration without `id`.
