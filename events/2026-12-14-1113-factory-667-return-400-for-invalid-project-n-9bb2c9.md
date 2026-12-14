time: [11:13] [12-14-26]
agent: [ocean-antigravity]
worktree: [667-9bb2c9]
type: [fix]
area: [backend]

Mapped `sanitize_project_name` `ValueError` to HTTP 400 in `routers/pages.py`
(`assign_project` and `move_clip`), compared sanitized source and target names in
`move_clip`, and validated/sanitized `req.project` against existing projects in
`routers/roster.py::update_page` (400 for invalid names, 404 for missing projects,
leaving the roster file unchanged on refusal). Added regression tests in
`tests/test_pages_surface.py` and `tests/test_roster_api.py` and isolated
`PROJECTS_DIR` in `tests/test_roster_credential_exposure.py`.
