# Crop review run evidence

Run scripts start in the lane folder (the parent of `repo/`) and use its `.venv`.
`environment-before-round2.txt` is the historical environment snapshot; its
head is the first draft, not the final delivered revision. The final round-2
head manifest is published in PR #548 after the last commit. `REPORT.md` at the repo root records
exact commands, counts, sequencing and limits. No live client media is included.

`red-review.log` is the initial nine review tests failing the first draft before
fixes. `red-main-complete.log` is a retrospective main comparison (44 failures,
two preservation controls). `red-worker.log` covers the updated Worker fixture.
`mutants.log` and `mutant-framing.log` prove the fence, identity and framing tests
reject deliberately broken code in a disposable worktree.

`verified-final.log` covers the broad render regression command. The last still
replay-directory-sync adjustment is covered by `durable-final.log` on the final
code (207 passed). `auth179.log` is a direct six-check middleware probe, not the
full route guard suite. `auth-table.log` is the pinned auth branch's docs/table
sync test after applying the supplied compatibility patch.

`historical/` contains the first draft's original run logs. They are historical
proof, not test results for this revision. Test videos, temporary worktrees and
mutants were deleted after verification. Recreate scratch on the lane's external
drive before rerunning. Full combined #179, posting and operator checks remain
required as described in REPORT.md.

Failure logs retain `.log.gz` archives plus exact decompressed `.log` siblings
for readable review diffs. Passing logs remain plain text. The empty historical
import.log was removed in round 2; it was not proof of a command result.
