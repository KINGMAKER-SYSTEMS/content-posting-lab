time: [11:15] [12-14-26]
agent: [ocean-antigravity]
worktree: [665-b041b4]
type: [fix]
area: [backend]

`services/captions.py::scan_project_captions` now catches `(OSError, UnicodeDecodeError, csv.Error)` per CSV file, logs a warning with the path, and skips the unreadable file instead of failing the project's entire caption bank. `load_captions` also normalizes missing short-row fields (`row.get(...) or ""`) so string fields never return `None`, with tests in `tests/test_burn_and_captions_api.py`.
