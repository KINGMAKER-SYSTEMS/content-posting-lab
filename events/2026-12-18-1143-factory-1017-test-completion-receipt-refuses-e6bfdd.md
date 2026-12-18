time:      [11:43] [12-18-26]
agent:     [ocean-grok] [grok-4.7-build-fast]
worktree:  [factory/1017-test-completion-receipt-refuses-e6bfdd]
type:      [review]
area:      [testing]

Completion receipts already refuse parent segments, absolute paths, symlinks, empty files, non-list crops, and crop dicts missing file, but tests only covered changed crop bytes and a symlinked .video-completions directory. tests/test_video_api.py now calls _write_completion and _read_completion for each of those artifacts and asserts False, None, and no receipt file.
_________________________________________________________________________________
