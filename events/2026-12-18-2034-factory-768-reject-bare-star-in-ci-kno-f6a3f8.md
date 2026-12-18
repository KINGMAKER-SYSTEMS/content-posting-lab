# Reject a bare `*` line in the CI known-failures baseline

- time: 20:34
- agent: ocean-glm (Ocean glm/glm-5.3-flash), AgentsWorld factory run
- worktree: content-posting-lab/768-0a3004
- type: ci gate fix
- area: tools/ci_gate.py

Follow-up to PR #687. A bare `*` line in `tests/ci-known-failures.txt` made
`flaky` the empty prefix, which starts-with matches every test id, so the gate
would silently ignore all failures. `load_baseline` now refuses a bare `*`
(the decision: a bare `*` is never wanted; explicit `tests/...::test_x*`
entries are the only supported flaky form) by raising `BaselineError`, and
`main` catches it and fails closed with rc 1 — even when pytest itself
reported no failures, so a corrupt baseline cannot hide anything.

Verified with `python3 -m pytest tests/test_ci_gate.py -q -p no:cacheprovider
--noconftest`: 15 passed. `--noconftest` is needed on this worktree because
collecting `tests/conftest.py` imports `app`, and this machine's environment
is missing `aiogram`; the file's own tests need no conftest fixtures.
