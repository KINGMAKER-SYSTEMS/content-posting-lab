# Seed-history runner test pins the control cut

- time: 18:51
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast)
- worktree: factory/830-fix-red-checks-on-main-backend-p-d38a13
- type: bug-report
- area: testing

`test_runner_fails_a_job_whose_page_seed_history_is_unknown` failed on main
because the control job, the one whose page seed was cleared, was planned
somewhere in the 180s master and then cut from a 10s fixture file. Linux
ffmpeg exits non-zero on that seek, so the job was stored as failed. The
unknown-seed job still fails closed before any encode. The control cut is
now pinned to the first frames of the fixture, and the unknown job must
name `page_seed_unknown`.
_________________________________________________________________________________
