# Clean up unused `Path` import and formatting in the Scrambler feed sync test

- time: 20:22
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/770-eb72ec
- type: cleanup
- area: tests/test_scrambler_feed_sync.py

`tests/test_scrambler_feed_sync.py` carried an unused `from pathlib import Path`
(F401) and a few hand-wrapped calls that drifted from the repo's formatting
(two lines that fit within 88 columns split across lines, one missing blank line
after the module docstring). `Path` is deleted and those calls are reflowed.

Verified with `python3.12 -m pytest -q tests/test_scrambler_feed_sync.py`
(9 passed). No lint tooling is configured in this repo, so the formatting was
checked by inspection against the 88-column style used elsewhere.
