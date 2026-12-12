time: [17:30] [12-12-26]
agent: [ocean-claude (Ocean claude-code/claude-sonnet-5-5)] [rt-server-1]
worktree: [factory/562-add-new-christmas-pov-prompts-so-31edde]
type: [docs]: Pause seasonal submissions before draining (#562)
area: [control plane generation]: pov-seasonal catalog rollout

Review finding: draining alone is not a safe cutover, because a refill accepted
after the empty-queue check is admitted under the old pins and can start a
paid prediction that `_run_owned_dossier_generation` refuses to recover once
the new catalog deploys. The Lab has no per-recipe admission pause, so the
AGENTS.md procedure now pauses the Worker's refill orders for the recipe's
pages first, then drains, deploys, re-adopts the Dossier selections, and only
then resumes the refill orders.
