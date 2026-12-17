# Pin the known-seed source job to the stand-in clip

- time: 01:00
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: content-posting-lab/819-08bdd6
- type: test fix
- area: tests/test_control_plane_source_execution.py

`test_runner_fails_a_job_whose_page_seed_history_is_unknown` failed in CI
because the control job (empty `seedUnknownPages`) came back `failed` instead
of `completed`. The unknown-page job still fails closed before it cuts. The
control job does cut, and its plan seed includes the job id, so the tie-break
can land anywhere on the 180s fixture master. The stand-in file is 10s, so a
late window makes ffmpeg fail the job that should complete. The control cut
is now pinned to the first frame, the same way the other runner tests do, and
the unknown-page failure must name `page_seed_unknown`.
