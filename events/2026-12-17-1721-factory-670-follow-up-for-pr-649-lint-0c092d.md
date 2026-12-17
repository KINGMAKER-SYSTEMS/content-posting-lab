# Check ruff lint and formatting on PR #649's generation-resume change

- time: 17:21
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/670-0c092d
- type: lint fix
- area: services/control_plane_job_runners.py, tests/test_qa_gate_generation_wiring.py

PR #649 changed `_run_owned_dossier_generation` and
`tests/test_qa_gate_generation_wiring.py`, but its review could not install
`ruff` (disk quota), so no lint or formatter check ran. With `ruff 0.17.8`
installed from the local cache:

`ruff check` on both changed files reported pre-existing findings only (none on
PR #649's added lines): unsorted imports, `timezone.utc` instead of
`datetime.UTC`, deliberate `RuntimeError` raises after type checks (TRY004) and
broad `except Exception` handlers (BLE001), plus two directly-called lambdas
(PLC3002) and unused `tmp_path` unpacking (RUF059) in the test file. The import
order and `UTC` alias are fixed, the intentional checks carry `# noqa`, and the
test helpers no longer call lambdas directly; the whole test file is
`ruff format`-clean.

`ruff format --check` still reformats untouched code in
`services/control_plane_job_runners.py` (about 1,080 lines of pre-existing
aligned-continuation style); reformatting that file in full would exceed the
600-line outside-tests PR limit, so only the PR #649 hunks are ruff-formatted
there.

Verified: `ruff check services/control_plane_job_runners.py
tests/test_qa_gate_generation_wiring.py` and `ruff format --check
tests/test_qa_gate_generation_wiring.py` pass; `.factory-scratch/venv/bin/python
-m pytest -q tests/test_qa_gate_generation_wiring.py` — 9 passed in 337.62s.
No dependency or lockfile changed.
