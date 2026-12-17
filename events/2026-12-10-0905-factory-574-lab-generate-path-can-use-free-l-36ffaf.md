time: [09:05] [10-12-26]
agent: [codex] [codex]
worktree: [factory/574-lab-generate-path-can-use-free-l-36ffaf]
type: [refactor]
area: [backend]

Allow catalog-declared local video engines through the operator Generate route without a hosted API key. Added a focused regression proving local generation bypasses paid reservation and debit. Verified with `pytest -q tests/test_video_api.py` (47 passed) and `git diff --check`.
