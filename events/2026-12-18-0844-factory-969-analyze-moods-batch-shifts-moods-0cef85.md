# Align analyze_moods_batch answers with the original caption positions

- time: 08:44
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/969-0cef85
- type: bug fix
- area: scraper/sentiment_analyzer.py

`analyze_moods_batch` built its numbered prompt from
`for i, c in enumerate(captions) if c.strip()`, so blank captions were left out
of the numbering, but the model's answers were then assigned by
`range(len(captions))`. With any blank caption in the batch every mood after it
shifted one position earlier (the blank caption received the next answer, and so
on). The non-blank captions are now kept as `(original_index, text)` pairs, the
prompt is numbered over those pairs, and answers are written back to their
original indices; skipped blank positions default to `chill`.

`tests/test_sentiment_moods_batch.py` stubs `_client.chat.completions.create`
with a fixed `{"moods": [...]}` reply and checks both the prompt numbering and
that the returned list aligns with the original caption positions across blank
entries. Verified with
`PYTHONPATH=.:.factory-scratch/tmp/site /opt/homebrew/bin/python3 -m pytest -q
--noconftest -p no:cacheprovider tests/test_sentiment_moods_batch.py`: 2 passed.
(The scratch site held `openai`, `python-dotenv` and `pytest`; `--noconftest`
was used because `tests/conftest.py` imports `httpx`, which this machine's
environment lacks.)
