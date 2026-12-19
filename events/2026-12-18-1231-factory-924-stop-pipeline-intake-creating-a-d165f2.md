# Stop pipeline intake creating a ghost roster row for dotted handles

- time: 12:31
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/924-d165f2
- type: bug fix
- area: routers/pipeline.py

`submit_intake` ended with `set_page(f"acct:{_slug_alias(handle)}", ...)`, while
the Notion sync mints ids with `mint_integration_id` (`slugify`, which collapses
every run of non-[a-z0-9] to '-'). For a handle like `joy.to.the.world709` the
two differ, so `set_page` created a second, otherwise-empty roster row holding
only the alias.

The post-sync write now resolves the row the sync created, first by
`notion_page_id` and then by `mint_integration_id(handle)`, and updates only
that existing row; when neither exists the write is skipped. A non-empty
`rule_id` is still recorded, and an empty one no longer overwrites the row's
`email_rule_id`.

`tests/test_pipeline_api.py::test_submit_intake_updates_synced_slugified_row_without_ghost`
mocks `sync_into_roster` to write the slugified `acct:a-b-c` row, submits an
intake for `a.b_c`, and asserts the roster has exactly one page with the alias
attached. Verified with `PYTHONPATH=.factory-scratch/pydeps python3 -m pytest
-q tests/test_pipeline_api.py`: 102 passed.
