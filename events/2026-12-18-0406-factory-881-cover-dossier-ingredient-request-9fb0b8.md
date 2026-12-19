# Cover Dossier ingredient request contract refusals

- time: 04:06
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/881-9fb0b8
- type: tests
- area: routers/control_plane_dossier.py, tests/test_dossier_ingredients.py

Added `test_request_refuses_invalid_page_id_body_fields_and_schema` in
`tests/test_dossier_ingredients.py` to cover the pre-service contract refusals
in `routers/control_plane_dossier.py` with valid bearer auth and lane:
- out-of-charset `X-RT-Page-Id` (`"acct:truck page"`) -> 400 `"X-RT-Page-Id is invalid"`
- extra and missing body keys -> 400 `"dossier ingredient request fields do not match the contract"`
- wrong `schema` -> 400 `"dossier ingredient request schema mismatch"`

Also monkeypatches `build_dossier_ingredient_catalog` to fail if invoked,
confirming all refusals fail closed before touching services.

Verified with `pytest -q tests/test_dossier_ingredients.py`: 19 passed in 0.44s.
