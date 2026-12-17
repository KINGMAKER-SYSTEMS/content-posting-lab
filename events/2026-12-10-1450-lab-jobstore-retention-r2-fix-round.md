# r2 fix round for #569: seed tie-break, malformed-index refusal, backfill, UNKNOWN size line

Time: 14:50
Agent: lab-jobstore-2 (Claude Code/claude-opus-5-5)
Worktree: fix/lab-jobstore-retention-stuck-line
Type: Fix
Area: Job-store compaction (`services/job_store_compaction.py`, `services/clip_similarity.py`, `services/control_plane_job_media.py`, `routers/control_plane.py`, `routers/control_plane_maintenance.py`)

Fix round r2 (Codex NO, 4 blocking items), working tree only, not committed.
Ponytail ladder, rung 3 (same files, same design, four defects against build 2's rung 2):

1. **BLOCKER tie-break**: `_latest_page_cut` and the `latestSourceCut` folder
   now share ONE total order, `_cut_recency` / `_latest_source_cut_key`:
   (completedAt, jobId) strings, max wins — a tie on the exact same completedAt
   breaks by jobId (live: was dict insertion order; fold: was first-folded).
   Proven: full-store answer == after archiving A only == after archiving B
   only for A,B with equal completedAt.
2. **MAJOR malformed archive data refuses**: `recent_fingerprints` raises
   `ArchiveIndexUnreadable` for a non-list `archived`, a non-dict entry, or an
   entry with a missing/non-list fingerprint; `_latest_page_cut` refuses a
   non-dict archived seed. `routers/control_plane.py` reads the two sections
   through the new `compaction.index_section` (missing section = unknown
   coverage, refuses), inside the try whose `except Exception` terminalizes the
   job, so every refusal fails the job (fail closed). Comment fixed to say
   exactly that.
3. **MAJOR backfill**: `rebuild_wanted` is True while either section is
   missing, so the compaction pass reads the month archives OUTSIDE the writer
   lock (same `read_archived_jobs` path as the sourceDnaClips rebuild) and
   `compact_job_store` folds every archived record into both keys with the
   same extract/fold functions, the same 30-day fingerprint prune and the same
   total order, then saves via the existing index-changed path. No archives →
   both keys present and empty (known-empty). The first pass after boot is
   forced (`_compaction_loop`), so coverage rebuilds at startup.
4. **MINOR**: `_log_size_state` logs one WARNING `state UNKNOWN` line when
   `stat()` fails instead of returning silently.

Tests: `tests/test_job_store_retention_build2.py` grew 18 → 34 tests, all
passing; the full required set (every test file grepping
`job_store_compaction|clip_similarity|_latest_page_cut|control_plane_maintenance`
plus `tests/test_page_source_library.py` and `tests/test_pool_bootstrap_capabilities.py`)
is 389 passed, 0 skipped, 0 failed with ffmpeg on PATH
(`PATH=/opt/homebrew/bin:$PATH`, venv `~/dev/ec/work/1210-lab-jobstore/venv`,
scratch `HOME=/tmp/fixr2-home`, no network). No existing test edited, skipped
or loosened.
