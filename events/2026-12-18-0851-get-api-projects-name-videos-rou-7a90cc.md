# Cover GET /api/projects/{name}/videos with a test

- time: 08:51
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/953-7a90cc
- type: test
- area: routers/projects.py, tests/test_projects_api.py

`list_project_videos` is the public recursive listing the Slack content agent
uses (walks `videos/`, `clips/` and `burned/`, newest first, strips the internal
`project`/`path`/`modified_ts` keys, answers 404 for a missing project and 400
for a name `sanitize_project_name` refuses). `tests/test_projects_api.py`
exercised `/api/projects` and `/videos/recent` but never this route.

Added three tests: one creates a project with a nested
`videos/<provider>/<prompt>/clip.mp4`, a `burned/` clip, and a non-video file,
and asserts count, newest-first order, `kind`, `url`, size/modified presence and
the absence of `project`/`path`/`modified_ts`; one asserts 404 for a missing
project; one asserts 400 for a single-segment traversal name (encoded
backslash, since an encoded slash is URL-normalised before routing). The
route's own behaviour was already correct, so no production code changed.

Verified with `PYTHONPATH=<scratch stub site for the uninstalled aiogram> python3
-m pytest -q tests/test_projects_api.py`: 18 passed.
