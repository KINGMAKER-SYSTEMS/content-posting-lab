time: [18:00] [12-14-26]
agent: [ocean-api]
worktree: [640-e00770]
type: [test]
area: [backend]

tests/test_finished_clips.py now covers the finished-clip intake body cap (streamed
chunked body over MAX_BYTES, Content-Length over the cap, invalid Content-Length) and
the 409 finished_clip_storage_mismatch guards (replay after the stored video is
overwritten, orphan video with other bytes, download after overwrite).
