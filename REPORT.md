# Crop review fixes — draft PR #548

Branch: `gb-crop-applied`, base `4e64c9f`, first draft `fd59ed1`.
PR: https://github.com/KINGMAKER-SYSTEMS/content-posting-lab/pull/548
No deploy, production D1 access, merge, main push, force push, or person-message.

The Lab fixes are implemented. Posting admission/claim/history, portal work, and
operator proof are still required. Keep this PR draft and the portal crop gate
closed. Lab success is never authority to install a post's final.

## Each review item

C = REVIEW-CODEX.md; G = REVIEW-GLM.md; Gemini's positive claims are checked below.
All reviews were read from `review-1/`. Source was re-found in this session.

| Review item | Disposition and proof |
| --- | --- |
| C1 current crop fence; G1 posting scope | **Fixed in Lab; posting portion out of repo.** SQLite holds the authoritative crop target delivered by a scoped PUT. Enqueue requires it and never advances it from a shared-bearer job request. Older/in-flight/completed/replayed results report kept_aside with their original crop, no final hashes/links; artifact reads refuse them, including a target change during file verification; ACK rechecks in its write transaction. `test_late_crop_is_kept_aside_after_new_target` exercises zoom 1/1.5/3, increasing revision, conflicting revision, restart, replay and matching successor bytes. Posting's atomic final install, preparation boundary, no-wait claim and outcomes remain contract P below. |
| C2 authenticated image tenant | **Fixed.** Existing Worker bearer plus a distinct tenant/page service credential; identity comes from server configuration, never the URL/page header. A Warner principal requesting the Good Boy URL is refused, while a valid Good Boy principal receives its image. Missing/malformed config fails closed. Tests: scoped identity/missing image plus six malformed-config cases in `test_crop_review.py`. |
| C3 framing proof | **Fixed synthetic proof; real proof out of repo/operator access.** Decode final MP4 and measure the two edges and center of a known green source landmark for zoom 1, 1.5 and 3. This verifies crop amount and centering in delivered video. Keep the original mean-difference test only as extra coverage. The Warner-shaped whole-main-renderer comparison still checks exact MP4, receipt and QA bytes; it proves this fixture, not every real Warner output or delivery variant. Operator steps O below remain required. |
| C4 auditable runs | **Fixed evidence.** Commit baseline/final logs and environment metadata under `docs/evidence/crop-review-1/`. Rerun jobs/source tests after the final changes, plus render/timed/receipt/legacy/pool suites. Commands and counts below. Original baseline checks are retrospective, not a claim of chronological test-first development. New initial review regressions failed before the corresponding fixes on the first draft (9 failed). Later added cases have retrospective baseline evidence. |
| C5 still crash durability | **Fixed.** Per-page flock; JPEG file plus ordering metadata fsynced before replace, then directory/root fsynced. Server admission sequence persists across retries. Three tests inject failure before/after replace or normal completion, assert complete old/new JPEG, retry, and race visibly different older/newer sources. Real host power-loss testing is not performed; durability relies on the storage honoring fsync. |
| C6 delivery/portal/Petal/comment | **Out of repo/operator access.** Lab source jobs generate the still and separate route serves it. Portal fetch-on-open, Petal page-look refusal, three real recent page sources and phone checks require P/O below. `git ls-files '*visualRecipeCompatibility*'` returns no file here. |
| G2 real proof gate | **Out of repo/operator access.** No real client media or post schedule accessed. Follow O below; gate stays closed. |
| G3 #179 route auth | **Fixed component compatibility; full integration pending.** Header-only crop dependency is discovered by pinned #179 middleware before parsing bodies. Six direct checks passed. Included exact two-route table/docs patch applies to pinned #179; its docs/table test passes after application. Full branch integration is not claimed: that branch is based on older main and cannot be overlaid wholesale onto this lane. Apply the supplied patch and run the full guard/Worker-call suite when combining. |
| G4 KeyError -> ValidationError | **Rejected literal failure claim; hardened explicit input.** Checked `normalized_visual_treatment`: it always returns clipCrop (defaulting neutral). Thus the alleged KeyError is not reproduced on this base. Explicit crop requests now reject a missing raw clipCrop with ValueError/ValidationError rather than accepting implicit neutral. Dedicated test passes. |
| G5 caller time controls still | **Fixed.** Durable server-assigned AUTOINCREMENT admission sequence, never request.created_at_ms. A new private `crop-images-v2` directory prevents old timestamp-based JPEGs from freezing updates. Old files remain untouched for rollback. Tests use a newer red source with caller time zero versus older source with later caller time. |
| G6 status reparses request | **Fixed.** Crop/page metadata stored separately at enqueue, backfilled from saved JSON once for crop rows. Queued legacy status avoids current-schema validation; invalid legacy JSON remains readable as job metadata across restart. Existing old-schema DB test also passes after fixing an intermediate migration failure. Other pre-existing authority checks still validate requests when needed to serve final bytes. |
| G7 missing-image route | **Fixed.** Authenticated fresh-store GET is 404 before any still exists; after a JPEG is present it is 200, with principal isolation checks. |
| Gemini: locking/crash safety described as perfect; tenant isolation accepted from URL allowlist | **Rejected overstatements.** Original code had atomic normal-operation publication but no fsync, and URL allowlisting did not authenticate tenant membership. Both are corrected and tested above. Other positive render/binding claims are verified by the suites below. |

