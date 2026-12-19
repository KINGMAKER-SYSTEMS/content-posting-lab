# Resolve merge conflicts for pipeline intake ghost-row fix

- time: 11:57
- agent: ocean-api (Ocean anthropic/claude-sonnet-5-5), AgentsWorld factory run
- worktree: content-posting-lab/924-d165f2
- type: merge conflict resolution
- area: routers/pipeline.py, tests/test_email_destinations_and_slack_scrub.py

Resolved conflicts after main moved. In `routers/pipeline.py` kept the PR's
post-sync block that updates only an existing roster row (no `_slug_alias`
insert) and kept main's pre-sync `rule_fields` write on `mint_integration_id`.
In the test file kept main's comment and the slug-row assertions, dropping the
old dotted-row asserts. Ran `pytest -q tests/test_email_destinations_and_slack_scrub.py tests/test_pipeline_api.py`: 161 passed.
