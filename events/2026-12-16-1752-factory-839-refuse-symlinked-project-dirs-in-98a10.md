# Refuse symlinked project dirs in delete_project

- time: 17:52
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/839-98a10c
- type: fix + test
- area: project_manager.py, tests/test_projects_api.py

`project_manager.delete_project` checked `Path.exists()` on the project's
`videos/` and `captions/` before `shutil.rmtree`. `exists()` follows symlinks, so
a symlinked entry on the projects volume passed that layout check and then
`shutil.rmtree` raised `OSError('Cannot call rmtree on a symbolic link')`, which
`DELETE /api/projects/{name}` turned into a 500 and which left the link and its
target in place.

`delete_project` now refuses first, with the same `ValueError` ("does not appear
to be a valid project", so the route answers 400), any entry that is a symlink or
that exists but is not a directory. That check runs before the not-found return,
so a dangling link is refused too instead of answering 404. `list_projects`
listing a symlink as a project is unchanged.

New test `test_delete_project_refuses_symlinked_project` beside the missing-layout
case builds a symlink to a target holding `videos/`, `captions/` and a file in an
isolated projects root, asserts DELETE answers 400, and asserts the link, the
target and its files survive.

Checked with `pytest -q tests/test_projects_api.py` (15 passed) plus
`pytest -q tests/test_reserved_volume_dirs.py tests/test_slideshow_getters_no_ghost_projects.py`
(41 passed) for the other `delete_project` callers.
