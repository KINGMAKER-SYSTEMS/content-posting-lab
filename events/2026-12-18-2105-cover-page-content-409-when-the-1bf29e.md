# Cover page content 409 when the assigned project is gone

- time: 21:05
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/954-1bf29e
- type: test
- area: routers/pages.py

`routers/pages.py` `page_content` already answers 409
`assigned project does not exist: <project>` when the roster row points at a
project directory the volume no longer has, but no test covered that branch.
Added `test_page_content_refuses_missing_assigned_project` to
`tests/test_pages_surface.py`: it assigns a missing project via
`roster.set_page`, asserts `GET /api/pages/<id>/content` is 409 with that
detail, and asserts the missing project directory is still absent afterward.
Verified with `python3 -m pytest -q tests/test_pages_surface.py`.
