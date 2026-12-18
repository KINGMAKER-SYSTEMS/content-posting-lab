# Cover local-worker long-poll claim with wait > 0

- time: 21:15
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/958-42d88e
- type: tests
- area: routers/local_worker.py

Every HTTP test of `POST /api/local-worker/claim` used the default `wait=0`, so
the long-poll loop, the `_MAX_CLAIM_WAIT_SECONDS` clamp and the negative-wait
clamp in `routers/local_worker.py:claim` were unexercised. `tests/test_local_worker.py`
now has three async tests:

- `test_claim_long_poll_returns_a_job_enqueued_after_the_first_poll` enqueues a
  job after the first poll and asserts the long-poll returns it (a removed
  `asyncio.sleep` spins to the deadline and returns null instead).
- `test_claim_with_a_negative_wait_returns_at_once` asserts `wait=-1` answers
  `{"job": null}` well inside one sleep slice.
- `test_claim_clamps_an_over_large_wait` shrinks `_MAX_CLAIM_WAIT_SECONDS`,
  requests `wait=9999` under a `wait_for` guard, and asserts the request
  returns inside the cap rather than hanging or dropping the wait.

Verified with `pytest -q tests/test_local_worker.py` (30 passed).
