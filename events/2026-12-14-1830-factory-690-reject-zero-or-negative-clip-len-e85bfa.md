time: [18:30] [12-14-26]
agent: [ocean-api]
worktree: [690-e85bfa]
type: [fix]
area: [backend]

routers/clipper.py rejects clip lengths that hang or overflow `_plan_segments`. A
shared `_check_clip_bounds` requires finite numbers with 0.5 <= clip_min <= clip_max;
both WebSocket start actions send an `error` event instead of scheduling a pipeline.
`_plan_segments` refuses non-finite durations and plans over 2000 segments. `process_batch`
rejects NaN/inf/non-numeric `clip_length` with 400. Tests cover the bounds, the cap, the
WS error event and the batch endpoint.
