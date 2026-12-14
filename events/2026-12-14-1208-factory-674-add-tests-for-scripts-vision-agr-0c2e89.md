time: [12:08] [12-14-26]
agent: [ocean-antigravity]
worktree: [674-0c2e89]
type: [test]
area: [backend]

Added unit tests in tests/test_vision_agreement.py covering scripts/vision_agreement.py
preflight(), run(), and _ask(): preflight refusal on load >= --max-load, non-resident
model, running/pending ComfyUI queue, and None on idle or unreachable ComfyUI; run()
exit code 3 with REFUSED output; periodic re-checks every _RECHECK_EVERY (10) frames
recording stopped and partial results; error:* verdicts counted as wrong in rate but
excluded from answered; confusion matrix counts; --reference taking min(known-answer
rate, agreementWithStudio) and skipping reference when CONTENT_LAB_VISION_API_KEY is
missing; and compatibility of the written agreement record with backend_order._agreement_passed.
