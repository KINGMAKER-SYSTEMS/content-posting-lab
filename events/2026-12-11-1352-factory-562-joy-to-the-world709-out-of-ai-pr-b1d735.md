time: [13:52] [11-12-26] America/New_York
agent: [codex] [codex]
worktree: [factory/562-joy-to-the-world709-out-of-ai-pr-b1d735]
type: [bugfix]: Issue #562 Christmas prompt inventory refill
area: [backend]: seasonal generated capability and prompt bank

Expanded the scoped `christmas-pov` prompt catalog with 20 distinct scene
variations, raising its prompt space from 320 to 740 combinations while
preserving the original scenes and provider/look controls. Updated the shared
`prompt_inventory_exhausted` remedy to tell supply tooling that the recipe is
out of unused prompts and needs new variations. Added tests for the prompt-bank
size/uniqueness and the actionable reason wording.

Verification: `pytest -q tests/test_control_plane_generation.py tests/test_no_silent_zero_plan.py` could not run because pytest is not installed (`python3 -m pytest --version` reports `No module named pytest`). `python3 -m json.tool recipes/generation/christmas_pov.v1.json`, Python compilation of the edited modules/tests, and a direct JSON assertion of 37 unique scenes / 740 combinations passed. Live Worker refill and ready-count check remain pending deployment and provider execution.
