# Make the capability latency check report-only on hosted runners

Time: 03:00
Agent: ocean-claude (Ocean claude-code/claude-sonnet-5-5); workflow edit by the Foreman (workers cannot edit .github/workflows)
Worktree: factory/564-make-the-capability-latency-chec-21ef79
Type: CI
Area: Offline verification

Since #551 the capability p95 < 200 ms assertion blocked main on a noisy
2-vCPU GitHub-hosted VM (p95 233-273 ms), so main was red. Until #539 moves
the job onto our own runners the latency gate is advisory on hosted runners.
The "Gate capability latency under concurrent writes" step keeps running with
`LAB_PERF_LATENCY=1` and still uploads the report artifact, but has
`continue-on-error: true` and emits a `::warning::` when it fails. The
`backend` aggregate job requires only `backend-suite` to succeed. The 200 ms
bar and product code are unchanged.

Review follow-up: the advisory step no longer covers the whole file. A
blocking step first runs the full perf file without `LAB_PERF_LATENCY`, so
the snapshot memory-retention, write-rate and single-flight assertions still
fail CI; the advisory step then runs only the latency tests
(`-k "p95_p99 or burst"`) with `LAB_PERF_LATENCY=1`.
