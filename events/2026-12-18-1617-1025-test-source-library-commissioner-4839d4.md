# Test the 8791 source-library commissioner authority guard refusals

- time: 16:17
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/1025-4839d4
- type: tests
- area: scripts/commission_source_library.py

`verify_local_source` fails closed on many authority defects, but
`tests/test_control_plane_source_libraries.py` only exercised the happy path and
a changed-bytes refusal. Added a reusable valid local fixture (manifest, clip
bank and source bytes) plus 30 parametrized mutations, each asserting
`CommissioningError` with the guard's own message: non-object manifest, wrong
field set, schema mismatch, empty clips, non-8791 authority, non-canonical clip
bank path, missing and symlink-escaped bank, malformed bank hash, unreadable
JSON bank, non-object bank, non-object clip, non-string and duplicate SHA,
missing bank row, each authority row defect (format, eligible, text_scan, qa
verdict, swept_by type and prefix, file mismatch), escaped and missing source
path, and a size mismatch. `scripts/commission_source_library.py` itself is
unchanged; the new tests merely pin its existing refusals.

Verified with `pytest -q tests/test_control_plane_source_libraries.py`:
43 passed.
