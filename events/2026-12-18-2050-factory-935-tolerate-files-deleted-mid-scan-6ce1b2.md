# Tolerate files deleted mid-scan in the project video listings

- time: 20:50
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/935-6ce1b2
- type: bug fix
- area: routers/projects.py

`_get_dir_stats`, `_get_last_activity` and `_iter_project_video_items` call
`f.stat()` after `f.is_file()`. Retention, clip deletion and renders that clean
partial output remove media concurrently, so a file vanishing between the two
calls raised `FileNotFoundError` and turned `/api/projects/videos/recent` and
the per-project video/stats routes into 500s. Each stat is now wrapped in
`try/except OSError: continue`, so the vanished entry is skipped and the rest of
the listing is served.

`tests/test_project_video_listing_vanishing_files.py` monkeypatches `Path.stat`
to raise ENOENT for one file and asserts `/api/projects/videos/recent`,
`/api/projects/{name}/videos` and `/api/projects/{name}/stats` answer 200 with
the remaining item, plus the two helpers directly. Verified with
`PYTHONPATH=.factory-scratch/tmp/site python3 -m pytest -q
tests/test_project_video_listing_vanishing_files.py`: 4 passed. (The site path
held an `aiogram` install because this machine's environment is missing it and
`tests/conftest.py` imports `app`.)
