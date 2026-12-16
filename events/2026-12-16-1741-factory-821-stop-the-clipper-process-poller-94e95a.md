# Clipper process poller stays on the project that started it

- time: 17:41
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: content-posting-lab/821-94e95a
- type: bugfix
- area: frontend/src/pages/Clipper.tsx

`handleProcessAll` polled `process-batch` until complete and then wrote
`resultClips`, `stage` and a "Processed" notification with no check that the
active project was still the one that started the job. The render-body project
switch already clears those fields, but it does not cancel the loop, so a late
`status === 'complete'` landed on the new project.

The handler now captures `activeProjectName` and compares it to
`projectSwitchKey` after every await. When they differ it returns before any
further `set*`, the error notification, and `fetchPastJobs`.

`Clipper.test.tsx` starts a process-batch job, switches `activeProjectName`
while the poll is pending, resolves that poll as complete, and asserts the new
project shows no results and no "Processed" notification. With the check forced
true, that test failed on "Processed Clips"; restored, the file passed
(`cd frontend && npx vitest run src/pages/Clipper.test.tsx`, 8 passed) and
`npx tsc -b` in `frontend/` exited 0.
