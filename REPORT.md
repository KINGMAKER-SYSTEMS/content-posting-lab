# Crop fixes — round 3

## Done

Fixed all five requested in-repo findings on `gb-crop-applied`, draft PR #548.
The round-3 review files, lane rules, team guide, repo AGENTS, frozen spec and
source facts were read this session. Codex 2 is ignored as instructed: the judge
harness added that hash, and the GitHub PR body read back without it.

| Finding | Change and proof |
| --- | --- |
| Codex 1: malformed legacy data can stop startup | All JSON/request/page/crop reads and set membership are inside one row-level validation guard. Page IDs must be strings before membership checks. Invalid rows are skipped and logged by job ID; saved JSON is preserved. Eighteen tests cover malformed values with Crop off/on, a later valid row, another restart and usable unrelated jobs. |
| GLM 1: stale existing-job replay | A matching existing job with a stale crop returns `kept_aside` even with a fresh key, which is recorded durably. Original-key and fresh-key replays, queued/completed jobs, restart, request conflict and genuinely new stale submission are tested. New stale submissions still refuse. The reported failure reproduces with a **fresh** key; the original-key early return already worked on the starting head. No evidence-integrity inference is needed to prove this defect. |
| GLM 2: switch reversal after saved targets | Off disables crop fences and added crop status fields. Old calls, status, artifact bytes and ACK match pinned main on all three editable pages, Petal and Warner-shaped input, including restart. Targets stay saved; switching back on resumes fencing without restart. Explicit new crop requests remain disabled while off. This follows the operator's explicit full-reversal instruction, overriding the review's suggested caveat-only fix. |
| GLM 3: portable Warner proof | The source fixture uses `RenderTools().ffmpeg`, the same binary setting as the renderer, resolved through PATH by `shutil.which`. It skips with an explicit executable-absent reason only if missing; other subprocess errors fail normally. Missing-binary and injected-binary tests fail before the fix. Warner MP4/receipt/QA comparison runs in both switch states. |
| GLM 4: backfill once | A nullable per-row completion marker and partial pending-row index mark valid, unrelated and invalid rows in the migration transaction. Restarts do not parse completed rows. A guard test fails if a completed ordinary row is parsed again; invalid rows do not log repeatedly. No original JSON is rewritten. |

The real synthetic off-state render controls also compare final MP4, receipt and
QA bytes with the whole renderer loaded from pinned main for each of the five
page shapes. These are preservation controls, not real Good Boy/Warner proof.

## Verification

The lane venv was retained from its original `python3 -m venv .venv` setup.
This session ran `.venv/bin/python`: Python 3.15.2. No full offline CI gate was
run locally, per repo AGENTS. Exact commands, counts and SHA-256 for every moved
or current evidence log are in `docs/evidence/crop-summary.md`. Raw logs and
historical scripts/reports are in the lane folder, outside the repo.

- Before production edits, `cd repo && ../.venv/bin/python -m pytest -q tests/test_crop_round3.py`: **24 failed, 4 passed** on starting head `8024d22`. These failures expose the requested defects; four passing controls are kept.
- After fixes, the identical command: **28 passed**.
- Final focused run: `cd repo && ../.venv/bin/python -m pytest -q tests/test_crop_round3.py tests/test_crop_rollback_pixels.py --basetemp=../ext/final-round3`: **33 passed**. The five added render-byte cases are preservation controls. No production edit followed the initial green run.
- Pinned-main comparison: **30 failed, 5 passed, 24 deselected**; see summary. Missing crop schema/columns explain feature failures on main; this is retrospective, distinct from the defect-specific red run before edits.
- Broad touched-area suite: **735 passed**; see summary for the full exact command. It covers all crop/job/source/render/timed/authority/receipt/legacy/pool/Worker suites. The five later added pixel controls are in the final 33-case run above.
- From lane, `CONTENT_LAB_GOOD_BOY_CROP_ENABLED=1 .venv/bin/python verify_auth179.py`: **6 checks passed** against pinned #179 middleware and this router.
- `cd repo && ../.venv/bin/python -c 'import app; print("app import passed")'`: **exit 0**, printed `app import passed`. `git diff --check`: **exit 0**.

Two command setup mistakes are retained and labeled in the evidence summary:
the auth script was first run from the repo instead of the lane, and the expanded
main comparison was first started before its test file was copied. Corrected
commands were rerun. Neither failed attempt is passing evidence. Historical test
counts in old logs are historical observations, not proof of this head.

## Evidence size and PR #179 overlap

Moved **all** previous `docs/evidence/crop-review-1` and `crop-review-2` files,
including raw `.log` and compressed logs, into lane `logs/archive/`. Removed the
now-unused log-whitespace `.gitattributes`. Only a short command/count/hash
summary remains in the repo. No raw execution logs are part of the PR tree.

Read #179's current diff before editing and rechecked its metadata: head
`3c73214a008f3f9007302148754c735db10447b3`. It adds auth dependencies to
post-render routes; neither `services/post_render.py` nor `services/ffmpeg.py`
appears in that diff. This round changes job-store internals and tests, keeping
the route checks compatible. Six pinned middleware component checks pass.
`docs/pr179-crop-routes.patch` keeps the two crop routes accounted for in its
auth table. The full combined branch suite remains with the #179 owner.

## Needs other work before Crop is switched on

