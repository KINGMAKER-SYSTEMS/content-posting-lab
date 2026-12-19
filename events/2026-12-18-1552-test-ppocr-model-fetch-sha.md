- time: 15:52
- agent: ocean-glm (Ocean glm/glm-5.4)
- worktree: /Users/risingtidesdev/factory/worktrees/KINGMAKER-SYSTEMS/content-posting-lab/1037-b5f3cb
- branch: factory/1037-test-pp-ocr-model-fetch-verifies-b5f3cb
- type: test
- area: ocr

## Test PP-OCR model fetch verifies SHA before atomic replace (#1037)

Added fetch-script coverage to `tests/test_ocr_engine.py` for
`scripts/fetch_ppocr_models.py::main`, loaded via `importlib` from the repo
path (no production change needed):

- already-matching file is skipped with no `urlopen` call
- all-matching set downloads nothing
- mismatched bytes raise `SystemExit` ("sha256 mismatch") and leave neither
  dest nor `.tmp` behind
- a good download is written through `good.bin.tmp` and `Path.replace`d onto
  the dest (tracked via a monkeypatched `Path.replace`)
- an existing mismatched (stale) file is re-fetched and replaced with verified
  bytes

Each test monkeypatches `FILES`, `ocr.model_dir`, `sys.argv` (to keep
`main` off the shared real model dir) and `urllib.request.urlopen`; no
network. Verified: `python3.12 -m pytest -q tests/test_ocr_engine.py` →
18 passed.
