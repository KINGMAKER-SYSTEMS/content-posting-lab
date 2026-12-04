time:      [21:57] [12-03-26]
agent:     [grok] [grok-4.7]
worktree:  [factory/546-log-work-as-one-new-file-in-even-766b73]
type:      [docs]
area:      [writing]

Log meaningful work as one new file in events/ instead of appending to the root events.md. AGENTS.md (the one-page summary and the ownership contract) and CLAUDE.md now say to add events/YYYY-MM-DD-HHMM-<branch-slug>.md with the same fields (time in 24-hour HH:MM, agent, worktree, type, area), to leave the root events.md and existing events/ files untouched, and to read events.md first, then events/ in filename order. The production-host guard allows a new file under events/ the same way it allows events.md. The root events.md was not edited.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_no_production_host_guard.py tests/test_agent_guide_docs.py` — 29 passed, 1 warning. CI defines no formatter or lint step for these files. No dependency changes. Full suite not run.
_________________________________________________________________________________