| Required work | Owner and boundary |
| --- | --- |
| Crop commit/outbox and callers; atomic final admission against crop/preparation; keep old final; never wait at claim; marked-post protection; 30-minute discard; durable work sets/outcomes/supersession; previous-framing record/export/Changes; exact staff copy; Worker comment | Posting lane, [rotational-posting-agent#1964](https://github.com/KINGMAKER-SYSTEMS/rotational-posting-agent/pull/1964). Exact staff line: `Crop render out of date on {page}; re-rendering.` |
| Signed-in client/page proxy and server-only secrets; fetch image only on Crop open; no image in look JSON; Petal controls/look-write refusal; portal off switch | Portal lane |
| Real Good Boy render, chosen-final race and boundary/preparing/no-wait checks; phone framing; three approved recent-page stills; actual Warner comparison | Operator, O1–O6 below |
| Full combined guard/Worker/crop suite, route-table integration and live ingress gates | PR #179 owner |

Both live Crop switches must stay off until these owners pass their gates.
No posting/portal lifecycle is claimed built here. `git ls-files
'*visualRecipeCompatibility*'` returned no path: its comment fix belongs in the
posting repo. No other checkout was edited.

## O: exact operator proof steps (not run here)

1. Complete P through the operator process; keep live Lab and portal Crop
   switches off. Enable the Lab flag only on an operator-approved isolated proof
   instance with the combined reviewed builds, then run these proofs. Pick an approved Good Boy editable page/source. Record client,
   page, post/slot/operation IDs, scheduled time, source hash, chosen final hash,
   crop and crop revision. Keep credentials out of evidence. Use only this
   client's media. Preserve the ready final as the rollback reference.
2. Commit centered zoom 1.5, deliver target PUT, submit normal posting refresh
   with exact crop in request/slot. Download chosen final MP4, receipt and QA via
   authenticated routes. Run `shasum -a 256 final.mp4`,
   `ffprobe -v error -show_entries stream=width,height,codec_name,pix_fmt -of json final.mp4`,
   and `ffmpeg -v error -i final.mp4 -f null -`. Check receipt/source/final hashes
   and crop revision. Extract matching source/final frames and inspect fixed
   landmarks against the expected centered 1.5x boundaries. Check the actual
   post-selected file, not just a QA image or row. Repeat Wider/Closer/Reset.
3. Verify a recent still for each editable page through approved source jobs.
   Authenticated GET must return uncropped matching-source JPEG; run `wc -c`
   (<=60000) and ffprobe (height <=720). A Warner signed-in session must not read
   the Good Boy URL. Fetch occurs only on opening Crop. On a phone compare
   Wider, Closer and Reset to the selected final's framing. Petal stays fixed.
4. Real undo race: old final ready 31 minutes before posting. Save A, hold its
   render, Undo to prior crop with NEW revision, finish the Undo render first,
   then A late. Replay operation IDs and submissions. After each delivery,
   download the actual chosen final, compare its hash and landmark framing.
   Only the current crop may replace it. Repeat A -> B and A -> Reset. Inspect
   durable membership/outcomes/Changes after restart. Repeat with already-marked
   post, whose existing final must remain unchanged.
5. Boundary race: save at 31 minutes, finish a matching crop render at 29. The
   old ready final must stay chosen; replacement is discarded. Observe exact
   staff line from P3, claim/post on time without waiting, and verify posted
   file framing/hash plus previous-framing export/history/outcome. Exercise
   cancellation separately and verify operation completion. Repeat already
   preparing and combined size/color/crop saves; size/color must reach claim.
6. On an operator-authorized real Warner page, render the same approved source,
   request and applicable delivery variants with baseline and changed builds.
   Compare final/receipt/QA bytes and decoded frames, with identical clock/inputs.
   Record any nondeterministic encoder fields separately; do not treat the
   synthetic Warner-shaped fixture as real-client proof. Only after all spec
   proof passes may the operator enable portal Crop.

## Spec map and Ponytail ladder

Re-found draft 48 §5.2 item 6 at lines 980–1013, §6 item 1 at 1036–1038,
and §7 crop/boundary races at 1123–1133; re-found functions before editing.

| Piece | Scope and rung |
| --- | --- |
| Existing crop graph/source check and request/receipt binding | §5.2.6 / §6.1; rung 2 existing filter/renderer; unchanged this round |
| Guarded migration and once-per-row marker | §5.2.6 durability; rung 2 existing SQLite migration/logger/validator and partial-index pattern, rung 3 exceptions |
| Stale replay and reversible fence/status | §5.2.6 / §7; rung 2 existing idempotency/status/fence and exact-value release flag |
| Portable fixture and proof log hashes | Proof gate; rung 2 RenderTools; rung 3 shutil/hashlib/json/subprocess, no dependency added |
| Source still/tenant route/atomic publication | §5.2.6; existing implementation retained and regression-tested |
| Post lifecycle, editor, real media gates | §5.2.6 / §4.6 / §5.3 / §7; assigned owners above |

## Delivery, cleanup and limits

Push only to `gb-crop-applied`, keep PR #548 draft, never merge. After the last
commit, generate lane `environment-final.json` from a clean tree and publish
it in the PR body, recording the final head and source/test/report/evidence
hashes. Verify remote head, draft state and exact body readback. See lane
STATE.md and LEDGER.tsv for that delivery record.

Removed only this round's disposable `ext/main` worktree, external
`/Volumes/OWC-Envoy-Ultra/ec/1204-gb-lab-crop-round3` render/test scratch,
`ext` symlink, and generated Python/pytest caches. Retained the requested venv,
raw evidence, source and reports. No local AI model or server was started;
`ollama ps` checked this session and no loaded models were listed.

Not checked: production Python 3.11, Docker, full offline CI, full combined #179,
real Good Boy/Warner source, actual post-selected final/preparing/claim races,
staff outcomes/export, portal session/phone/Petal flows or live still population.
The exact owner and proof steps are above. No deploy, production DB action,
merge, force push, main push, credentials change or person message was performed.
The assigned round-3 Lab fixes are complete; outside enablement gates remain.

LANE DONE
