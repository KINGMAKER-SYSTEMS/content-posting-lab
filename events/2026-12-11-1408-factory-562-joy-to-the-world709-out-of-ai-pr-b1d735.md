time: [14:08] [11-12-26] America/New_York
agent: [grok] [grok-4.7]
worktree: [factory/562-joy-to-the-world709-out-of-ai-pr-b1d735]
type: [bugfix]: Correct the Christmas scene index and prompt-exhaustion remedy
area: [backend]: seasonal prompt bank test and zero-plan reasons

Both Codex findings on ed00074f were right. The appended covered-timber-arcade
scene is catalog index 16; index 17 is the canal path. `prompt_inventory_exhausted`
reserves combinations only while a generated job is queued or running, and
completed prompts stay eligible for every generated format. The remedy again
says that capacity clears when those jobs finish. The 37-scene Christmas bank
is unchanged.

Verification: `.factory-scratch/venv/bin/python -m pytest -q -p no:cacheprovider --tb=short tests/test_control_plane_generation.py::test_christmas_prompt_bank_extends_the_original_scenes_without_repeats tests/test_no_silent_zero_plan.py::test_prompt_inventory_exhaustion_reason_clears_when_active_jobs_finish tests/test_no_silent_zero_plan.py::test_source_dna_and_generated_reason_codes_are_registered_and_terminal` — 3 passed in 0.38s at 2026-12-11T19:07:47Z (HEAD ed00074f, dirty). `git diff --check` passed. `.github/workflows/tests.yml` has no Python formatter or lint step. No dependency changes. Full suite not run. A live Worker refill for joy.to.the.world709 was not run.
