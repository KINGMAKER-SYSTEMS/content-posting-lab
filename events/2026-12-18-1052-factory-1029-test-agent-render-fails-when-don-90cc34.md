# Test agent render fails when the done entry has no output file

- time: 10:52
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/1029-90cc34
- type: test
- area: tests/test_agent_renders.py

Issue #1029 asked for a regression test for the missing-output-file guard in
`services.agent_renders._generate`: when `providers.base.generate_one` marks the
holder entry `done` with a `file` name that is never written, the guard raises
`RuntimeError("render finished without an output file")` and `run_job` reports
the job `failed` with `output_path=None`, instead of returning a non-existent
path as success.

Added `test_a_done_entry_without_an_output_file_fails_the_job` to
`tests/test_agent_renders.py`. It monkeypatches
`providers.base.generate_one` with an async fake that sets
`status='done'` and `file='missing.mp4'` on the holder entry without writing
anything, posts a render through the router client, waits for the terminal
state with the existing `_until` helper, and asserts `failed`, the exact error
string and `output_path is None`. No production code changed; the guard
already behaves correctly.

Verified with `.factory-scratch/venv/bin/python -m pytest -q
tests/test_agent_renders.py`: 97 passed (96 existing + this one), and the new
test alone passes as well. The scratch venv was built with `uv` because the
host Python lacks `httpx`/`pytest`.
