time: [15:39] [12-12-26]
agent: [ocean-codex (Ocean openai-codex/gpt-6.1-sol)] [studio]
worktree: [factory/562-add-new-christmas-pov-prompts-so-31edde]
type: [feature]: Expand the Christmas POV prompt bank (#562)
area: [control plane generation]: Christmas inventory and catalog pins

Appended six continuous eight-second portrait walking scenes, three snow
variants and three steady warm-light variants to `christmas_pov.v1.json`.
The bank grows from 16 x 4 x 5 (320) to 22 x 7 x 8 (1,232) combinations,
adding 912 without changing or reordering original entries. Provider settings,
quality guards, refusal behavior and unrelated catalogs remain unchanged.
Updated the catalog SHA in the engine registry and format contract, then the
registry's canonical format-contract SHA. No external pin was identified.

Opened PR #590's last backend CI run (48855063300, commit d3192ce): the offline
pytest step failed with exit 1; detailed logs require GitHub sign-in. Its kept
branch expands the catalog without updating either registry pin. This change
updates that entire chain and adds an explicit live-catalog pin regression.

The inventory regression freezes the exact original catalog as a SHA-bound
fixture, reserves all 320 original prompt hashes for joy.to.the.world709, and
proves inventory moves from zero to the ten-clip ceiling with the expanded bank.
It also plans 30 distinct fresh prompts disjoint from the old hashes, checks
that every original slot prefix survives unchanged, and rejects duplicate slot
entries. All original hashes stay actively reserved in the test, a stricter
condition than main's completed-job prompt reuse.

Verification:
- `TMPDIR="$PWD/.factory-scratch/tmp" .factory-scratch/venv/bin/python -m pytest -q tests/test_control_plane_generation.py tests/test_content_format_contracts.py tests/test_generation_moderation_retry.py tests/test_dossier_ingredients.py` — 232 passed, one upstream Starlette/AnyIO deprecation warning, in 33.62s.
- `git diff --check` — passed. No Python formatter/lint step is configured; no dependencies changed. Full suite left to CI.

No deployment or paid/live refill was run (explicitly out of scope). The live
ready count is not verified. Operators must re-adopt/re-register a stale typed
Dossier selection after the catalog version changes, then run the refill and
verify at least three ready clips. Existing immutable selection checks remain
intact.
