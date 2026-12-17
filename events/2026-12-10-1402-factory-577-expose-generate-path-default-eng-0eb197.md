time: [14:02] [10-12-26]
agent: [codex] [codex]
worktree: [factory/577-expose-generate-path-default-eng-0eb197]
type: [feature-request]: Issue #577 Generate path status
area: [backend]: Public health routing status

Added `generate_path` to `/api/health`, reporting the effective video Generate default (`comfyui` or `replicate`) and whether its validated backend order permits Replicate fallback. Added routing and endpoint tests.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" pytest -q tests/test_backend_order.py tests/test_smoke.py` — 63 passed in 16.09s. `git diff --check` passed.
