time: [03:28] [12-14-26]
agent: [ocean-glm]
worktree: [616-a6a3d5]
type: [fix]
area: [backend]

services/sound_sync.py parsed NOTION_SYNC_INTERVAL with a bare int() at
module import, and app.py imports that module inside the Starlette lifespan.
One malformed deployment value (15m, a stray space, 1.5) raised ValueError
there, aborted startup and restart-looped the whole Lab over a sound-library
refresh interval. A new _sync_interval() helper keeps the 900 s default and
logs one warning on a blank or unparseable value, clamps a numeric value
below 1 up to 1 s so the loop cannot spin without a pause, and leaves the
unset and valid cases silent. tests/test_sound_sync_interval_env.py reloads
the module per value and also runs the fresh-interpreter import with 15m,
which now exits 0.