## Exact verification commands and counts

Environment: lane `.venv`, created with `python3 -m venv .venv` in the first
round. Current interpreter/dependency versions, ffmpeg version, base/head IDs
and production-file hashes are in `docs/evidence/crop-review-1/environment.txt`.
Failure logs are attached as `.log.gz` archives preserving exact output bytes;
read with `gzip -dc <path.log.gz>`. Passing logs remain text.
Production Python 3.11 and Docker were not run. Repo AGENTS forbids running the
whole offline CI gate locally; these are focused touched-area suites.

Commands are run from the lane unless stated otherwise. Render scratch uses
lane `ext`, pointing to the lane's own directory on the external drive.

- Before review fixes, `cd repo && ../.venv/bin/python -m pytest -q tests/test_crop_review.py --basetemp=../ext/red-review`: **9 failed**, `red-review.log`. This initial file had nine review regression cases.
- Original main in disposable worktree, with final test files copied in:
  `cd ext/baseline && /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/.venv/bin/python -m pytest -q tests/test_good_boy_crop.py tests/test_crop_review.py --basetemp=/Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/ext/red-main-complete-2`:
  **44 failed, 2 passed**, `red-main-complete.log`. Controls: Warner byte preservation and queued legacy status already work on original main. Other cases fail on original main. This is a retrospective baseline comparison.
