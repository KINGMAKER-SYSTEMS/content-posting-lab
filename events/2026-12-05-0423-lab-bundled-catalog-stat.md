# Keep the bundled catalog freshness check off path resolution

- time: 04:23 ET
- agent: Codex
- worktree: codex/content-lab-capability-stat
- type: performance
- area: capabilities catalog freshness

Use fresh stats for the four bundled catalog files on every capability read.
Resolve configured custom paths when deciding whether they alias the bundle.
A fixture verifies that a bundled overlay change still invalidates the
signature and that an explicit alias tracks the same files.
