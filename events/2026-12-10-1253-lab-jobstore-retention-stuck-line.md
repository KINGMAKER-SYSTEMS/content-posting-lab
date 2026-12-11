# Job-store K1 re-inventory, K3 folds for the 10-day boundary, size STUCK line

Time: 12:53
Agent: lab-jobstore-2 (Claude Code/claude-opus-5-5)
Worktree: fix/lab-jobstore-retention-stuck-line
Type: Build (partial)
Area: Job-store compaction (`services/job_store_compaction.py`, `routers/control_plane_maintenance.py`)

Build 2 (keep the job store small for good), working tree only, not committed:

1. **K1 re-inventory** written to `../K1-READERS.md` (outside the repo, per the
   brief): every reader of `control_plane_jobs.json` with a window > 10 days,
   verified at source lines. Two readers did not already read the archiveIndex:
   `recent_fingerprints` (services/clip_similarity.py, 30-day TRIAL window) and
   `_latest_page_cut` (services/control_plane_job_media.py, most-recent-cut
   look/transform seed).
2. **K3 folds** for both, with full-vs-compact equality tests in
   `tests/test_job_store_retention_build2.py`: `archiveIndex["clipFingerprints"]`
   (per page, {clipId, completedAt, fingerprint}, pruned past the 30-day window
   each pass) and `archiveIndex["latestSourceCut"]` (per page, the newest
   archived completed cut's look fields). Readers merge them; unknown archive
   history fails the job (never reads as "nothing used").
3. **Size STUCK line** (`SIZE_CAP_BYTES` = 60 MB): every `run_compaction_once`
   pass logs one `ALERT-LABJOBSTORE job-store <size>/<cap> cap, jobs <n>,
   oldest terminal <age d>, last compaction <UTC>, state OK|STUCK` line —
   WARNING when over cap, INFO otherwise. No maintenance health endpoint
   existed, so no endpoint was added.
4. **Retention stays at 30.** The folds prove 10 safe (boundary + equality
   tests pass at `retention_days=10`), but lowering it archives the 19-day-old
   bound cut that nine date-pinned tests in `tests/test_page_source_library.py`
   fixture around ("not today's bound cut"; verified: 9 failures at 10, all 58
   pass at 30). The build brief forbids editing existing tests, so the default
   stays 30; the module docstring records the three-line recipe for the change
   that refreshes those fixtures.

Pre-existing, not from this change: 3 failures in
`tests/test_capability_job_snapshot.py` reproduce on the clean tree at 1a4e50f.