- `cd repo && ../.venv/bin/python -m pytest -q tests/test_crop_review.py tests/test_good_boy_crop.py tests/test_post_render_jobs.py tests/test_source_treatment.py --basetemp=../ext/targeted-final`: **207 passed**, `targeted-final.log` (before the final added assertions on existing cases).
- Updated Worker contract: `cd repo && ../.venv/bin/python -m pytest -q tests/test_pool_supplied_worker_contract.py --basetemp=../ext/worker-final`: **5 passed**, `worker-final.log`. Its changed all-page case also fails original main: `cd ext/baseline && /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/.venv/bin/python -m pytest -q tests/test_pool_supplied_worker_contract.py -k test_every_listed_page_and_an_unlisted_one_render_an_attested_pool_clip --basetemp=/Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/ext/red-worker`: **1 failed, 4 deselected**, `red-worker.log`.
- Final crop assertions: `cd repo && ../.venv/bin/python -m pytest -q tests/test_good_boy_crop.py tests/test_crop_review.py --basetemp=../ext/crop-complete`: **46 passed**, `crop-complete.log`.
- `./verify-final.sh`: **692 passed**, `verified-final.log`. The committed script records the full exact pytest command including render, timed, receipt, authority, dedup, legacy and pool files.
- Safety mutants in a disposable worktree using the same final files: disable `_crop_current` and `_crop_identity`, then `cd ext/mutant && /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/.venv/bin/python -m pytest -q tests/test_crop_review.py -k 'late_crop or scoped_identity' --basetemp=/Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/ext/mutant-tests`: **4 failed, 17 deselected**, `mutants.log`. Restore those files, bypass the `_video_graph` crop condition, then `cd ext/mutant && /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/.venv/bin/python -m pytest -q tests/test_crop_review.py -k final_mp4_landmarks --basetemp=/Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/ext/mutant-framing`: **2 failed, 1 passed, 18 deselected**, `mutant-framing.log` (neutral zoom control still passes). These tests catch disabled fences and a render that omits crop. Mutants never enter the branch.
- Final durability adjustment: the last skip/retry path also flushes both directories, so a prior rename interrupted before fsync becomes durable on replay. After this change, `cd repo && ../.venv/bin/python -m pytest -q tests/test_crop_review.py tests/test_good_boy_crop.py tests/test_post_render_jobs.py tests/test_source_treatment.py --basetemp=../ext/durable-final`: **207 passed**, `durable-final.log`. The broad render run began before this last still-only adjustment; the final source/job/crop rerun covers the affected module on the final code.
- `.venv/bin/python verify_auth179.py`: **6 checks passed**, `auth179.log`. Script loads `services/route_auth.py` directly from pinned #179 Git object and uses the actual lane crop router with its middleware.
- `git -C ext/auth-combined apply --check /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/repo/docs/pr179-crop-routes.patch`: exit 0 at pinned #179. After applying it, `cd ext/auth-combined && /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/.venv/bin/python -m pytest -q tests/test_route_auth_guard.py -k test_docs_table_matches --basetemp=/Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/ext/auth-table-final`: **1 passed, 905 deselected**, `auth-table.log`.
- `cd repo && ../.venv/bin/python -c 'import app; print("app import passed")'`: exit 0; `git diff --check`: exit 0. Recorded in `checks.log`.

Intermediate runs were not promoted to final proof: first focused run 36 passed /
1 message assertion failure, fixed; first broad/job runs exposed invalid legacy
JSON in migration, fixed. The next broad run had 691 passes and one old Worker
fixture failure: the three editable pages now require explicit default crop and a
delivered target. Updated only those pages' fixture requests; other pages keep
the original Worker body. That file then passed all 5 tests. The broad suite was
rerun after this test-only change. Intermediate logs remain in the lane.
Original first-round counts remain historical in REPORT-before-review.md.

## P: exact posting/portal contract, outside this checkout

1. At crop commit, transactionally save the crop with increasing crop revision
   (including Undo/Reset), operation ID, target and eligible-post work set.
   Persist an outbox to send the scoped crop-target PUT in
   `docs/good-boy-crop.md`; replay until delivered. Push before refreshed renders.
   Every new editable render request AND hashed slot carries exact crop/revision,
   including default zoom. New Lab jobs without it now refuse. Revision copied
   onto a post is never evidence of final framing. Initial old crop jobs without
   a target remain fenced until the actual current target is delivered.
2. A crop change queues refresh without deleting the existing final. On result,
   validate receipt/bytes and atomically compare receipt crop with the post's
   authoritative current target AND preparation/30-minute state at installation.
   Lab's delivery fence cannot revoke an HTTP stream already in progress or know
   a commit whose outbox has not arrived. A stale render is kept aside; it never
   overwrites a chosen final. Already marked/preparing posts keep their final.
   Matching completion at 29 minutes after save at 31 is discarded, not installed.
