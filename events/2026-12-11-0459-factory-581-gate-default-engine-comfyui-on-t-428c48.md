time: [04:59] [11-12-26]
agent: [codex]
worktree: [factory/581-gate-default-engine-comfyui-on-t-428c48]
type: [bugfix]: Separate configured Generate default from local availability
area: [backend]: Anonymous health Generate path status

Kept `default_engine` as the configured default and shared the stripped,
nullable ComfyUI target helper with `studio_first`. Added boolean
`comfyui_available`: the default local engine's last backend-order mark for
URL targets (unprobed is false), or in-memory worker readiness with the
configured queue limit. Health performs no network probe and exposes no target
URL or host. Updated AGENTS.md and the HQ collector contract with the three
default/availability combinations and the coarse signal's limits.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/python -m pytest -q tests/test_backend_order.py tests/test_smoke.py tests/test_health_tool_latency.py`
— 76 passed, 1 third-party deprecation warning in 5.48s. Coverage includes
unprobed URLs, offline/idle/busy workers, null/empty/whitespace targets,
cached engine state changes, and private-host exclusion from serialized health
JSON. `git diff --check` passed. `.github/workflows/tests.yml` defines no Python
formatter or lint step. No dependencies changed; full suite not run.
