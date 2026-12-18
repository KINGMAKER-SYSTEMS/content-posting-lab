# Normalize the project query on the recent-videos listing

- time: 13:33
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/952-8653de
- type: bug fix
- area: routers/projects.py

`GET /api/projects/videos/recent?project=` compared the raw query string with
the sanitized project directory name, so a display name like `Newer Project`
returned an empty listing. The query is now passed through
`sanitize_project_name` before the directory comparison, and an invalid name
answers 400 like the per-project video route. Unknown but valid names still
return an empty list.

`tests/test_projects_api.py` gains
`test_recent_videos_project_filter_accepts_display_name`: a spaced project name
lists only its own clip, and an unknown name returns `count: 0, videos: []`.
Verified with `PYTHONPATH=.factory-scratch/tmp/site python3 -m pytest -q
tests/test_projects_api.py -k recent_videos`: 2 passed. (The site path held an
`aiogram` install because this machine's environment is missing it and
`tests/conftest.py` imports `app`; the async mint-alias tests in the same file
fail locally only because pytest-asyncio is not installed here.)
