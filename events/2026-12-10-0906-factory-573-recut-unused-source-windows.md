Time: 09:06
Agent: codex (codex)
Worktree: factory/573-recut-unused-source-windows-with-232c7f
Type: Fix
Area: Control Plane source planning

Source planning could stop a multi-clip batch while a disjoint unused window
remained, if its only fitting duration matched the previous cut. The planner
now uses that window when no usable candidate with a different length exists.
The no-overlap predicate is unchanged. Added a regression test proving both
remaining 5-second regions are cut without overlap. Verified with
`pytest -q tests/test_source_recut_variety.py` (24 passed).
