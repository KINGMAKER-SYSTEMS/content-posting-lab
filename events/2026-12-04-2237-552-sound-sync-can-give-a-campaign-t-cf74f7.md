time:      [22:37] [12-04-26]
agent:     codex (codex) on studio
worktree:  factory/552-sound-sync-can-give-a-campaign-t-cf74f7
type:      bugfix
area:      sound sync
run:       content-posting-lab-552-cf74f7 attempt 1

Issue #552: use ordered, full artist/song keys in services/campaign_hub.py,
removing artist-only and first-word title keys. Require full normalized title
agreement in the deterministic fuzzy fallback, and reject AI suggestions for
a different song by the same normalized artist (retaining the documented R2
alias). The sync regression checks both Notion row orders, Song B's correct
label and URL, absent Song C remaining unmatched even on a wrong AI suggestion,
and completed Song A's sound deactivation. No live service calls.

Verification: PYTHONHASHSEED=1, 2, and 42 each ran
`/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_campaign_hub_fuzzy_match.py`
— 15 passed, 1 warning each. The original code failed all five added
same-artist regression cases before the fix. CI defines no backend formatter
or lint step; `git diff --check` passed. No dependencies changed. Full suite not run.
