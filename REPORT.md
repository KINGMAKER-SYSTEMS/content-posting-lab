# Crop fixes — round 2

## Done in this repo

GLM round-2 items 4–6 are fixed: invalid saved crop rows no longer stop store
startup; legacy neutral finals stay available for centered zoom-1 targets; still
extraction uses `RenderTools.ffmpeg`. Tests cover each failure and recovery.
The original saved JSON is preserved and the bad row is logged by job ID.
Other rows finish migration. A non-neutral target still fences a legacy final.

Crop now has a Lab release switch: `CONTENT_LAB_GOOD_BOY_CROP_ENABLED` is off
unless its exact value is `1`. With it off, old callers keep working without
crop metadata, explicit crop submissions/direct renders/target updates refuse,
image routes return 503, and source still generation is skipped. Crop requests
remain schema-readable when the switch is off. The portal switch must also stay
off. No live setting, deployment, production data or another repo was changed.
This fixes the in-repo old-caller rollout concern in Codex round-2 item 1.
Enabling the Lab switch before the owning work below passes is forbidden.

The original three-page allowlist, crop/slot/receipt binding, current-target
fences, image principal checks, durable still ordering and final-frame landmark
proof remain. Petal stays fixed. A test video made like Warner's is compared
byte for byte with pinned main in both switch states; this is synthetic proof,
not proof of an actual Warner page.

## Needs other work before Crop is switched on

