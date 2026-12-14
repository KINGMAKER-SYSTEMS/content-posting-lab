time: [12:17] [12-14-26]
agent: [ocean-api]
worktree: [672-49136e]
type: [fix]
area: [ci]

tools/ci_gate.py: the gate now returns 1 when pytest exits 1 but no FAILED/ERROR
line was parsed, and refuses --write-baseline in that case. Tests added in
tests/test_ci_gate.py (fake Popen and baseline path).
