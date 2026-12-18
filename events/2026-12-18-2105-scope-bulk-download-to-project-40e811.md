# Scope bulk-download jobs to the requested project

- time: 21:05
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/1016-40e811
- type: bug fix
- area: routers/video.py

`bulk_download` accepted a `project` but, unlike `bulk_delete`, never checked
`job.get("project") == project`: it looked up any job ID in the global `jobs`
map and joined the job's file names under the requested project's videos
directory. Two projects with the same relative clip name let a foreign job ID
put the requested project's file in the ZIP under the foreign job's folder.

`bulk_download` now skips jobs whose stored project differs from the requested
project, matching `bulk_delete`'s guard. The new
`test_bulk_download_skips_job_from_another_project` creates jobs in projects
`bulk-dl-a` and `bulk-dl-b`, requests a download for project A whose job_ids
include job B, and asserts the ZIP contains only `job-a/a.mp4` and B's file is
untouched.

Verified: `pytest -q tests/test_video_api.py` — 48 passed.
