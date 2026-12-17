time: [04:58 EST] [11-12-26]
agent: [codex] [codex]
worktree: [factory/579-derive-generate-path-default-eng-e94018]
type: [testing]: Issue #579 Generate default status regression coverage
area: [backend]: Generate path and public health

Checked base commit e1b41a9 (PR #578): the default-provider chain calculation,
shared DEFAULT_GENERATE_PROVIDER constant, i2v-only order-file regression and
route Form default assertion are already present. Strengthened the ordering-off
case to keep ComfyUI configured, and added a real GET /api/health assertion with
ordering off before the existing mocked wiring assertion. No runtime change.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/python -m pytest -q tests/test_backend_order.py tests/test_smoke.py`
— 66 passed, 1 dependency deprecation warning in 5.38s. `git diff --check`
passed. Checked .github/workflows/tests.yml: no Python formatter or lint step.
No dependency changes; test dependencies were installed only in scratch.
