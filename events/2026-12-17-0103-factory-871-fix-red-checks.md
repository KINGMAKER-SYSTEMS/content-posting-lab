# Paint the tick-early flash by frame index (#871)

- time: 01:03
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast)
- worktree: factory/871-fix-red-checks-on-main-backend-p-088355
- type: bug-report
- area: testing

The 60 fps paired case of the tick-early final test failed on main because the source clip had no white frame. The flash was a ±5 ms time window, narrower than one 60 fps frame, so a build that stamps t anywhere but the frame start paints nothing. The fixture now paints that one body frame by index, on one encoder thread, and the luma read still finds the frame when a log line sits between pts_time and YAVG.
_________________________________________________________________________________
