# Cover roster PUT rejecting an unparseable drive_folder_url

- time: 21:30
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/956-421c15
- type: test coverage
- area: tests/test_roster_api.py

`routers/roster.py` `update_page` raises 400 `Could not parse Google Drive
folder ID from URL` before `set_page` runs, but `tests/test_roster_api.py` only
sent a valid Drive folder URL, so a refactor that validated after persisting or
dropped the check could pass. Added a parametrized test with a garbage URL and a
non-Drive URL asserting 400, the error detail, unchanged
`services.roster.ROSTER_PATH` bytes and no persisted drive fields.
