# Pipeline: ignore malformed inflight intake drafts

- time: 03:15
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/846-2af514
- type: bug fix
- area: frontend/src/pages/Pipeline.tsx

`loadInflight` JSON-parsed `pipeline.intake.inflight` and cast it straight to
`InflightIntake`; `IntakeModal` then did `useState(inflight?.form ?? defaults)`,
so a stored draft saved as step 2 with a partial or non-string form (`{}`,
`account_username: null`) crashed the render inside the `!form.account_username.trim()`
footer check, and with no error boundary the whole Pipeline page white-screened.

`loadInflight` now validates the parsed value before returning it: the draft is
usable only when `step` is 1 or 2 and every one of the eleven form fields is a
string (`isInflightIntake` / `isInflightForm`); anything else — unparsable JSON
or wrong shape — returns null and the modal falls back to fresh defaults, the
same as no draft at all.

`Pipeline.test.tsx` gains a `PipelinePage inflight intake draft` describe with
three cases: a stored `{step: 2, form: {}}` draft and a draft whose form fields
are `null`/number/object both open the modal on a clean step 1 with no error
notification, and a well-formed step-2 draft is still restored (handle
pre-filled, Submit Intake enabled).

Checked by running the file (6/6 pass) and mutating the code under test: with
the fix stashed, the two malformed-draft cases fail against the old cast, and
restored they pass again. `tsc -b` and `eslint` on the changed files are clean.
