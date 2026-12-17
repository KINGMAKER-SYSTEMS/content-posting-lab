time: [15:00] [12-13-26]
agent: [ocean-deepseek]
worktree: [612-test-retry-cost-total-against-ma-5a4823]
type: [fix]
area: [backend]

`services/moderation_retry.retry_cost_total` feeds `moderationRetryCostUsd` in
four job progress writes, but unlike its sibling `retries_used` it called
`row.get('attempt', 0) >= 1` on whatever it was handed: a non-dict row raised
AttributeError, a non-list `rows` TypeError, a string `attempt` TypeError, and
a bool `costUsd` (True) summed as 1.0 because `isinstance(True, (int, float))`
holds. Any of those would have crashed the runner's progress write. It now
returns 0.0 for a non-dict container and skips a row unless it is a dict whose
`attempt` is exactly an int >= 1 and whose `costUsd` is a non-bool int/float —
the same validation `retries_used` already applied. The round to four places
and the billed-retry meaning are unchanged.

tests/test_generation_moderation_retry.py adds eight unit tests: attempt 0
excluded, attempts >= 1 summed and rounded, missing/None/str/list/dict cost
ignored, bool cost ignored, and a parametrized malformed-input matrix (None,
list, string container; non-list rows; non-dict rows; string, None and bool
`attempt`; no `attempt` field) that asserts no raise, plus one test that good
rows still sum beside malformed ones. `pytest -q
tests/test_generation_moderation_retry.py` passes, 161 tests.
