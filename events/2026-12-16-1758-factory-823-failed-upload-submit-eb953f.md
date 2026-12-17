# Distribution: failed upload submit keeps the form

- time: 17:58
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: factory/823-test-that-a-failed-upload-submit-eb953f
- type: test coverage
- area: frontend

`submitUpload` in `Distribution.tsx` was only covered through the pure
`buildUploadSubmitRequest` helper. `Distribution.test.tsx` now renders the page,
fills the Uploads form, and posts it. The POST body must equal
`buildUploadSubmitRequest` for those fields. A 503 that carries `detail` notifies
that text; a 503 whose body cannot be read notifies `Upload unavailable`. Neither
clears the description, hashtags, sound, schedule, or day, and neither closes
the form or queues a job.
