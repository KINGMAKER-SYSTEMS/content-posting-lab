time: [16:00] [12-14-26]
agent: [ocean-claude]
worktree: [633-1a7190]
type: [fix]
area: [backend]

`_run_owned_dossier_generation` now passes `_attempts_copy(attempts)` (a JSON
deep copy) as `generationAttempts` to `_update_job`, so the shared job snapshot
no longer aliases the executor's live attempts map and rows. Test in
tests/test_capability_job_snapshot.py runs a moderation-retry job and checks
every published snapshot value stays unchanged and equals the disk JSON.
