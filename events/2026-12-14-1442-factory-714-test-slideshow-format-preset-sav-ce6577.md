time: [14:42] [12-14-26]
agent: [ocean-codex]
worktree: [714-ce6577]
type: [fix]
area: [backend]

Added TestClient coverage for slideshow preset save/list/get/delete with an isolated
PROJECTS_DIR: round-trip persistence, timestamp-preserving updates, blank names,
contained slugs, corrupt JSON, invalid projects and missing presets. All four
routes now map rejected project names to HTTP 400. Reading corrupt preset JSON
returns a fixed HTTP 500 detail without exposing storage contents or exceptions;
listing continues to skip corrupt files.

Verification: pytest -q tests/test_slideshow_formats_api.py — 13 passed.
