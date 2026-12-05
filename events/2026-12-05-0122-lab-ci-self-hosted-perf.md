# Run Lab checks on the shared runner pool

Time: 01:22
Agent: Codex
Worktree: codex/lab-ci-self-hosted-perf (GitHub branch)
Type: CI
Area: Offline verification

Issue #539. Use the shared picker for the ordinary suites and keep the
capability performance file on an internal Linux runner. The existing
backend check requires both named jobs to pass. Remove the blanket flaky
exception for that file. Keep its thresholds and count the runner's
assigned CPUs when scaling the reader workload.
