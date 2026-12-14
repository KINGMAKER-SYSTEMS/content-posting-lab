time: [21:03] [12-13-26]
agent: [ocean-glm]
worktree: [609-f8bbfb]
type: [test]
area: [backend]

Pure tests in tests/test_control_plane_source_libraries.py for the error paths of
`stage_source_clip` and `upload_source_clip` that the file never asserted: unknown
`clip_sha256` is 404; a missing Content-Length is 411 and a non-integer or negative
one is 400; a body that streams more bytes than the manifest declares despite a
matching Content-Length is 413; a non-bytes chunk is 400; empty chunks are skipped;
a re-upload of an already staged exact clip returns the `staged` receipt without
rewriting the file; staged divergent bytes are 409 and stay untouched. The 413 and
400 cases call `stage_source_clip` directly with an async generator. After every
failure the staging directory listing must be unchanged, so a leaked
`.upload-<sha>-*` temp file fails the test. Each guard was broken one at a time in a
scratch copy and the new tests failed on every one. No service or router change.
