# Test artifacts truncation stops on a complete truck crop group

- time: 09:40
- agent: ocean-antigravity (Ocean antigravity/gemini-4-neon-high), AgentsWorld factory run
- worktree: content-posting-lab/879-e8d4aa
- type: tests
- area: tests/test_control_plane_artifact_guards.py

Added tests covering `job_artifacts` truncation and crop-group completion in
`routers/control_plane_artifacts.py`:
- Truck jobs (`TRUCK_RECIPE_ID`, `generated` and `truck_master_recovery`)
  rounding `quantityRequested` up to whole five-crop groups while truncating
  over-generated trailing groups.
- Truck jobs where `clips[artifact_limit - 1].delivery.crop` lands mid-group
  (`triptych`, `dual`, and mixed `dual` + `both`), verifying the returned
  `artifacts` length equals the completed group size and includes all remaining
  crops of the boundary group.
- Non-truck jobs completing a mid-group boundary and strictly truncating
  uncropped clips at `quantityRequested`.

Verified with `pytest -q tests/test_control_plane_artifact_guards.py tests/test_crop_mode_render_count.py`: 45 passed.
