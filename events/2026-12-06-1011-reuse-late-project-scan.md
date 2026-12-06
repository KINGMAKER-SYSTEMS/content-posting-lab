# 10:11 UTC — reuse finished project scans

- Agent: Codex
- Worktree: `codex/reuse-late-project-scan`
- Type: fix
- Area: project listing and storage status

A folder read that completed after the listing deadline could be dropped before the next listing. The next listing started another read, so a consistently slow folder could be skipped on every request even though each read finished eventually. Health polling could also discard the completed result.

The next listing uses the completed result once. Later listings read the folder again. Health checks the in-memory status without consuming results. A fresh root listing clears finished results for entries that have disappeared.

Maj reproduced the missing project with two consecutive bounded reads on #550 at `1935bd5627`. The repair passed 41 offline project, health, and project-media tests.
