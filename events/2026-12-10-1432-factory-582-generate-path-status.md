time: [14:32] [10-12-26]
agent: [codex] [codex]
worktree: [factory/582-document-generate-path-and-write-bd2879]
type: [workflow]: Issue #582 Generate path documentation
area: [writing]: HQ Studio status contract

Documented the additive `generate_path` contract in AGENTS.md and docs/generate-path-status.md, including shipped configuration examples, default-provider scope, paid fallback semantics, local-only requests, relay behavior, diagnostic logs and anonymous verification. Added CONTENT_LAB_BACKEND_ORDER to .env.example. The contract identifies missing status as unknown on older revisions; this checkout does not yet implement #577, and #581's availability field has not landed. No runtime code changed.

Verification: `TMPDIR="$PWD/.factory-scratch/tmp" pytest -q tests/test_agent_guide_docs.py tests/test_no_production_host_guard.py tests/test_setup_sh.py` — 39 passed. All six JSON examples parsed and matched their documented field values; the new contract contains no production hostname. `git diff --check` passed. Devlog pass: updated root ownership/health contracts and linked the new page; no child devlog or index changes were needed. CLAUDE.md was left unchanged because its short guide contract is unchanged; there is no root README in this checkout.
