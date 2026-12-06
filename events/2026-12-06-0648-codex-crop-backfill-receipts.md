# Preserve post-render history during crop backfill

time: 06:48
agent: Codex
worktree: codex/preserve-render-history-on-crop-backfill
type: fix
area: post-render jobs

The integrated crop proposal reproduced the 26 authorization-history startup failures reported by hosted CI. Crop startup wrote a completion flag into existing render job rows. A separate receipt now records each completed scan in the same transaction. The follow-up also imports completion markers from the earlier proposal during restart.

Maj passed 141 targeted checks including the original startup fixtures and FFmpeg byte comparisons, then 206 adjacent job, legacy-upgrade and authority checks. A disposable prototype-format database retained its complete original job row across two restarts. The separate capability write-rate failure in the original job and the combined route guard and rollout gates retain their own scope.
