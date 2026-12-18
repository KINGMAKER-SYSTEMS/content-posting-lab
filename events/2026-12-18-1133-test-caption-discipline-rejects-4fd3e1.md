# Test caption discipline rejects boolean, NaN and negative share

- time: 11:33
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/1020-4fd3e1
- type: test
- area: services/caption_discipline.py

`tests/test_caption_discipline.py` now exercises `validate_caption_discipline`
directly instead of only through the recipe route. It asserts `slingshotShare`
`True`, `False`, `-0.01`, `1.01`, `NaN`, `±Infinity`, `"0.5"`, `[]` and `{}`
raise `ValueError` (a boolean would otherwise read as 1 or 0 because `bool` is
an `int`), that 0 and 1 and in-range floats are accepted, and that extra, missing
or non-dict selections fail the exact schema-key check. No production code
changed.

Verified with `PYTHONPATH=<shared site> python3.11 -m pytest -q
tests/test_caption_discipline.py tests/test_captionless_pool_recipe.py
tests/test_control_plane_recipes.py`: 89 passed.
