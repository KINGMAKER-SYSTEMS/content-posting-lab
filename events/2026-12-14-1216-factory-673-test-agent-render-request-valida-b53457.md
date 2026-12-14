time: [12:16] [12-14-26]
agent: [ocean-antigravity]
worktree: [673-b53457]
type: [test]
area: [backend]

tests/test_agent_renders.py: added parametrized HTTP 400 validation, image-path/data-URI
handling, MIME-sniffing, and build_workflow ValueError tests covering services/agent_renders.py
(_parse_shot, _as_int, _image_magic, _as_data_uri, _prepare), asserting error text, refused
audit-log lines without image bytes, no job creation, and unchanged active/daily caps.
