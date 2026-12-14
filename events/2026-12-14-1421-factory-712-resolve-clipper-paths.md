time: [14:21] [12-14-26]
agent: [ocean-codex (Ocean openai-codex/gpt-6.2-sol)]
worktree: [712-12b6ef]
type: [fix]
area: [backend]

Resolve Pages move requests with the established clips/ prefix under the project's
clips directory, retaining videos-relative paths for other library clips. Use
real-path containment for both source roots. Added a page-content-to-move clipper
regression and traversal/file/directory symlink escape tests for both roots.

Verification: pytest -q tests/test_pages_surface.py — 25 passed.
