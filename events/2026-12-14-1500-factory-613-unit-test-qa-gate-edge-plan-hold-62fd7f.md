time: [15:00] [12-14-26]
agent: [ocean-claude]
worktree: [613-62fd7f]
type: [test]
area: [backend]

Pure tests in tests/test_qa_gate.py for qa_gate.edge_plan (hold limit and
limit+1, fade, head/tail black runs, black_min_s, qa_tail_cut, None branches),
ending_fits (window edges, outside, slack) and scan_orientation with an
unreadable frame. A `no_ffmpeg` marker (pytest.ini) lets them run without
ffmpeg; the file's other tests still skip there.
