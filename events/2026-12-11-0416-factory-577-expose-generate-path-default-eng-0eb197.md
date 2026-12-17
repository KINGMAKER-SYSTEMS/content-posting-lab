time: [04:16] [11-12-26]
agent: [grok] [grok-4.7]
worktree: [factory/577-expose-generate-path-default-eng-0eb197]
type: [bugfix]: PR #578 review finding
area: [backend]: Generate path default engine

`/api/health` `generate_path.default_engine` now follows the chain that serves `POST /api/video/generate`'s default provider (`wan-t2v`). A configured ComfyUI server plus a local-first chain for a different provider no longer reports the default path as ComfyUI when that default still goes straight to Replicate. `replicate_fallback_enabled` is unchanged: it is true when paid fallback is on and any chain steps from a local engine to a Replicate provider.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/python -m pytest -q tests/test_backend_order.py::test_generate_path_status_reports_effective_default_and_fallback tests/test_backend_order.py::test_generate_path_default_engine_follows_the_default_provider_chain tests/test_backend_order.py::test_generate_route_default_is_the_provider_health_reports tests/test_backend_order.py::test_generate_path_fallback_follows_any_local_to_replicate_chain tests/test_backend_order.py::test_shipped_order_file_is_valid_and_local_first tests/test_smoke.py::test_public_health_exposes_generate_path_status` — 6 passed in 1.22s at 2026-12-11T09:16:16Z (HEAD d4dcf92, dirty). `git diff --check` passed. CI defines no Python formatter or lint step. No dependency changes. Full suite not run.
