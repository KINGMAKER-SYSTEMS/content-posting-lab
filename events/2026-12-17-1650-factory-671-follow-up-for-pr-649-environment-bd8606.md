# Refuse Python 3.14 in setup.sh and document the limit

- time: 16:50
- agent: ocean-antigravity-claude (Ocean antigravity/claude-opus-5-5-high), AgentsWorld factory run
- worktree: content-posting-lab/671-bd8606
- type: dev environment fix
- area: setup.sh, requirements.txt, tests/test_reproducible_build_pins.py

`pip install -r requirements.txt` on Python 3.14 ends in `ResolutionImpossible`:
`tiktokautouploader` 6.1 requires Roboflow `inference`, which has no 3.14
resolution. `setup.sh` now checks the interpreter (`PYTHON`, default `python3`)
is 3.11 to 3.13 before creating `venv/` and exits with that message otherwise;
`requirements.txt` states 3.14 is unsupported. Pins are unchanged.

Verified with `pytest -q tests/test_reproducible_build_pins.py`.
