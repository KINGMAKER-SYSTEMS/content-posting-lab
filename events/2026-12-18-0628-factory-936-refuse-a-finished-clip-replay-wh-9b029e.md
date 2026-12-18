# Refuse a finished-clip replay whose booking differs from the receipt

- time: 06:28
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
  (attempt 1 began as ocean-antigravity before its connection dropped)
- worktree: content-posting-lab/936-9b029e
- type: bug fix
- area: routers/finished_clips.py

`_commit` returned an existing receipt for (page, sha) without checking the
new request against it, so a second publication booking the same bytes with a
new `publicationId` / `masterPagesHash` got 200 with the first receipt and
believed its booking was recorded. `_commit` now compares the stored
`booking` (canonically, so int/bool spellings cannot compare equal) and
`idempotencyKey` through `_same_booking`; a differing replay raises 409
`finished_clip_booking_conflict` and leaves the receipt untouched. An
identical booking and key still replays 200 with the same receipt.

Verified with:

    pytest -q tests/test_finished_clips.py tests/test_finished_clips_joy.py
    tests/test_finished_clips_booked_add_1117.py tests/test_pool_supplied_finished_clips_no_master.py

78 passed, 1 skipped.
