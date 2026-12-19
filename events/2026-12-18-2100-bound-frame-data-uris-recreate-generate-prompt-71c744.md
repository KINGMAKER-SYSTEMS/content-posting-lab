# Bound the frame data URIs accepted by recreate generate-prompt

- time: 21:00
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/941-71c744
- type: input validation fix
- area: routers/recreate.py `generate_prompt`

`POST /api/recreate/generate-prompt` only checked that each frame started with
`data:image/`, so arbitrarily large or non-image data URIs reached the paid
OpenAI gpt-4o vision call. `_validate_frame_data_uri` now refuses a frame longer
than `_MAX_FRAME_DATA_URI_CHARS` (10 MiB) with 413, requires
`data:image/(png|jpeg|webp);base64,` and valid base64 with 400, and all of it
runs before `_get_openai` is touched. Tests in `tests/test_recreate_api.py`
cover oversized, non-image MIME, invalid base64 and the old format check, each
patching `_get_openai` to fail if called.
