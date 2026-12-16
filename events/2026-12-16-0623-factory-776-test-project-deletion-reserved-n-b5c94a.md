# Test project deletion: reserved names, non-project dirs and 404s

- time: 06:23
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/776-b5c94a
- type: test coverage
- area: project_manager.delete_project / DELETE /api/projects/{name}

Issue #776: `delete_project` is the most destructive helper in
`project_manager.py`, and the only test that touched it deleted a fresh
happy-path project. Nothing pinned the two guards that keep an operator from
deleting service state on the Railway volume.

No production code changed. Two test files gained the missing cases:

- `tests/test_reserved_volume_dirs.py`: a new `reserved_dirs_as_projects`
  fixture gives every reserved name (`_post_render`, `control_plane_generated`,
  `control_plane_recipes`, `agenticnews_assets`, `sounds`, `_anything`) a
  complete project layout (`videos/` and `captions/`, plus `jobs.sqlite` and a
  burned clip), so `delete_project` would `rmtree` it if the name were
  accepted. `test_delete_project_refuses_reserved_and_keeps_state` asserts
  `DELETE /api/projects/<name>` is 400 with "reserved" in the detail and that
  the directory and every byte in it are still there afterwards.
- `tests/test_projects_api.py`:
  `test_delete_project_refuses_directory_without_project_layout[captions|videos]`
  builds a directory that is missing `captions/` (or `videos/`) and asserts
  DELETE answers 400 with "valid project" and leaves the directory and its
  files intact; `test_delete_missing_project_is_404` pins the 404 body;
  `test_delete_project_refuses_traversal_name` pins the traversal refusal.


Verification (scoped to the changed files, per the run rules):

- `python -m pytest -q tests/test_reserved_volume_dirs.py tests/test_projects_api.py -p no:cacheprovider`
  -> 49 passed.

Both guards were then removed one at a time (mutation check, reverted) to
prove the new tests bite: dropping `is_reserved_volume_dir` from
`sanitize_project_name` fails the 6 reserved-name delete cases; dropping the
`videos`/`captions` check in `delete_project` fails the 2 layout cases.
