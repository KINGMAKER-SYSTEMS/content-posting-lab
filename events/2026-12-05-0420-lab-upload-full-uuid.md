# Keep the entire UUID in each presigned upload key

- time: 04:20 ET
- agent: Codex
- worktree: codex/content-lab-upload-key-proof
- type: test
- area: pipeline upload object keys

Keep all UUID characters in the new object key. The focused fixture returns
two UUIDs with the same first eight characters and verifies that equally named
uploads still land at different keys.
