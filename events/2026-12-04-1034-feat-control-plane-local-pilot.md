time:      [10:34] [12-04-26]
agent:     ocean-claude (claude-code) on local
worktree:  [factory/content-posting-lab-440-9f8614]
type:      [fix]
area:      [control plane tests]

PR #440 CI fix, attempt 2. Adding the `local-h3-vertical` option to POV -
Seasonal changes the bytes of `recipes/content-engine-registry.v1.json`, so
its sha256 moved from `c60eb389…` to `e1895a3e…`. The Scrambler OFF golden
test (`test_off_enqueue_serialization_matches_base_golden`) substitutes that
one reviewed registry hash into the historical golden; it now names the new
hash. Every other field of the dirt-bike fixture job still matches BASE.

Verification: `python3 -m pytest -q tests/test_scrambler_executor_behavior.py tests/test_control_plane_generation.py tests/test_control_plane_ugc_slideshow.py tests/test_content_format_contracts.py`
passed 133 tests.
