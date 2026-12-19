# Test transform manifest parsing drops invalid motion values

- time: 21:05
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/1023-a66c01
- type: tests
- area: services/clip_transforms.py

`transforms_from_manifest` already refused non-dict manifests (`None`) and
unknown `motion` strings (anything outside `MOTIONS` collapses to `None`, so a
made-up value can never reach `_motion_graph` and a bogus filtergraph), but the
issue's tests sweep found no test pinning that. Added
`test_manifest_parser_refuses_non_dicts_and_invalid_motion` to
`tests/test_clip_loop_swap.py`: it asserts `None`, `[]` and a string parse as
`None`; that an unknown `motion` value (`"zoom_out"`) is dropped, including
when a boolean slips into the `motion` slot; that the boolean-ish switch fields
coerce by truthiness exactly as the existing `bool()` calls do (truthy junk
flips the flag, falsy junk keeps it off); and that a valid `motion` still
parses inside an otherwise junky manifest.

Verified with `pytest -q tests/test_clip_loop_swap.py`: 13 passed (the file's
tests only).
