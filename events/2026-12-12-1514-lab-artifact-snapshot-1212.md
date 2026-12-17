time: [15:14] [12-12-26]
agent: [Codex]
worktree: [codex/lab-artifact-snapshot-1212]
type: [refactor]
area: [backend]

Studio clip and thumbnail requests took 4–11 seconds during Control Plane timeouts. Both read the full 116 MB job file for each request. Reuse the job status snapshot on these two reads while retaining the locked miss recheck, per-request token checks and path checks. The new test failed on the old reader. Six focused suites passed 93 tests, including token replacement, corrupt stores, cache identity and late retries. Live latency needs verification after release.
