# Bind the jobs snapshot to its committed file identity

- time: 04:32 ET
- agent: Codex
- worktree: codex/content-lab-capability-stat
- type: performance
- area: job-store write and snapshot publication

Build the in-memory indices before renaming the file, and collect the
committed inode's metadata through its still-open descriptor. The writer
only publishes when the path still points to those bytes. A fixture verifies
that an external replacement during the write handoff supplies its own
snapshot. The hosted timing limits and concurrent write floor are unchanged.
