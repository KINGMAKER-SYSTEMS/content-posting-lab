# Test caption_facets aggregation and ordering directly

- time: 15:55
- agent: ocean-glm (Ocean glm/glm-5.4), AgentsWorld factory run
- worktree: content-posting-lab/1031-82493c
- type: test
- area: tests/test_burn_and_captions_api.py, services/captions.py

`services/captions.py::caption_facets` had no coverage at all. Two unit tests
now call it directly and pin its full contract:

- `test_caption_facets_aggregates_sorted_and_deduplicated` passes multiple
  sources (one with no `captions` key, blank creator/song/mood fields, a
  duplicate `sound_id` whose later entry has a blank song, repeated creators
  and moods) and asserts the exact returned dict: sorted deduplicated
  `creators` and `moods`, and `sounds` sorted by song with each `sound_id`
  mapping to the first non-empty `song`.
- `test_caption_facets_empty_and_song_tie_breaks` covers the empty list and
  the stable-sort tie: equal songs keep first-seen `sound_id` order because
  the sort key is the song alone.

Note for anyone running tests on this host: the machine Python (3.14) is
missing `aiogram` and `openai`, which the app import at startup, so the suite
needs them on `PYTHONPATH`; I installed both into a scratch `--target`
directory (`.factory-scratch/pydeps`, untracked) and ran
`PYTHONPATH=.factory-scratch/pydeps python3 -m pytest -q
tests/test_burn_and_captions_api.py`: 69 passed.
