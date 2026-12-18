# Ignore valid-JSON jobs.json that is not a job map

- time: 21:05
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/1015-66bccb
- type: bug fix
- area: routers/video.py

`_load_jobs` caught only `json.JSONDecodeError`/`OSError`. A `jobs.json` whose
top level was valid JSON but not an object (`[]`, `null`) raised `AttributeError`
on `data.items()`, and a job entry that was not an object (or whose `videos` was
not a list of objects) raised on `job.get`/`v.get`, so `GET /api/video/jobs` and
`GET /api/video/jobs/{id}` returned 500 instead of the existing corrupted-store
behaviour.

The parse is now split out and the shape validated: a non-object top level logs
one error and returns; a non-object job entry, or one whose `videos` is not a
list of objects, logs and is skipped, so no bogus job enters the in-memory map.

`tests/test_video_api.py` adds a parametrized unit test over `[]`, `null`,
`{"j": []}` and `{"j": {"videos": ["not-an-object"]}}` calling `_load_jobs`, and
a client test asserting `GET /api/video/jobs` answers 200 with `[]` and
`GET /api/video/jobs/j` answers 404 with nothing loaded. Verified with
`python3.12 -m pytest -q tests/test_video_api.py`: 54 passed.
