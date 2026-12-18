# Cover lyric-timing binding refusal on the artifacts read

- time: 09:44
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/878-f83b41
- type: test coverage
- area: tests/test_control_plane_lyric_video.py

`_artifact_lyric_timing` in `routers/control_plane_artifacts.py` answers 409
`lyric_timing_binding_invalid` when a lyric-video clip's persisted
`lyricTiming` no longer matches `managed_lyric_binding(...)`, when the job is
not completed, or when the registered publication no longer resolves. None of
that path was tested. Added a completed lyric-video artifacts fixture over a
synthetic timing set and the real binding, asserting the 200 baseline carries
the bound evidence and that mutating `clips[0].lyricTiming`, the registered
publication, or the job status answers 409 with that detail instead of 200.
Verified with `python3 -m pytest tests/test_control_plane_lyric_video.py -q -p
no:cacheprovider --noconftest`: 9 passed.
