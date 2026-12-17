# Test the Pipeline intake paused error and inflight resume (#835)

- time: 20:28
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: content-posting-lab/835-3966b8
- type: tests
- area: frontend/src/pages/Pipeline.test.tsx

`Pipeline.test.tsx` only exercised Run Setup. The New Sale Intake modal now has cases that render `PipelinePage`, open New Sale Intake, and stub `POST /api/pipeline/mint-alias` and `POST /api/pipeline/intake`.

- A 503 body `{detail: intake_password_not_configured}` on either route notifies the "Intake is paused ..." sentence. A non-JSON body is shown as the raw text.
- Minting with no pipeline choice notifies "Pick Flow Stage or King Maker first ..." and posts nothing. The Mint button is disabled until a choice is set, so the test calls the button's onClick directly.
- A rejected clipboard write notifies the info fallback, still opens TikTok, moves to step 2, and stores the minted alias, forward destination, and Notion page id. Reopening the modal resumes that step.
- A seeded step-2 `pipeline.intake.inflight` record reopens on step 2 with the form prefilled. Submit posts `email_alias`, `fwd_destination`, `notion_page_id`, and the form fields (blank strings as null).

Checked with `cd frontend && npm run test -- src/pages/Pipeline.test.tsx` (9 passed). This host's Node is v26.13.1, which leaves `localStorage` unset in vitest workers unless `NODE_OPTIONS=--localstorage-file=...` is set; the run used that flag. CI's frontend job is Node 20. `npx eslint src/pages/Pipeline.test.tsx` and `npx tsc -b --pretty false` in `frontend/` also passed.