| Work still required | Owner |
| --- | --- |
| Crop commit/outbox, callers, final admission against current post crop and preparation state; retain the old final; no-wait claim; 30-minute discard; marked-post protection; operation membership/outcomes/supersession; previous-framing post records, staff export/Changes; exact staff line; Worker comment | Posting lane, [rotational-posting-agent#1964](https://github.com/KINGMAKER-SYSTEMS/rotational-posting-agent/pull/1964) |
| Signed-in client proxy, server-only scoped credentials, image fetch only on Crop open, no image in look JSON, Petal look-route/control refusal and the portal Crop off switch | Portal lane |
| Real Good Boy selected-final render and race; boundary/preparing/no-wait proof; Wider/Closer/Reset on phone; three approved recent-page stills; actual Warner before/after | Operator gate; steps O1–O6 below |
| Resolve/combine #179, preserve Worker auth, apply the two route-table rows, run full combined guard/Worker/crop suites and live ingress gates | [PR #179 owner](https://github.com/KINGMAKER-SYSTEMS/content-posting-lab/pull/179) |

These are outside-repo work, not waived requirements. PR #548 stays draft; do
not merge or enable Crop based on this lane's tests alone. No post-final
selection, claim, staff feed or portal editor is implemented in this checkout.

## Round-2 judge map

All three files in `review-2/` were read this session. C = Codex, G = GLM.
Gemini's status list has eleven entries; it has no separate numbered new defects.

| Judge item | Fixed / outside-repo, evidence and owner |
| --- | --- |
| G1 full posting lifecycle; C1 admission/preparation/outcomes; Gemini 1 | **Lab boundary fixed; remainder outside-repo, posting #1964.** Atomic post-final install, durable crop-commit outbox/work set, retain-old-final refresh, no-wait claim, marked/30-minute protection, outcomes/history/export/exact staff copy must land there. The additional in-repo caller-compatibility defect is **fixed** by the default-off Lab switch; Worker contracts run in both states. |
| G2 real gate; C3 real proof; Gemini 3 synthetic framing | **Outside-repo, operator.** Synthetic final landmarks and Warner byte controls pass; real selected-final races/phone/Warner/stills have not run. O below is the exact proof script. |
| G3 full #179 integration; C4 integration prerequisite; Gemini 7 | **Component compatibility checked; outside-repo remainder, #179 owner.** Read current diff and head `3c73214a008f3f9007302148754c735db10447b3`; it adds Worker auth dependencies to existing post-render write routes, with no `services/post_render.py` or `services/ffmpeg.py` diff. We keep those handlers compatible and keep the crop routes' discoverable pre-body dependency. Six exact pinned middleware checks pass with Crop enabled. `docs/pr179-crop-routes.patch` remains the route table/doc addition. Full combination belongs to that owner, not this lane. |
| G4 corrupt saved crop at startup | **Fixed.** Guard `PageCrop` migration validation, skip/log that row, leave `crop_json` NULL and original saved JSON intact. Four bad shapes, a later good row and second restart are asserted in `test_corrupt_crop_backfill_skips_logs_and_continues`. |
| G5 neutral legacy final over-fenced | **Fixed.** Valid centered zoom-1 target accepts a crop-less legacy final regardless of target revision. `test_neutral_legacy_final_remains_available_for_neutral_target` checks actual artifact bytes through restart and then rejects them for zoom 2. Explicit crop-bearing results still need exact target including revision. |
| G6 bare ffmpeg still executable | **Fixed.** Construct one `RenderTools` and use its `ffmpeg` field in the still command and the same object for process limits. `test_still_uses_render_tools_binary` injects a different binary path and checks both; no new resolver or dependency. |
| G7 stale manifest / empty historical import log | **Fixed evidence publication.** Removed the empty log. Prior environment is explicitly historical. `make_manifest.py` is run after the LAST commit, refuses a dirty tree, hashes production/tests/report/run logs and records full final head/base/auth IDs plus versions. Its exact output is stored in lane `environment-final.json` and published verbatim in draft PR #548's body after push; no later commit follows. A file inside a commit cannot contain that same commit's hash, so final-head metadata is deliberately published outside the committed tree. |
| C2 portal/delivery/Petal/comment; Gemini 6 | **Outside-repo.** Portal lane owns authenticated fetch-on-open/no-image-in-look/Petal UI and refusal; posting #1964 owns Worker behavior/comment; operator owns real recent-page stills. `git ls-files '*visualRecipeCompatibility*'` returns no path here. |
| C prior 2 tenant boundary; Gemini 2 | **Fixed in prior round, rechecked** by actual distinct principal, malformed-config, missing-image and scoped-route tests. Portal identity integration remains outside-repo, portal lane. |
| C prior 4 auditable logs; Gemini 4 | **Fixed evidence access.** Existing red/mutant `.log.gz` files now also have exact decompressed `.log` siblings; new round-2 red logs are plain text. Current broad and focused results below supersede historical logs. Main failures caused by absent crop schema are baseline feature comparisons, not proof of the specific migration/fencing bugs; afac141 replay exposes those exact defects. |
| C prior 5 still crash durability; Gemini 5 | **Fixed in prior round, rechecked.** File/per-page flock/fsync/rename/directory-sync ordering and interruption/retry tests pass. This does not establish real host power-loss behavior. |
| Gemini 8 missing crop validation, 9 server still recency, 10 status without legacy reparsing, 11 missing-image route | **Fixed in prior round, rechecked** in `test_crop_review.py` and related job tests. New migration recovery closes G4's separate remaining startup defect. |
| C PR-language notes | **Fixed.** PR body calls the fixture “a test video made like Warner's,” omits a leading raw commit ID, and lists every outside owner under the exact requested heading. Technical manifest is in the last section. |

The round-1 map and original execution records remain in Git history at afac141;
this report replaces the old status rather than presenting those old runs as
verification of this head.

## Exact verification and red-first evidence

All commands use the existing lane `.venv`, originally made with
`python3 -m venv .venv`; this session checked `.venv/bin/python` by running the
suites. Output and exact source hashes for the final tree are in the final-head
manifest. No whole offline CI gate was run: repo AGENTS says not to run it locally.
Render/test scratch is on the external drive under this lane's `ext` symlink.

Round-2 regression file was written before production edits. The first trial
had two test-fixture problems (wrong fake source hash and a restarted clock not
fixed to the future fixture's NOW); corrected before accepting evidence. The
final file was also replayed on untouched afac141 and main. These are explicitly
baseline replays, not a new claim of chronological red-first after editing.

From the lane, unless noted:

- `cd repo && ../.venv/bin/python -m pytest -q tests/test_crop_round2.py --basetemp=../ext/red-round2-final`: **12 failed** before production edits (`red-round2-final.log`). G4 fails on validation escaping startup; G5 fails kept_aside vs succeeded; G6 fails the executable equality; switch cases fail on old-caller admission.
- `cd ext/prefix-round2 && /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/.venv/bin/python -m pytest -q tests/test_crop_round2.py --basetemp=/Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/ext/red-prefix-round2`: **12 failed** on untouched afac141 with the corrected initial test file (`red-prefix-round2.log`). The final 13-case file also produced **13 failed** on untouched afac141 (`red-prefix-final-round2.log`), using the same command with basetemp `ext/red-prefix-final-round2`.
- `cd ext/baseline-round2 && /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/.venv/bin/python -m pytest -q tests/test_crop_round2.py --basetemp=/Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/ext/red-main-round2-final`: **12 failed** on pinned main `4e64c9f` before production edits (`red-main-round2-final.log`); its crop feature/schema is absent.
- `cd repo && ../.venv/bin/python -m pytest -q tests/test_crop_round2.py --basetemp=../ext/green-round2-final`: **12 passed** (`green-round2-final.log`).
- `./verify-round2.sh`: **706 passed** before the final enqueue-only page-ID correction and thirteenth regression; the final affected rerun below covers both (`verified-round2.log`). The committed script spells out the full touched-area command: crop/review/round2, jobs/source, render/timed, receipt/authority/corruption/nested/dedup/legacy and pool/Worker suites. This includes decoded crop framing and pinned-main final/receipt/QA byte equality for Warner-shaped input with Crop off and on.
- The final Worker test was then made main-compatible (use `getattr` for optional crop and an independent three-page fixture list), without changing production code. `cd repo && ../.venv/bin/python -m pytest -q tests/test_pool_supplied_worker_contract.py --basetemp=../ext/worker-round2`: **6 passed**, including every listed page and one unlisted page with switch off and on (`worker-round2.log`).
- `cd ext/baseline-round2 && /Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/.venv/bin/python -m pytest -q tests/test_crop_round2.py tests/test_good_boy_crop.py tests/test_crop_review.py tests/test_pool_supplied_worker_contract.py --basetemp=/Users/rt-studio-mac/dev/ec/work/1204-gb-lab-crop/ext/red-main-last-round2`: **58 failed, 8 passed** (`red-main-last-round2.log`). main controls include Warner in both states, legacy status and old Worker calls. This comparison is retrospective.
- Additional rollout regression, written and failed before its fix: `cd repo && ../.venv/bin/python -m pytest -q tests/test_crop_round2.py -k old_caller_job --basetemp=../ext/red-enable-round2`: **1 failed, 12 deselected** (`red-enable-round2.log`). Save the editable page ID even for legacy jobs admitted while off; enabling and changing the target now fences them without a restart.
- Final affected-area rerun after that metadata correction: `cd repo && ../.venv/bin/python -m pytest -q tests/test_crop_round2.py tests/test_crop_review.py tests/test_good_boy_crop.py tests/test_post_render_jobs.py tests/test_source_treatment.py tests/test_pool_supplied_worker_contract.py --basetemp=../ext/final-affected-round2`: **227 passed** (`final-affected-round2.log`).
- `CONTENT_LAB_GOOD_BOY_CROP_ENABLED=1 .venv/bin/python verify_auth179.py`: **6 checks passed** (`auth179-round2.log`), against #179 Git object at the pinned head, not a full merged-branch run.
- `cd repo && ../.venv/bin/python -c 'import app; print("app import passed")'`: **exit 0**, printed `app import passed`; `git -C repo diff --check`: **exit 0** (`checks-round2.log`).

Prior rounds' test counts and logs are historical under
`docs/evidence/crop-review-1`. Plain red logs now permit reviewing tracebacks
without unpacking binary Git diff payloads. Their original pytest whitespace is
preserved; `.gitattributes` disables whitespace warnings only for these proof
logs. The first staged check reported that log whitespace; the final commit-range
check passes with this narrow standard Git attribute. Python 3.11, Docker, full CI and all
real media/operator flows remain unverified; run those in the owning release gate.

## Exact posting/portal contract — outside this checkout

1. Posting #1964 commits increasing crop revision, target, operation ID and
   eligible post work set transactionally, including Undo/Reset. Persist and
   retry the scoped Lab crop-target outbox before submitting exact crop/revision
   in both request and hashed slot. Coordinate callers before enabling the Lab
   switch. New enabled jobs without crop refuse; disabled old callers work.
2. Refresh queues a replacement without deleting the old final. Validate final
   bytes/receipt, then atomically compare receipt crop with the post's current
   target AND preparation/30-minute state at install. Lab cannot revoke a stream
   already started or know a not-yet-delivered commit. A stale result stays aside.
   Matching completion at 29 minutes after save at 31 is discarded. Marked posts
   keep their final.
3. Claim immediately uses the available final; never waits. At the 30-minute
   boundary emit exactly `Crop render out of date on {page}; re-rendering.`
   Persist the posted previous-framing miss, export it with its post and show it
   in Changes. Track every work-set member/outcome through replay, cancellation,
   restart and supersession; complete under draft 48 section 4.6. New posts use
   the current crop. Size/color do not wait for crop.
4. Portal authenticates the signed-in client/page, selects its tenant-bound
   server credential, keeps both machine secrets server-side, fetches the own
   image route only when Crop opens, and keeps it out of look JSON. Petal look
   writes return `look_fixed_for_page`; no look/Crop/Save controls. Its existing
   posting path remains unchanged. Operator creates one approved recent still
   per editable page through normal approved source jobs.
5. Posting owner fixes `visualRecipeCompatibility.js`: Lab applies explicit crop
   for Glass/Drop/Off Duty, pool grade/speed are not repeated, Petal stays fixed.
   The file is not tracked in this repo; no other checkout was changed.
6. #179 owner applies `docs/pr179-crop-routes.patch`, preserves route auth
   dependencies, resolves older-main differences and runs full combined guard,
   Worker-call and crop suites on the combined head. This lane's six component
   checks do not satisfy that release requirement.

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

Re-found frozen draft 48 section 5.2 item 6 at input lines 980–1013, section 6
item 1 at 1036–1038 and section 7 crop/boundary races at 1123–1133. Re-found all
edited functions in the current source; did not edit from stale spec line numbers.

| Piece | Spec / rung |
| --- | --- |
| Crop graph/source check/request and result binding | 5.2.6/6.1; rung 2 existing crop filter and renderer |
| Current-target fence / neutral legacy correction | 5.2.6/7; rung 2 existing SQLite job metadata and PageCrop validator |
| Corrupt migration skip/log | 5.2.6 durable identity; rung 2 existing migration/logger, rung 3 exception handling |
| Still tool selection | 5.2.6 still; rung 2 existing RenderTools and bounded process runner |
| Default-off rollout gate | 5.2.6 proof gate; rung 3 existing os.getenv pattern, rung 5 exact-value check |
| Scoped still delivery/durable publication | 5.2.6; rung 2 existing FastAPI/SQLite/Pillow, rung 3 hmac/flock/fsync |
| Final evidence manifest and readable logs | Proof gate; rung 3 hashlib/subprocess/json/gzip, no new packages |
| Post lifecycle/editor/real proofs | 5.2.6/4.6/5.3/7; owning posting/portal/operator work, not duplicated here |

## Delivery, cleanup and limits

Same branch `gb-crop-applied`; same draft [PR #548](https://github.com/KINGMAKER-SYSTEMS/content-posting-lab/pull/548).
The final-head manifest and push/readback record are published in its body after
the last commit. The generated manifest is never committed afterward, so its head
stays the actual delivered head. It is also saved as lane `environment-final.json`.
No merge, force push, main push, deployment, production D1, phone action or person
message was authorized or performed. `git ls-files '*visualRecipeCompatibility*'`
checked the Worker-comment ownership. `ollama ps` showed no loaded models; no
model was started or used. Lane venv retained (`du -sh .venv`: 242 MB).

Removed lane-owned disposable worktrees `ext/baseline-round2` and
`ext/prefix-round2` using `git worktree remove --force`; removed generated Python/
pytest caches, the external lane render/test scratch directory
`/Volumes/OWC-Envoy-Ultra/ec/1204-gb-lab-crop-round2` and lane `ext` symlink.
`cleanup-round2.log` records each path and final empty `ollama ps`. Source,
small run logs and the requested venv remain. No model weights were loaded.

Not checked: real Good Boy/Warner media, three live stills, actual post-selected
final races, preparation/claim, staff feed/export/Changes, operation work sets,
portal client session/fetch/phone/Petal refusal, full #179 integration, live
credentials, Python 3.11, Docker or whole offline CI. The exact owner and next
verification step for each is above. This lane completes the in-repo round-2
fixes; the feature as a whole remains blocked until those owners pass their gates.

LANE STUCK: Posting #1964, portal delivery, full #179 integration and operator render/race/phone/Warner proofs must pass before Crop is enabled.
