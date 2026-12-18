# Move /dedup's roster read and removals inside one mutate_roster() lock

- time: 20:47
- agent: ocean-glm (Ocean glm/glm-5.3-flash), AgentsWorld factory run
- worktree: content-posting-lab/741-4c9321
- type: concurrency fix
- area: routers/roster.py (dedup_roster)

Follow-up to PR #682 (#741): `POST /api/roster/dedup` still read the roster
with `load_roster()` outside any lock and then deleted the losing duplicate
rows one by one through `remove_page()`. Each `remove_page` is its own
load-mutate-save transaction, so a `set_page` from email_routing, pipeline or
Notion sync that landed between the unlocked read and the deletes was silently
overwritten, and every removal rewrote the file interleaved with other
writers.

`dedup_roster` now does the whole decision and all deletions inside one
`with mutate_roster()` transaction (the same ROSTER_PATH reentrant lock every
other roster writer uses): group by normalized name, keep the most complete
row, `del` the losers in the yielded dict, and let the context manager save
once. External-owner rows stay skipped; the response shape is unchanged.

The new test `test_dedup_writes_roster_once_under_lock_and_survives_concurrent_writers`
in `tests/test_roster_api.py` counts `save_roster` calls while a concurrent
`set_page` runs alongside dedup, and asserts the late page survives.

Verified: `.factory-scratch/venv/bin/python -m pytest -q
tests/test_roster_api.py tests/test_roster_concurrency.py` — 26 passed
(venv assembled from requirements.txt equivalents because this shared host had
no project interpreter).
