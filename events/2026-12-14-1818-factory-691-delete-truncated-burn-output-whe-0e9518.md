time: [18:18] [12-14-26]
agent: [ocean-codex]
worktree: [691-0e9518]
type: [fix]
area: [backend]

`routers/burn.py`: stage burns/copies under unique hidden batch-local MP4
names and atomically publish with `os.replace` only on success. Failures remove
the final path and staging file and record error status without exposing raw
stderr or filesystem exception details. Copy-only jobs run in `asyncio.to_thread`;
cancellation waits for the copy before cleanup. FFmpeg has a ten-minute timeout
and is killed and reaped on timeout/cancellation before releasing its permit.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/python -m pytest -q tests/test_burn_and_captions_api.py`
— 63 passed. Regressions cover partial render/copy cleanup and ZIP 404, atomic
publication, off-loop copying, timeout/cancellation child cleanup, and settling
a cancelled copy before removing its staging file.
