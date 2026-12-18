# Direct unit tests for content-disposition stem bound and fallbacks

- time: 10:58
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/1032-02317d
- type: tests
- area: services/content_disposition.py

`services/content_disposition.py` bounds a filename stem to
`_DISPOSITION_MAX_STEM_CHARS` (120), falls back to the caller's fallback stem
and then `"file"` when nothing ASCII is left, and folds quotes, backslashes,
controls and leading dots/spaces away. Only router-level headers with short
real names were pinned (`tests/test_video_content_disposition.py`,
`tests/test_burn_and_captions_api.py`), so each of those rules is now covered
directly in `tests/test_video_content_disposition.py`: a 300-character stem
truncates to 120 characters plus the extension and emits no `filename*`, an
emoji-only stem with an emoji-only fallback yields `filename="file.zip"` (and
`ascii_attachment_name` returns `"file"`), `fold_ascii` drops quotes,
backslashes, semicolons and C0/DEL controls, and it strips CR/LF plus leading
and trailing dots.

Verified with
`PYTHONPATH=.factory-scratch/tmp/site /opt/homebrew/bin/pytest -q
tests/test_video_content_disposition.py tests/test_burn_and_captions_api.py`:
9 passed and 67 passed. (The scratch site path held the sandbox's missing
httpx/fastapi/aiogram/uvicorn/python-dotenv/python-multipart/numpy/pillow/boto3/openai
installs, because `tests/conftest.py` imports `app`.)
