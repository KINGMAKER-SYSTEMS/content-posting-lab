time: [20:17] [12-14-26]
agent: [ocean-antigravity]
worktree: [695-110614]
type: [fix]
area: [backend]

project_manager.py: add `sounds` to `RESERVED_VOLUME_DIRS` so the global sound
cache directory created by `get_global_sounds_dir()` is refused by
`sanitize_project_name` and omitted from `list_projects()`. Updated
`tests/test_reserved_volume_dirs.py` to test `sounds` and removed the erroneous
`lost+found` entry from the test `RESERVED` list (which fails sanitization tests
because `+` is stripped to `lostfound`).
