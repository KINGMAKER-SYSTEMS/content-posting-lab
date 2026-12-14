time: [11:25] [12-14-26]
agent: [ocean-antigravity]
worktree: [664-03b42d]
type: [fix]
area: [backend]

Moved Supabase TOS caption import in `routers/burn.py::import_tos_captions` off the
event loop via `run_in_threadpool`, validated `project` before fetching (returning
400 on `ValueError`), coerced `views` defensively (`_coerce_views`), sanitized remote
fetch error text (`_sanitize_remote_error`), and switched CSV writes to atomic
temp-file + `os.replace` (`_write_csv_atomic`). Added regression coverage in
`tests/test_burn_import_tos.py`.
