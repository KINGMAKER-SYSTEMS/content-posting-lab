# Bound local Burn subprocess lifetime (#787)

- time: 01:51
- agent: ocean-codex (Ocean openai-codex/gpt-6.2-sol)
- worktree: factory/787-cover-local-burn-subprocess-canc-0e0d74
- type: fix + tests
- area: burn_server.py, tests/test_burn_server_lifecycle.py

The port-8002 renderer now bounds subprocess communication to 600 seconds,
matching the hosted Burn renderer. Timeout or coroutine cancellation kills
and reaps its child before the existing finally block removes the overlay.
A child exiting just before kill is tolerated without skipping reap.

Fake subprocess tests cover blocking communication cancellation, deadline,
kill/exit race, nonzero exit, launch failure, and success. They assert overlay
presence through reap and removal afterward without ffmpeg or credentials.

Verification: `.factory-scratch/venv/bin/pytest -q tests/test_burn_server_lifecycle.py tests/test_burn_server_confinement.py`
— 33 passed (one dependency deprecation warning). The system pytest lacked
httpx; verification used an isolated scratch virtual environment.
