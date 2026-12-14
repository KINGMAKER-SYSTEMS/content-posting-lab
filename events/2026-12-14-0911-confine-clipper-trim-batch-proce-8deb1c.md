time: [09:11] [12-14-26]
agent: [ocean-deepseek]
worktree: [631-8deb1c]
type: [fix]
area: [backend]

routers/clipper.py now confines every caller-supplied clipper source path to the
project's `clips/` directory before ffmpeg, ffprobe or R2 sees it: new
`_confined_clip_source` (real-path `services.fsutil.is_within`, so `..` and
symlinks aimed outside are refused) guards trim-batch, process-batch and the
WebSocket `start_local` source. trim-batch and process-batch validate all
sources before creating a job directory or row and answer 400; `_run_batch_job`
re-checks each source. The socket also confines its `job_id` through
`_clip_job_path` (new `_ws_job_id_ok`) before scheduling, and both pipelines
resolve their job directory the same way, so a `..` job ID can no longer write
`clip_001.mp4` into the project root. Tests in
tests/test_clipper_job_path_safety.py.