3. Claim never waits: immediately use the available existing final. At the
   30-minute window emit exactly `Crop render out of date on {page}; re-rendering.`
   Persist previous-framing miss with the posted result, staff export and Changes
   history (or cancellation). Keep operation membership/outcomes durable through
   restart/replay and supersession; complete under spec 4.6. New posts use current
   crop. Size/color updates do not wait for crop or get lost when crop is behind.
4. Portal authenticates the signed-in client and page before selecting its own
   tenant-bound server credential. Never put either machine secret in the browser.
   Fetch the image only when Crop opens, never inside look JSON. Petal's look,
   Crop/Save controls and page-look mutation remain refused with
   `look_fixed_for_page`; its current fixed render still plans/claims normally.
   Each of the three editable pages requires an approved recent source job to
   populate its still. The lane generated synthetic fixtures only.
5. Worker comment: locate `visualRecipeCompatibility.js` in the posting repo;
   replace the old statement that Lab skips crop with: explicit crop is applied
   by Lab for Glass/Drop/Off Duty; pool grade/speed are not reapplied, Petal stays
   fixed. No such file is tracked here; no posting checkout was changed.
6. #179 owner applies `docs/pr179-crop-routes.patch`, preserves its Worker auth
   write decorators and runs the full route guard plus Worker-call/crop suites
   on the combined code. Pinned head is `3c73214a008f3f9007302148754c735db10447b3`.
   The reviewed diff touches post-render route decorators, not ffmpeg or render
   service code. Full combined guards have not been run in this lane.

## O: exact operator proof steps (not run here)

1. Complete P and reviewed releases through the operator process; keep portal
   Crop hidden. Pick an approved Good Boy editable page/source. Record client,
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

## Spec map and ladder

Re-read frozen draft 48 §5.2 item 6 at current input lines 980–1013, §6 item 1,
and §7 race at 1123–1133; did not reuse stale source line numbers. Re-found crop
validator, `_video_graph`, source-match check, receipt check, status/artifact/ACK,
still publisher and route in the current checkout before editing.

| Piece | Spec / Ponytail rung |
| --- | --- |
| Three-page graph, source check, fixed Petal | 5.2.6/6.1; rung 2 existing crop/renderer, unchanged from first draft |
| Durable target and result fence | 5.2.6/7; rung 2 existing SQLite FULL transaction store, 6 minimal target table |
| Scoped principal and pre-body check | 5.2.6 image scope; rung 3 stdlib JSON/hmac, 4 existing FastAPI dependency |
| Crop status columns, legacy migration | 5.2.6 identity; rung 2 existing idempotent migration, no new serializer contract for ordinary clients |
| Still ordering/publication | 5.2.6 still; rung 2 SQLite/flock/atomic replace and existing ffmpeg/Pillow, 3 fsync |
| Proof | 5.2.6/7; rung 2 existing synthetic render and pinned-main fixture, decoded landmark geometry |
| Posting/portal boundary | 5.2.6/4.6/5.3/7; existing owning repos must implement P; not simulated as a Lab scheduler |

## Delivery, cleanup and limits

Draft PR #548 remains the delivery target on `gb-crop-applied`; no merge or deployment.
Final push/head and draft verification are recorded in the lane STATE.md after publication.
Removed all three disposable Git worktrees, baseline/mutation/auth/render scratch,
remaining final test output, patch scratch, Python/pytest caches, empty drive lane
root and lane ext symlink. Exact paths: `docs/evidence/crop-review-1/cleanup-review.log`.
One initial wrong-relative-path invocation wrote a 60-byte command-error log in
the drive ec root; its contents were checked and that own scratch file removed.
Kept the requested lane venv (242 MB from `du -sh .venv`), source and proof logs.
No model was started or used. No real media, phone, production database,
production stills, posting claim/final installation, staff feed/export, operation
history, full offline CI, production Python 3.11, Docker, or full combined #179
suite was checked. These are unknown/pending; P and O identify the exact checks.

LANE STUCK: Posting/portal admission and outcomes, full #179 integration, and operator render/race/phone proofs remain required.
