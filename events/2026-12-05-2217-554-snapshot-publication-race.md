# Close the local job snapshot publication race

- Time: 22:17
- Agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
- Worktree: factory/554-uploading-a-clip-to-a-page-s-r2-fd0556
- Type: fix
- Area: Control Plane job-store snapshot performance; issue #554 / PR #559 CI repair

The failing capability latency gate exercises local progress writes, not upload
key generation. Instrumentation of the original load test observed 38 snapshot
decodes, almost all while a local writer was active: atomic replacement exposes
the new file before `_save_jobs` publishes its existing in-memory data. Readers
unnecessarily decode the whole 8.4 MB store in that gap and contend with the writer.

Register a per-path publication event before saving. Cache hits remain immediate;
cache misses wait outside all locks for publication, then re-stat the durable
file before using the cache or decoding. Both successful and failed saves release
the event. Waits are bounded and fail closed; external replacements, fresh mutable
transaction loads, fsync/atomic replacement and generation CAS are unchanged.
No CI configuration, timing threshold or upload behavior was changed.

Added deterministic tests holding the writer after replacement, proving successful
publication needs no decode, post-replace failure falls back to durable bytes,
and pre-replace failure releases the ticket and preserves the previous snapshot.
The existing same-name upload regression passes, including UUIDs sharing their
first eight characters; this verifies distinct keys for both `video.mp4` uploads.
No live R2 upload/download was performed.

Verification (TMPDIR set to this worktree's `.factory-scratch/tmp`):

- `LAB_PERF_LATENCY=1 LAB_PERF_REPORT_PATH="$PWD/.factory-scratch/perf-verified.json" python3 -m pytest -q tests/test_capability_job_snapshot.py tests/test_capability_job_snapshot_cache_key.py tests/test_capability_job_snapshot_golden.py tests/test_capability_job_snapshot_index.py tests/test_capability_job_snapshot_perf.py tests/test_pipeline_api.py` — 330 passed in 21.62s.
- Local own-write load: p95 64.96 ms, p99 100.52 ms, max 228.25 ms, 10.25 writes/s with 64 readers; all enforced limits passed. Before the fix the isolated local run had p95 124.36 ms and 7.25 writes/s (the reported CI failure was p95 223.95 ms). Local measurements are not a claim about CI hardware.
- `git diff --check` — passed. CI has no Python formatter/linter step; its backend checks use pytest. No dependencies changed.
