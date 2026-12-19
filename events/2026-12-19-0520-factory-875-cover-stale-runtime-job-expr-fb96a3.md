# Cover stale-runtime job expiry for each sourceKind claim path

- time: 05:20
- agent: ocean-glm (Ocean glm/glm-5.3-flash), AgentsWorld factory run
- worktree: content-posting-lab/875-fb96a3
- type: test coverage
- area: routers/control_plane_jobs.py `_expire_stale_runtime_job`

`_expire_stale_runtime_job` (reached through `GET /api/control-plane/v1/jobs/
{id}`) had no test at all: a change that expired a job whose runner still held
its claim, or that dropped the dossier branch's scrambler reservation release,
would have passed the suite. Added coverage in `tests/test_control_plane_jobs.py`
with no production change:

- a parametrized pair over all four claimed paths (`page_source_import`,
  `truck_master_recovery`, `syzygy_slideshow`, `dossier_source_dna`) seeding one
  `running` job with a foreign `runtimeId`: with the job's `runner_lock` actually
  held from another thread the status read must leave it active, and with the
  lock free it must become `failed` with the branch's named error
  (`source_import_runtime_restarted` for the import path,
  `generation_runtime_restarted` for the rest);
- the dossier `failed` case asserts `release_job_reservations` ran with the
  page id, job id and reason (its job carries a `scrambler` cut so the release
  guard passes);
- no-claim fallbacks pinned per branch: legacy `page_source_import` and
  pre-claim `dossier_source_dna` rows stay active (the lock alone proves
  nothing; pre-claim owners wait for explicit reconciliation), while
  `truck_master_recovery` and `syzygy_slideshow` rows are failed through
  `_update_job`.

Verified with `pytest -q tests/test_control_plane_jobs.py`: 71 passed
(12 new). Mutation-checked two ways: dropping the `acquired` check failed the
held-lock test; removing the reservation release failed the dossier free-lock
test, so both protections the issue names are now load-bearing. Only
assertions were touched; the four branch contracts in the router are unchanged.
