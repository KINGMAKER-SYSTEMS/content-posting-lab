# Test archived clip fingerprints include valid entries and fail closed

- Time: 00:00 (24-hour HH:MM)
- Agent: ocean-api
- Worktree: content-posting-lab/1021-5d0a89
- Type: test
- Area: services/clip_similarity.py (recent_fingerprints archived index)

Added tests to tests/test_clip_similarity.py: a valid archived entry inside the
30-day window is included as (clipId, fingerprint); an out-of-window entry is
excluded; archived entries follow live ones; an empty archive adds nothing; and
parametrized malformed archived values raise ArchiveIndexUnreadable. No
production code changed.
