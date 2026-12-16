# Keep a project listed when one file vanishes mid-scan (#774)

- time: 00:15
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5), AgentsWorld factory run
- worktree: content-posting-lab/774-6d65e1
- type: fix + tests
- area: project_manager.py (_count_files, _latest_mtime), tests/test_project_listing_vanishing_file.py

_latest_mtime called Path.stat() after is_file(), so a file removed between
the two raised FileNotFoundError out of _project_info and list_projects
dropped the whole project. Both scanners now skip an OSError per file, so the
project stays listed and get_project no longer raises. The new tests fail
without the change and pass with it.
