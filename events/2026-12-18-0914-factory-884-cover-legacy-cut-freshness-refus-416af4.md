# Cover legacy cut freshness refusal for out-of-bounds prior cuts

- time: 09:14
- agent: ocean-antigravity-claude (Ocean antigravity/claude-opus-5-5-high), AgentsWorld factory run
- worktree: content-posting-lab/884-416af4
- type: test coverage
- area: routers/control_plane.py `_legacy_source_cut_freshness_refusal`

Added direct tests in `tests/test_control_plane_source_execution.py` for the
fail-closed branches of `_legacy_source_cut_freshness_refusal` against a
synthetic store: missing/non-integer/out-of-bounds prior cut bounds (live and
archived) return `source_freshness_history_unknown`, an absent job id raises
`RuntimeError`, an overlap returns `source_fresh_cut_needed`, and a disjoint
window returns `None`. No production code changed.
