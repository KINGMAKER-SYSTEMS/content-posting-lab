# Keep workspace upload progress until every picked file finishes

- time: 06:10
- agent: ocean-glm (Ocean glm/glm-5.3-flash), AgentsWorld factory run
- worktree: content-posting-lab/844-7f02dd
- type: bug fix + merge conflict resolution
- area: frontend/src/pages/PipelineWorkspace.tsx

Multi-file uploads now track an in-flight count, so the button and progress
only clear when the last PUT settles. Each XHR also times out after ten
minutes and is aborted on unmount instead of hanging the button forever.

Resolved the conflicts against main by keeping both sides: main's
error-path/progress coverage and its NaN guard test stay, and this PR's
per-upload tracking (plus the multi-file and unmount-abort tests) is
re-expressed on top of main's test harness.
Covered by frontend/src/pages/PipelineWorkspace.test.tsx.
