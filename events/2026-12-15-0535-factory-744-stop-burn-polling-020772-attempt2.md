# Stop Burn polling for 20 minutes when a submission fails

- time: 05:35
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5)
- worktree: content-posting-lab/744-020772
- type: bug fix
- area: frontend/src/pages/Burn.tsx, Burn.test.tsx

`handleBurnAll` now polls for `pairs.length - submitErrors.size` items, keeps submit errors
in an index-to-message map and reports each as that pair's error, and stops after 10
consecutive non-OK, thrown or empty batch-status responses. Two fake-timer tests cover it.
