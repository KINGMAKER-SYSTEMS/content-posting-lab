# Check the live CF rule's alias before deleting it for an empty-rule-id page

- time: 12:29
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/925-ffe7cd
- type: bug fix
- area: routers/email_routing.py

`DELETE /api/email/rules/{rule_id}?integration_id=...` only refused a
mismatched page when the page's `email_rule_id` was a different non-empty
value. Pages minted in step 1 or hydrated from Notion have `email_rule_id: ""`
or none, so deleting another page's rule passed the guard: Cloudflare dropped
that page's forwarding rule and `set_page` wiped the named page's alias.
When the page has no recorded rule id, the route now lists the live CF rules
and refuses with 409 unless the target rule's matcher names that page's
recorded `email_alias`; a matcher mismatch, missing rule or absent alias
refuses before any delete or roster write.

Verified with `python3 -m pytest -q tests/test_email_routing_api.py -k delete`
(new mismatched-empty-id 409 test and matching-alias allow test, plus the
existing delete-route tests): 7 passed on the sync endpoint tests. (The site
path `.factory-scratch/pylibs` supplied `aiogram` because this machine's
environment lacks it and `tests/conftest.py` imports `app`; the local pytest
also lacks pytest-asyncio, so the async service tests are exercised by CI.)
