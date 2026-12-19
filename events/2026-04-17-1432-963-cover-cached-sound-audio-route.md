# 2026-04-17 14:32 — ocean-glm — cover cached sound audio route digit guard and 404

- **Worktree:** /srv/ci/agents/worktrees/KINGMAKER-SYSTEMS/content-posting-lab/963-c06081
- **Branch:** factory/963-cover-cached-sound-audio-route-d-c06081
- **Type:** tests
- **Area:** `routers/slideshow.py` — `/api/slideshow/sounds/{sound_id}/audio`

## What

Added `tests/test_slideshow_serve_sound_audio.py`, the first coverage for the
cached-sound audio route. `serve_sound_audio` is the only route that maps a
caller-supplied `sound_id` onto a file on the volume, guarded by
`sound_id.isdigit()` (400 `Invalid sound_id`) before it joins onto
`get_global_sounds_dir()`; without coverage, removing the guard would not fail
any test.

The tests pin:

- 200 `audio/mpeg` with the cached bytes for a real `<digits>.mp3` in the
  global sounds cache;
- 404 `Sound not cached` for a numeric id with no cache entry;
- 400 `Invalid sound_id` for `12ab` and for a URL-encoded `%2e%2e` segment
  (which Starlette decodes to `..` inside one path segment, so the handler's
  digit guard is what refuses it);
- dot-dot segments that the HTTP transport normalizes before routing (`..`,
  `%2e%2e%2f123`) never reach a file (asserted `not 200`, plus a comment on the
  earlier-layer 422/404 they get instead), and a direct handler call with `..`
  raises the route's 400 digit-guard refusal.

## Verification

Temporary mutation check: with the `isdigit` guard deleted from
`serve_sound_audio`, three of the seven tests fail (`12ab`, `%2e%2e`, direct
`..` handler call); with the guard restored, all pass — the guard is no longer
untested. Router-only app, no provider or budget surface touched; production
code unchanged.

`.factory-scratch/venv` was created for this run to get `aiogram` importable
for `tests/conftest.py` (system Python lacked it).

Command: `python -m pytest -q tests/test_slideshow_serve_sound_audio.py` →
**7 passed**.
