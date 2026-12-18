# Cover post-render readiness not_started state

- time: 09:00
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/959-2c38c5
- type: test
- area: routers/post_renders.py

`routers/post_renders.py` `readiness` returns `not_started` when
`CONTENT_LAB_POST_RENDER_ROOT` is set but `_started_service` is still `None`
(the lifespan never ran `start_workers`). No test covered that branch, so a
refactor returning `healthy`/`disabled` there, or dropping the state from
`/api/ready`, could pass. Added
`test_readiness_not_started_when_lifespan_never_started_workers` to
`tests/test_post_render_jobs.py`: it sets the env var, clears
`_started_service`/`_startup_failure`, stubs
`app.start_post_render_workers` to a no-op for that lifespan, and asserts
`/api/ready` answers 503 with `post_render.state == "not_started"`.
