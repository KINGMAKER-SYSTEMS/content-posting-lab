time:      [01:41] [12-04-26]
agent:     codex (codex) on studio
worktree:  [factory/content-posting-lab-436-1aa1e9]
type:      [fix]
area:      [blockout tooling]

PR #436 review, attempt 2. The kept boat masters now carry the latest
recorded slice faults into the library manifest and index. The sender's
existing filter skips the entire master before preparing any slices when
a slice failed, even if all whole-frame checks passed.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_blockout_slice_verdicts.py tests/test_blockout_send_boat_slices.py tests/test_blockout_send_to_lab_ledger.py`
passed all 14 tests. The new test reproduced the missing manifest field
before the fix. The backend CI run for the reviewed commit was still in
progress and had no failed-test artifact when checked.
