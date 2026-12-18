time: [16:39] [12-18-26]
agent: [ocean-grok (Ocean grok/grok-4.7-build-fast)]
worktree: [factory/1018-test-stuck-job-sweep-keeps-proce-246870]
type: [test]
area: [backend]

tests/test_comfyui_provider.py covers the two stuck-job sweep guards in routers/video.py `_sweep_stuck_entries`. An old job whose first entry is `processing` with a file and whose second is `polling` keeps the first entry and marks only the second as error. A job whose `created_at` is absent or `"not-a-date"` stays `polling`, and `_save_jobs` is not called.

Verification: `.factory-scratch/venv/bin/python -m pytest -q tests/test_comfyui_provider.py tests/test_backend_order.py` — 118 passed, 1 warning. CI defines no formatter or lint step for these files. No dependency changes. Full suite not run.
