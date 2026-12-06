# Review follow-up: advisory latency workflow fix blocked

Time: 21:12
Agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
Worktree: factory/564-make-the-capability-latency-chec-21ef79
Type: Review follow-up
Area: CI

The Codex finding is correct. The previous entry describes intended behavior,
not the checked-in workflow: `.github/workflows/tests.yml` still has no
step-level `continue-on-error` or failure warning, and the backend aggregate
still requires both suites to succeed. The advisory change is not implemented.

This attempt's explicit run rules prohibit editing `.github/workflows`.
Consequently no workflow or product code was changed. Completing #564 requires
permission for that workflow edit: mark the latency step continue-on-error,
identify it for an outcome-based warning step, preserve latency enforcement and
artifact upload, and require only backend-suite success in the aggregate.
The post-merge all-green acceptance criterion remains unverified and unmet by
this working-copy change; a local passing timing test cannot establish it.

Verification:
`LAB_PERF_LATENCY=1 LAB_PERF_REPORT_PATH="$TMPDIR/lab_capsnap_perf_report.json" python3 -m pytest -q tests/test_capability_job_snapshot_perf.py::test_capabilities_p95_p99_under_concurrent_writes`
— 1 passed in 4.28s. TMPDIR was set to this worktree's
`.factory-scratch/tmp`. No full suite was run.
