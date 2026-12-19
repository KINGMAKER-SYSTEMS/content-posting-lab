# Test ambiguous capability intent resolution fails closed

- time: 04:45
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/876-cb9bfc
- type: test
- area: routers/control_plane_roster.py

`_current_intent_for_capabilities` returns None when one migrated operational
page id has publications whose asserted Notion identities resolve to two
different current intents, but nothing exercised that branch. Added
`test_ambiguous_publication_identities_fail_closed_for_capabilities` to
`tests/test_control_plane_external_pages.py`: two Notion roster rows are seeded,
each publication is registered through `recipes.register_recipe` with the
canonical intent (and distinct intent hash) that `_current_master_pages_intent`
resolves for its asserted identity, and the test asserts
`_current_intent_for_capabilities(PAGE_ID)` is None and
`GET /api/control-plane/v1/capabilities` answers `capabilities: []`.

Verified with `pytest -q tests/test_control_plane_external_pages.py
tests/test_control_plane_capability_auth.py` (28 passed) and
`tests/test_northstar_slideshow_library.py` (11 passed). Temporarily softening
the resolver to pick an arbitrary candidate fails the new test, so the branch is
now covered.
