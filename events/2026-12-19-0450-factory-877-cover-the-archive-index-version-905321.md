# Cover the archive-index version check in source-cut-records

- time: 04:50
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/877-905321
- type: test coverage
- area: routers/control_plane_source_imports.py, tests/test_source_cut_records.py

`record_source_cuts` refuses an archive index whose `version` is not
`compaction.ARCHIVE_INDEX_VERSION` or whose `sourceDnaCuts` is not a list, with
409 `archive index version or cut list is not readable`. Nothing tested it.

`tests/test_source_cut_records.py` gains
`test_refuses_an_index_it_cannot_read_back`, parametrized over an index with a
later version (holding a cut row for the master) and one with
`sourceDnaCuts: {}`. Each seeds `jobs.json` with `apply: true`, then asserts the
409 and that detail, that the stored `jobs.json` bytes are unchanged, that the
index still loads as seeded and that no cut window became used.

Verified with `.factory-scratch/venv/bin/python -m pytest -q
tests/test_source_cut_records.py`: 15 passed.
