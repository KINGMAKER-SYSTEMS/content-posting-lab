# Persist rule_id and delete the minted CF rule when intake Notion write fails

- time: 06:31
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/934-db37b2
- type: bug fix
- area: routers/pipeline.py

`submit_intake` minted a Cloudflare alias/rule when the request had no
`email_alias`, then wrote Notion. If `create_intake_page` / `update_intake_page`
failed (500/502), the rule stayed in Cloudflare with no record and every retry
minted another orphan. Both failure branches now call `cf_delete_rule` on the
rule this request minted (best-effort; a cleanup failure logs only the
exception class name and never masks the Notion error).

The roster write of `email_alias`, `email_rule_id` and `fwd_destination` now
runs before `sync_into_roster()` and regardless of its outcome, so a sync
failure (`synced: False`) no longer loses the rule id that lets Run Setup skip
a remint. The target row is `mint_integration_id(handle)` — the id the Notion
sync keys rows on — instead of `acct:{_slug_alias(handle)}`, which differed for
handles containing '.' or '_' and left the rule on an orphan row. A blank
`rule_id` (alias minted in step 1) is no longer written as `email_rule_id: ""`,
so it cannot clobber a stored rule id.

Verified with `/tmp/cpl934-venv/bin/python -m pytest -q
tests/test_pipeline_api.py -p no:cacheprovider`: 106 passed, including five new
tests covering rule deletion on Notion create/update failure, cleanup failure
not masking the error, rule persistence when `sync_into_roster` raises, and a
step-1 alias leaving a stored `email_rule_id` untouched.
