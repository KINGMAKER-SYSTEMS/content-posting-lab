time:      [23:23] [12-03-26]
agent:     [grok] [grok-4.7]
worktree:  [factory/376-0d13b9]
type:      [workflow]
area:      [backend] [testing]

Resolved the merge conflict in routers/control_plane.py for PR #376.
Main had already moved slideshow job admission and the Syzygy runner out of
that module, so the resolved router keeps the split and has no conflict
markers. Generic slideshow jobs still pin each selected object's indexed
SHA-256 and byte size at admission in routers/control_plane_jobs.py. The
runner in services/control_plane_job_runners.py compares the live index and
the streamed source bytes with that pin before render submission. A legacy
plan without a hash fails as slideshow_source_pin_missing. Curated and
image-video plans keep their existing pins. Agent: grok (grok-4.7) on studio.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_control_plane_slideshow_execution.py tests/test_control_plane_ugc_slideshow.py tests/test_northstar_slideshow_library.py tests/test_slideshow_runner_ownership.py tests/test_slideshow_render_cache_runtime.py tests/test_control_plane_image_video_execution.py tests/test_curated_variants.py tests/test_curated_plan_unsigned_tamper.py tests/test_syzygy_render_key_per_lab_job.py tests/test_coffee_slideshow.py` — 165 passed, 1 skipped, 1 warning. Also `tests/test_control_plane_event_loop_job_store.py::test_slideshow_create_launch_never_reads_the_store_on_the_event_loop` — 1 passed. CI defines no formatter or lint step for these files. No dependency changes. Full suite not run.
_________________________________________________________________________________
