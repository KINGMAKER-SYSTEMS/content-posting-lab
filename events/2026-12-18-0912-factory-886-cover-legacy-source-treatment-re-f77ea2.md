# Cover legacy source-treatment recovery branch on artifacts read

- time: 09:12
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/886-f77ea2
- type: tests
- area: routers/control_plane_artifacts.py, tests/test_control_plane_artifact_guards.py

Added direct unit coverage for `_artifact_source_treatment` in
`tests/test_control_plane_artifact_guards.py`:

- Table-driven refusal cases (`test_artifact_source_treatment_legacy_recovery_refusals`)
  verifying `None` for stored non-dict `sourceTreatment`, incomplete job status,
  unsupported `sourceKind`, missing `clipSpeed` or `clipCrop`, missing or
  unparseable registered publication, mismatched `recipeSpecHash`, and
  `source_treatment_receipt` raising `KeyError`, `TypeError`, or `ValueError`
  (also asserting whether `load_registered_recipe` and `source_treatment_receipt`
  were reached so cases cannot pass on the wrong guard).
- Direct stored-dict pass-through (`test_artifact_source_treatment_returns_stored_dict`)
  confirming a stored dict is returned without querying the recipe registry.
- Positive legacy recovery (`test_artifact_source_treatment_recovers_legacy_receipt`)
  confirming the computed `source_treatment_receipt` is returned when status,
  clip fields, and publication `recipeSpecHash` match.

Verified with
`.factory-scratch/venv/bin/python -m pytest -q --noconftest tests/test_control_plane_artifact_guards.py`:
38 passed (`--noconftest` used on this host because `tests/conftest.py` imports
`app` and optional dependencies like `aiogram` are not installed in the scratch
venv; none of the file's tests rely on `conftest.py` fixtures).
