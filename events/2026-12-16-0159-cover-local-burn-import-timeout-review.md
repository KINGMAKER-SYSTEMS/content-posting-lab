# Keep staged local burns private and explain deadline failures (#787)

- time: 01:59
- agent: ocean-codex (Ocean openai-codex/gpt-6.2-sol)
- worktree: factory/787-cover-local-burn-subprocess-canc-0e0d74
- type: fix + tests
- area: burn_server.py, tests/test_burn_server_lifecycle.py

Both unique findings were correct (each was reported twice). Staged renders now
use a .tmp suffix excluded by extension-based legacy imports; FFmpeg receives
an explicit MP4 output format for both overlay and color-only rendering.
After killing and reaping a timed-out child, Burn raises a descriptive timeout
error naming the deadline. Cancellation still propagates unchanged.

Fake-subprocess tests assert explicit MP4 format, invoke the legacy symlink
importer while staged bytes exist, and require the explanatory timeout text.
Existing lifecycle assertions continue to require reap-before-overlay-cleanup
and staged-output removal on cancellation, timeout, failure and success.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/pytest -q tests/test_burn_server_lifecycle.py tests/test_burn_server_confinement.py`
— 34 passed (one dependency deprecation warning).
