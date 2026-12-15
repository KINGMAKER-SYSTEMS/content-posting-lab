time: [20:00] [12-14-26]
agent: [ocean-api]
worktree: [718-996d0a]
type: [test]
area: [backend]

tests/test_scrambler_grade_gate.py: pins the darker-grade gate. grade_allowed_for_look
ceiling and its None/string/NaN branches; _candidate and _walk_exhaustive never draw
grade when grade_allowed is False (grade-heavy weights, 400 seeds) and keep the delta
at 0.0; with grade allowed, _grade_delta stays in [0.004, 0.040] on the 0.001 grid.
No service code changed.
