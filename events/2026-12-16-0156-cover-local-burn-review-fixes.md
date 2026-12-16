# Address local Burn lifecycle review findings (#787)

- time: 01:56
- agent: ocean-codex (Ocean openai-codex/gpt-6.2-sol)
- worktree: factory/787-cover-local-burn-subprocess-canc-0e0d74
- type: fix + tests
- area: burn_server.py, tests/test_burn_server_lifecycle.py

Both unique review findings were correct (each was reported twice).
FFmpeg now writes to a private temporary sibling outside the burned_*.mp4
namespace. Only a successful exit atomically publishes the final output;
cancellation, deadline, nonzero exit and launch failure remove staged output.
The deadline uses asyncio.timeout around direct communication so external
cancellation cannot be swallowed by wait_for's completion race.

Fake-process tests write staged bytes and assert cleanup and successful
publication. A new regression makes communication ready and cancels the render
on the same event-loop turn, requiring cancellation and no published output.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/pytest -q tests/test_burn_server_lifecycle.py tests/test_burn_server_confinement.py`
— 34 passed (one dependency deprecation warning).
