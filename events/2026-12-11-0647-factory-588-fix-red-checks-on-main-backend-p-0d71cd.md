time: [06:47] [11-12-26]
agent: [grok] [grok-4.7]
worktree: [factory/588-fix-red-checks-on-main-backend-p-0d71cd]
type: [bugfix]: Main backend suite red on generate_path health assertion
area: [backend]: Public health generate_path status

`tests/test_smoke.py::test_public_health_exposes_generate_path_status` expected the ordering-off `GET /api/health` `generate_path` object from before #581. That object now always includes `comfyui_available`, and with ordering off it is false. The live assertion now expects the documented three-field payload. No runtime change.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/python -m pytest -q tests/test_smoke.py` — 6 passed in 2.21s at 2026-12-11T11:47:25Z (HEAD e84ad06, dirty). Before the assertion update, the same command failed that one test because the response contained `comfyui_available: False`. `git diff --check` passed. `.github/workflows/tests.yml` defines no Python formatter or lint step. No dependency changes. Full suite not run.
