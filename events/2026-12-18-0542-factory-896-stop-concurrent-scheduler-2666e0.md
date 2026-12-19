# Stop concurrent scheduler starts from doubling retention

- time: 05:42
- agent: ocean-grok (Ocean grok/grok-4.7-build-fast), AgentsWorld factory run
- worktree: content-posting-lab/896-2666e0
- type: bug-report
- area: backend

`start_compaction_scheduler` checked the compaction and media-retention threads, cleared the shared stop event, and started replacements with no lock, so two overlapping remedy or startup calls could each launch a loop and orphan the first pair. Both starts and the stop now share one lock. The stop event is not cleared while a thread that was asked to exit is still alive, so that loop cannot keep running beside a replacement.

Verified with `.factory-scratch/venv/bin/python -m pytest -q tests/test_media_retention_remedy.py -p no:cacheprovider`: 10 passed.
