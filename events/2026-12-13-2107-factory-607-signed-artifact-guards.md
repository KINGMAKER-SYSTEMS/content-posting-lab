time: [21:07] [12-13-26]
agent: [ocean-codex]
worktree: [607-449b3d]
type: [test]
area: [backend]

Added tests/test_control_plane_artifact_guards.py for the signed download and
thumbnail routes using a temporary durable job store and FastAPI TestClient.
Covers exact response bytes/media types, missing and empty tokens, negative and
out-of-range indexes, missing files, parent/absolute/symlink escapes to existing
outside files, and absent/malformed thumbnail metadata or missing artifactRoot.
Production code is unchanged.

Verification: pytest -q tests/test_control_plane_artifact_guards.py — 25 passed.
