# Test the agent render cancellation branch

- time: 21:07
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/1030-cb1d21
- type: test
- area: services/agent_renders.py, tests/test_agent_renders.py

`run_job` catches `asyncio.CancelledError`, finishes the job as `failed` with
`render was cancelled` and its `finally` clears both image data URIs from the
snapshot, but no test exercised that branch; `renders.reset()` cancelling
tasks was untested for job state and memory clearing. New async test
`test_cancelling_the_render_fails_the_job_and_clears_images` accepts a job via
`renders.accept` with start and end image data URIs, monkeypatches
`renders._generate` to await forever, schedules with `renders.schedule`,
cancels the task and asserts the public job state is `failed` with error
`render was cancelled` and both snapshot image fields are `None`.

Verified with `.factory-scratch/venv/bin/python -m pytest -q
tests/test_agent_renders.py` (narrow file for the changed area): 97 passed.
(The scratch venv exists because this machine's interpreter is missing
`aiogram`, which `tests/conftest.py` needs via `import app`.)
