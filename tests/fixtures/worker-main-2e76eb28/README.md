# Worker validator (vendored) — rotational-posting-agent control-plane-worker/src @ 2e76eb28

Source: `KINGMAKER-SYSTEMS/rotational-posting-agent` main at
`2e76eb28bdc85d2b7840e95b69409910f3ae7113`, which includes rpa#1562
("One engine list from the Lab, and page lists in cp_pages (B9)"). That Worker
accepts the format-contracts fields `contentEnginesVersion` and `engines` and
`scheduler/formatAuthority.js` recomputes the engine-list hash.

Unmodified byte-copies:

- `src/adapters/contentLabClient.js` — the response envelope validator.
- `src/adapters/contentLabTimeouts.js` and `src/domain/*.js` — its import closure.
- `src/scheduler/formatAuthority.js` — `loadFormatAuthority`, which verifies
  the served engine list against `contentEnginesVersion` (no imports).

`src/adapters/postRenderClient.js` is a stub, as in `worker-live-a963a12d`:
the envelope validators never construct a `PostRenderClient`.

Used by `tests/test_artist_carousel_format.py`. Refresh from the live Worker
when its format-contracts or dossier-ingredients validators change.
