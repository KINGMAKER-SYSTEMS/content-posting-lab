time: [20:09] [12-15-26]
agent: [ocean-grok (Ocean grok/grok-4.7)] [studio]
worktree: [factory/778-cover-emailtab-s-hidden-credenti-6e4c7d]
type: [test]
area: [frontend]

Cover EmailTab hidden credentials and empty states (#778).
frontend/src/pages/distribution/EmailTab.test.tsx renders two roster pages,
one with signup_email and email_alias removed by cast and one with those
keys set to null, against a configured email status and one verified
destination. Absent keys show ROSTER_HIDDEN_LABEL in the Email and CF alias
cells and no Mint button. Explicit nulls show the em dash and still offer
Mint. with_alias on those rows shows "No matches."; no_email keeps both;
notion keeps only the Notion page. An empty roster shows "No roster pages
yet" and not "No matches."

Verified with `npx vitest run src/pages/distribution/EmailTab.test.tsx`
(2 passed) and `npx eslint src/pages/distribution/EmailTab.test.tsx` (exit 0).
