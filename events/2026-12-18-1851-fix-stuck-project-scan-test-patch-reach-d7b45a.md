# Make the stuck-project scan test actually reach the stuck listing

- time: 18:51
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/802-d7b45a
- type: test fix
- area: tests/test_project_scan_tolerance.py

`test_unreadable_project_is_skipped_and_the_rest_are_listed` failed on the
base branch under Python 3.14 because its `os.scandir`/`os.listdir` patch
never reached the code that lists the stuck project. On CPython 3.11+,
pathlib captures `os.scandir` at import time (`Path._scandir` in 3.13,
`glob._StringGlobber.scandir = staticmethod(os.scandir)` backing `rglob`),
so an os-level patch is bypassed entirely and the stuck project was listed
normally, tripping `assert names == ["good-one"]`.

The test now monkeypatches the pathlib entry points project_manager itself
uses (`Path.iterdir` for the projects root, `Path.rglob` for per-project
counting), and `_stick` returns the refused targets so the main test asserts
the guard was actually hit — it can no longer pass vacuously if a future
CPython reroutes listing again. Production code is unchanged; the scan's
per-project OSError skip already worked. Verified with
`python3.13 -m pytest -q tests/test_project_scan_tolerance.py` (3 passed;
unpatched control run confirms stuck-one is listed without the guard).
