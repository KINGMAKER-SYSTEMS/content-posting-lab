time: [13:55] [11-12-26]
agent: [claude-code]
worktree: [feat/truck-scenic-local-h3]
type: [feature]: Offer the studio's local H3 as an opt-in engine for truck-scenic
area: [control plane generation]: truck-scenic Dossier model options

truck-scenic now offers `local-h3` (MiniMax H3 on the studio ComfyUI, 16:9,
zero cost) next to its Hailuo default. The provider lives in
`recipes/generation/truck_scenic.v1.json`, which `load_prompt_catalog` applies
for truck-scenic alone. It does not version truck-scenic: the registry,
contracts and shared catalog are byte-identical to main, so saved Hailuo truck
selections keep resolving and no page has to re-adopt. A page's local-h3
selection pins that provider's model, base_input and controls through its own
selection version. The prompt-catalog freshness signature tracks the new file.

Dossier: truck-scenic's Hailuo binding and its Hailuo and flux-image options
are unchanged; `local-h3` is the one new option, and no other format is
offered it.

Verification: see the PR. A Hailuo truck selection saved on main still
resolves; editing local-h3's duration makes a saved local-h3 selection return
`catalog_version`. Full suite left to CI.
