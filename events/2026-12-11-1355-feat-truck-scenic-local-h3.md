time: [13:55] [11-12-26]
agent: [claude-code]
worktree: [feat/truck-scenic-local-h3]
type: [feature]: Offer the studio's local H3 as an opt-in engine for truck-scenic
area: [control plane generation]: truck-scenic prompt catalog, pins and Dossier options

truck-scenic now reads its own catalog, `recipes/generation/truck_scenic.v1.json`,
applied on top of the bundled catalog only when truck-scenic's catalog is
loaded. It holds the truck-scenic format, truck family and Hailuo provider,
copied unchanged from `prompt_modules.v1.json`, plus `local-h3` (MiniMax H3 on
the studio ComfyUI, 16:9, six seconds, zero cost). Hailuo stays the family
default. The shared catalog bytes are unchanged, so coffee-tok and truck-ugc
keep their pins; only truck-scenic is re-pinned (executor
`sha256:51433b2a...`, contract `sha256:a1e5d7e4...`). The prompt-catalog
freshness signature tracks the new file.

Dossier: of 25 format entries, only truck-scenic's changed. Its Hailuo binding
and its Hailuo and flux-image options are unchanged; `local-h3` is the one new
option. The Hailuo selection version moved only because the executor and
contract versions moved (with the previous two it hashes to the old pin).

Verification: `pytest -q` on 35 test files that touch truck-scenic, the prompt
catalog, Dossier or Control Plane inventory: 1546 passed, 1 skipped. The new
truck tests fail on main's code (3 of 4; the fourth is the not-offered guard,
which fails when `local-h3` is added to the shared catalog). Full suite left
to CI.
