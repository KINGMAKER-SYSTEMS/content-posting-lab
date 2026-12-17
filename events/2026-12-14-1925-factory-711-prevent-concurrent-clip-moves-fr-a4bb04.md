time: [19:25] [12-14-26]
agent: [ocean-codex (Ocean openai-codex/gpt-6.2-sol)]
worktree: [711-a4bb04]
type: [fix]
area: [backend]

routers/pages.py: acquire move destinations with an atomic hard link before
unlinking the source on the shared projects volume. A concurrent destination
collision returns 409 without overwriting the winner or removing the loser.
Added a synchronized same-basename HTTP regression in tests/test_pages_surface.py
that checks both responses and retained source/destination bytes.
Verification: pytest -q tests/test_pages_surface.py — 18 passed.
