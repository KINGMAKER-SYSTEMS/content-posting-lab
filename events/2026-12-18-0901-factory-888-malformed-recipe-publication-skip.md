# Assert the recipe cache skips malformed and concurrently written publications

- time: 09:01
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/888-324773
- type: test
- area: tests/test_recipe_registry_reads.py

Issue #888. `routers/control_plane_recipes.py` `_registered_records` swallows
`(OSError, ValueError)` per publication file and skips a file whose stat
signature changed between open and read (`before != after`), so a corrupt
publication never breaks capability reads and a concurrently written one is
never cached. Only the first half was asserted, and only via a file that was
valid before it was corrupted.

Two cases added: one writes a malformed `.json` beside a valid publication and
asserts `list_registered_recipes` returns only the valid row without raising and
caches no entry for the broken file; the other monkeypatches `os.fstat` so the
second sample of the open file reports a different `st_ctime_ns` and asserts
the record is neither returned nor cached, then is returned and cached once the
signature is stable again.

Verified with `python3 -m pytest -q tests/test_recipe_registry_reads.py
-p no:cacheprovider --noconftest`: 8 passed. `--noconftest` avoids collecting
`tests/conftest.py`, which imports `app` and needs `aiogram`, absent on this
machine; these tests use only builtin fixtures.
