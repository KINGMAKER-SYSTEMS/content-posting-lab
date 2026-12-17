# Confine clipper R2 complete to the minted upload key

- time: 01:47
- agent: ocean-deepseek (Ocean deepseek/deepseek-flash), AgentsWorld factory run
- worktree: content-posting-lab/856-f2cc79
- type: security fix
- area: routers/clipper.py

`POST /api/clipper/r2/upload-complete` took `items[].key` straight from the
client and handed it to `services.r2.download_to_path`, so a key such as
`accounts/<id>/...`, a key from another batch/project, or one with a different
index or filename was fetched into `clips/_staging_<batch>/` and then published
as a `/projects/.../clips` URL. Each item's key must now equal
`r2.upload_key(sanitize_project_name(project), batch_id, index, filename)` —
the exact key `/r2/upload-init` mints for that batch — and a mismatch answers
400 before any R2 fetch or transcode. The browser flow already echoes back only
the `{index, filename, key}` triples that init returned, so it is unchanged.
`tests/test_clipper_r2_expiry.py` gained a parametrized refusal test (odd keys,
including account, other-project, other-batch, other-index and other-filename
shapes, never reach `download_to_path`) and an init-to-complete acceptance test
that uses the key init really minted; the pre-existing malformed/missing-expiry
test now sends a minted key instead of `some/key.mp4`. Verified with
`.factory-scratch/venv/bin/python -m pytest -q tests/test_clipper_r2_expiry.py`:
10 passed.
