time: [3:46pm] [18-12-26] UTC; actual UTC: 2026-12-18T15:46:00Z
agent: [ocean-glm] [Ocean glm/glm-5.4] [focused builder]
worktree: [factory/1024-test-archived-media-retention-re-b4e74b] /Users/risingtidesdev/factory/worktrees/KINGMAKER-SYSTEMS/content-posting-lab/1024-b4e74b
type: [test coverage]
area: [backend], [testing]

Issue #1024 asked for tests covering the two untested branches of
`services/archived_media_retention.py` `_read_archives`: the offset reset when an
archive file is rewritten shorter than the previously recorded byte offset, and
the skip of malformed JSON lines / records whose `jobId` is not a string. Added
`test_a_rewritten_shorter_archive_file_is_read_again` (sweep job A, rewrite the
same archive file with a smaller record for job B, sweep again, assert B's
directory is deleted) and `test_malformed_and_jobless_archive_lines_are_ignored`
(malformed JSON line, record without `jobId`, record with a non-string `jobId`;
sweep completes and only the valid record acts). No production code changed.
`pytest -q tests/test_archived_media_retention.py`: 31 passed.
