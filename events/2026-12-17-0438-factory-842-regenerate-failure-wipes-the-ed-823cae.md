# Recreate: keep the edited prompt when Regenerate fails

- time: 04:38
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/842-823cae
- type: bug fix
- area: frontend/src/pages/Recreate.tsx

The Regenerate button in `RecreatePage` called `setGeneratedPrompt(null)` before
the `/api/recreate/generate-prompt` POST, unmounting the textarea. A failed
response only notified, so the edited prompt was lost and the UI fell back to
"Generate Prompt from Frames".

Regenerate now captures the current prompt, keeps it on screen while the request
runs, replaces it only after the new body parses, and restores the captured
prompt in the catch.

`Recreate.test.tsx` covers a 500 on Regenerate and asserts the edited prompt is
still in the textarea.

Checked with `cd frontend && npx vitest run src/pages/Recreate.test.tsx`
(7 passed) and `npx eslint src/pages/Recreate.tsx src/pages/Recreate.test.tsx`
(clean).
