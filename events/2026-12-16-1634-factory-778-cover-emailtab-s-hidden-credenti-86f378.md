# Distribution: EmailTab hidden-credential and empty-state tests

- time: 16:34
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/778-86f378
- type: test coverage
- area: frontend/src/pages/distribution/EmailTab.test.tsx

EmailTab had no test. Two operator-visible branches are now pinned by one new
file, `frontend/src/pages/distribution/EmailTab.test.tsx` (11 cases, no change to
the component):

- Hidden credentials. `roster_public.py` removes the `signup_email` and
  `email_alias` keys rather than nulling them, so an absent key means hidden
  and a present null means none. A page built with both keys removed (a cast on
  the wire shape) must show `ROSTER_HIDDEN_LABEL` in both the Email and CF alias
  cells and offer no Mint button; a page with `signup_email: null` and
  `email_alias: null` must show the `—` placeholder and still offer Mint when
  `emailStatus.configured` and a verified destination exist, and no Mint when
  `verifiedDestinations` is empty. A Notion row that carries both values
  renders the values and the Remove CF alias control instead.
- Empty states and filters. An empty `rosterPages` renders "No roster pages yet";
  a non-empty roster with the `with_alias` filter, or a search term that matches
  nothing, renders "No matches.". The `notion`, `with_alias` and `no_email`
  filter modes are each checked against a hidden page, a null page and a
  Notion page, including the "N of M accounts" count.

Checked by running the file and then mutating the code under test: inverting
`rosterEmailHidden`, flipping the empty-state condition and swapping the
`with_alias` / `no_email` predicates each made the file fail; restored, it
passes. No product code changed.
