time: [05:07] [12-14-26]
agent: [claude-duet]
worktree: [duet/issue-652]
type: [ci]
area: [workflows]

Main read red at abcfdfd because its backend suite was cancelled, not because a
test failed: `tests.yml` used `cancel-in-progress: true` for every ref, so the
next merge to main cancelled the running suite (09:42Z, mid-pytest), and the
always-run "backend (pytest, regressions only)" gate then failed on a
`cancelled` result. AgentsWorld read that as a red main and held merges.

`cancel-in-progress` is now `${{ github.ref != 'refs/heads/main' }}`: pull
request branches still drop superseded runs, and every main commit keeps its own
full run. The gate stays strict. Verified the YAML parses and the expression is
the one GitHub documents for this; no Python or frontend change. Issue #652.
