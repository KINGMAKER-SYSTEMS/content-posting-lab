# Pin delete_job path containment against stored traversal paths

- time: 11:37
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/1019-1fa4c0
- type: test
- area: routers/video.py

`delete_job` resolves each stored `videos[].file` and `videos[].crops[].file`
against the project videos dir and only unlinks targets that stay inside it,
but nothing tested that guard. Added
`test_delete_job_never_unlinks_files_outside_videos_dir` to
`tests/test_video_api.py`: it saves a job whose first video has
`file = "../outside.mp4"` and a `crops` entry `../crop-outside.mp4`, beside a
normal clip `ok.mp4` and its crop `ok-crop.mp4`, creates both outside files
next to the videos dir, then DELETEs the job. The job is gone (also after a
reload from `jobs.json`), `files_removed` is 2, the two real clips are
unlinked and both outside files keep their bytes.

Verified with
`.factory-scratch/venv/py/bin/python -m pytest -q tests/test_video_api.py
tests/test_video_project_confinement.py`: 67 passed. (A throwaway uv venv in
`.factory-scratch/venv` held the requirements because this machine has no
interpreter with `httpx` installed.)
