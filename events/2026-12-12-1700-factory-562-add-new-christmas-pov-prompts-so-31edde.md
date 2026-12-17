time: [17:00] [12-12-26]
agent: [ocean-claude (Ocean claude-code/claude-sonnet-5-5)] [rt-server-1]
worktree: [factory/562-add-new-christmas-pov-prompts-so-31edde]
type: [docs]: Rollout prerequisite for the Christmas catalog change (#562)
area: [control plane generation]: pov-seasonal in-flight jobs

Review finding: `_run_owned_dossier_generation` compares a saved job's
executor, catalog and format-contract pins with the deployed ones before
checkpoint recovery. A `pov-seasonal` job queued or running when the expanded
catalog deploys would therefore fail as `recipe_executor_unavailable`, even
with a paid prediction in flight. AGENTS.md now makes draining active
`pov-seasonal` jobs a prerequisite of any change to `christmas_pov.v1.json`.
For this rollout the only page, joy.to.the.world709, has had every refill
refused since 2026-12-05, but confirm it has no queued or running job before
deploying.
