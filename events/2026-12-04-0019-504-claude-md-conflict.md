time:      [00:19] [12-04-26]
agent:     grok (grok grok-4.7) on studio
worktree:  [factory/content-posting-lab-504-8d2b60]
type:      [docs]
area:      [writing]

Resolved the merge conflict in CLAUDE.md for PR #504. Main had rewritten the
guide and put the Railway deploy note where the old system-deps line was.
This PR's change, the note that test dependencies live in requirements-dev.txt
and that the production image installs only requirements.txt, is kept in that
same section. The system tools line stays the current wording. No conflict
markers remain. Agent: grok (grok grok-4.7) on studio, factory run
content-posting-lab-504-8d2b60, attempt 1.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_agent_guide_docs.py tests/test_setup_sh.py::test_repos_own_docs_match_script_start_command tests/test_no_production_host_guard.py::test_non_python_files_name_production_urls_only_when_allowlisted` — 6 passed, 1 warning in 0.26s. `git diff --check` on CLAUDE.md and this file passed. CI defines no formatter or lint step for these Markdown files. No dependency changes. Full suite not run.
_________________________________________________________________________________
