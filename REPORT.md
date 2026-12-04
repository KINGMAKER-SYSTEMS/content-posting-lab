# Crop applied in Content Lab

## Done

Built the Lab part of frozen Look Editor draft 48 section 5.2 item 6 on
`gb-crop-applied`, from main `4e64c9f`. No deployment, production database change,
merge, main push, or message to a person was performed.

- Drop, Off Duty and Glass use the existing centered `_clip_crop_filter` in the
  delivery graph. Default zoom keeps the old graph. Petal cannot opt in.
- A non-default crop on these receiptless pool sources no longer counts as a
  source that already matches. Rendering that crop without metadata is refused before media IO. Existing pool source authorization remains required.
- New crop-enabled callers send `{zoom, focusX:0.5, focusY:0.5, page_revision}` in
  `crop`, in both request and hashed slot. Zoom must match `clipCrop`. Status and
  receipt retain it; receipt validation refuses a different revision. Reset/default
  callers send it too. Old requests omit the new field exactly as before.
- The clean final, burned final and caption QA reference share the same crop.
- Workers save an uncropped source JPEG per editable page: height <=720, bytes
  <=60,000. Publication uses a per-page lock and atomic replace. Older request
  times cannot replace newer images. Failed still creation is logged without
  stopping the final render.
- A separate machine-authenticated image GET binds the client and exact page.
  Warner, Petal, wrong-page and traversal requests are refused. Images are never
  in look JSON. See `docs/good-boy-crop.md` for the exact request and route contract.
- Synthetic Warner-shaped final, receipt and QA bytes are compared against the
  whole renderer loaded from pinned main, using the same source and clock.

## Not done / release blockers

The complete requested end-to-end crop behavior is **not finished** in this repo.
`services/post_render.py` explicitly leaves final-object admission to its caller;
`services/post_render_jobs.py` owns jobs, not scheduled posts. This checkout has
no posting Worker or portal. The following must land in rotational-posting-agent
and the portal before crop is enabled:

1. Current-crop comparison at final installation, out-of-date refresh/requeue,
   keeping the old final until a matching one can be installed, atomic preparation
   boundary checks, keeping/discarding late results, and never waiting at claim.
2. Durable crop-operation work sets, delivered/previous-framing/cancelled outcomes,
   supersession, operation history and staff exports. Staff copy must be exactly
   `Crop render out of date on {page}; re-rendering.` at the 30-minute window.
3. Posting and portal image proxies, signed-in client checks and fetching the
   image only when Crop opens. Live stills for all three pages require their own
   source jobs; this lane only generated synthetic test images.
4. The misleading comment in `visualRecipeCompatibility.js` (spec's old lines
   178–185). `git ls-files '*visualRecipeCompatibility*'` returned no file here.
   Update it in the posting repo to say the explicit crop is applied in Lab for
   these three pages; do not claim pool grade/speed are reapplied.
5. Operator real Good Boy render, real crop races and phone framing checks below.

A Lab `succeeded` job is not permission to replace a post's final. Its receipt
only proves the crop requested for those immutable bytes. No portal proof flag
was enabled. No claim, schedule or post data was changed.

## PR #179 overlap

Read `gh pr diff 179 --repo KINGMAKER-SYSTEMS/content-posting-lab` before edits.
At check time it was OPEN, head `3c73214a008f3f9007302148754c735db10447b3`.
The current diff touches `routers/post_renders.py` auth decorators; it has **no**
`services/post_render.py` or `services/ffmpeg.py` diff. This branch leaves existing
write decorators alone and appends a GET with the existing bearer/page checks.

When combining with #179, add the exact new GET to its
`tests/test_route_auth_guard.py` TABLE and `docs/route-auth-table.md` as TOKEN,
following the artifact GET. Those files do not exist on this base. The exact row
is in `docs/good-boy-crop.md`. Without it, #179's unclassified-route test will fail.
Preserve #179's Worker-auth dependencies on writes. The combined branches were
not tested; this integration step is a release blocker, not a claim of merge
readiness. #179 was not merged or edited.

## Spec map and checked source locations

| Spec | Work / boundary |
| --- | --- |
| 5.2 item 6, lines 980–985 | Lab graph + non-default source check implemented. Re-found `_video_graph` at main line 564 and `source_visual_matches` at 934+, rather than trusting the old :899 cite. `_clip_crop_filter` is still at ffmpeg.py:361. |
| 5.2 item 6, lines 986–1003 | Request/result identity implemented in Lab. Planned-post replacement, claim, work sets and outcomes require posting code, absent here. |
| 5.2 item 6, lines 1005–1007 | Worker-produced small source still and client/page-scoped image route implemented; portal fetch behavior requires its repo. |
| 5.2 item 6, lines 1008–1013 | Synthetic checks below; operator proofs pending. Worker comment absent, listed above. |
| 6 item 1 | Rechecked current graph/source exception; changed only the named editable pool path. |
| 7, lines 1123–1133 | Exact real race procedure below; not executed here. |
| 4.6 / 5.3 | Posting-owned work-set/outcome and staff-copy contract documented, not implemented here. |

Page identities were checked in repo tests (including
`test_pool_supplied_page_ids.py`, `test_captionless_pool_recipe.py`, and
`test_pool_supplied_worker_contract.py`), rather than inferred from display names.
Good Boy and Warner data, members and settings were never copied across.

## Tests and commands

Run from the lane unless a command starts with `cd repo`. Logs are kept in the
lane. The venv is inside the lane as requested. Selected direct runtime packages
were pinned to this repo's requirements; this is a focused test environment, not
a full production image. Python is 3.15.2 here; production Docker targets 3.11.

- Setup: `python3 -m venv .venv`. Install commands and package results are in
  `venv-install.log`, `venv-pins.log`, `venv-extra.log`, `venv-telegram.log`.
- Initial focused run:
  `cd repo && ../.venv/bin/python -m pytest -q tests/test_good_boy_crop.py tests/test_post_render_jobs.py tests/test_source_treatment.py tests/test_post_render.py`
  **531 passed**, `focused.log`. This preceded the final single-scale graph
  adjustment and one added wiring test; the affected final tests are below.
- Final red-first run, production files restored to main for this run, then our
  saved patch reapplied:
  `cd repo && ../.venv/bin/python -m pytest -q tests/test_good_boy_crop.py --basetemp=../ext/red-final`
  **24 failed, 1 passed** on original main code.
  `red-final.log` has each failing test ID. The unchanged Warner baseline control
  passes main by design; it checks preservation, not missing new behavior.
- Final verification:
  `cd repo && ../.venv/bin/python -m pytest -q tests/test_good_boy_crop.py tests/test_post_render.py tests/test_post_render_timed.py tests/test_post_render_timed_jobs.py tests/test_post_render_receipt_authentication.py tests/test_post_render_authority_corruption.py tests/test_post_render_nested_authority.py tests/test_post_render_dual_dedup.py tests/test_post_render_legacy_upgrade.py tests/test_pool_supplied_page_ids.py tests/test_pool_supplied_worker_contract.py --basetemp=../ext/final`
  **510 passed**, `final-tests.log` (final code).
- `git diff --check`: exit 0, no whitespace errors after tests.
- `cd repo && ../.venv/bin/python -c 'import app'`: exit 0, no output (`import.log`).

Tests cover all three editable pages, zoom/focus/revision validation, slot and
receipt binding, replay/restart, refusal before IO, real synthetic cropped pixels,
burned-caption reference QA, still size and uncropped pixels, older-image ordering,
worker-to-still wiring, auth, tenant/page isolation, and full-main-renderer byte
comparison for a synthetic Warner-shaped page. No real client media was used.

## Ponytail ladder

| Piece | Rung used |
| --- | --- |
| Crop graph | 2: reuse `_clip_crop_filter` and delivery graph; no second crop implementation. |
| Crop contract validation | 4: existing installed Pydantic; one small typed record with centered focus. |
| Durable request/result binding | 2: existing hashed slot, SQLite job, idempotency and receipt authority. No new job table. |
| Source still | 2: existing bounded ffmpeg runner; 3: stdlib file lock and atomic rename; 4: installed Pillow for JPEG budget. |
| Client-scoped image GET | 2: existing machine bearer and page header; 6: closed three-page tenant map. |
| Tests | 2: existing render/job fixtures, original main code and ffmpeg. No added dependency. |
| Posting ownership | 2: retain the existing downstream admission boundary; no pretend scheduler inside Lab. |

## Exact operator proof steps (not run by this lane)

1. Land the posting and portal integration above using their normal review/release
   process. Add #179's route classification if that auth change is included. Keep
   the crop UI proof gate off. Pick one real Good Boy editable page and its own
   approved source clip. Record page/client identity, slot ID, scheduled time,
   source SHA, current final SHA, current crop and the revision that set it.
   Keep credentials out of proof files. Preserve existing client separation.
2. Submit a real replacement through normal posting preparation with centered
   zoom 1.5 and the matching crop record in request and slot. Download the **final
   MP4**, receipt and QA image through their authenticated normal routes. Check
   `shasum -a 256 final.mp4`, the receipt source/final/treatment/crop bindings,
   and `ffprobe -v error -show_entries stream=width,height,codec_name,pix_fmt -of json final.mp4`.
   Decode it with `ffmpeg -v error -i final.mp4 -f null -`. Extract a matching-time
   frame from final and source. Inspect actual framing against the source with
   centered 1.5x crop, not only receipt/row values. Keep the proof hashes and
   screenshots in the operator's approved evidence store.
3. Fetch this page's crop-image through the signed-in client path, only with Crop
   open. Check `wc -c crop.jpg` <=60000 and
   `ffprobe -v error -show_entries stream=width,height -of json crop.jpg` height
   <=720. Compare its uncropped view to that same page's source. Verify the other
   two editable pages each get their own image after a source job. A Warner
   session cannot read any Good Boy image; Petal has no crop image/control.
4. Real undo race: select a post with its old final ready at **31 minutes** before
   posting. Save crop A and pause its render. Undo A to the prior crop and allow
   that render to finish first. Then deliver A late. Replay every operation ID
   and job submission. Download the post's actual chosen final after each result.
   Only the current target's final may replace the old final, and the late A file
   must not overwrite it. Verify the **file framing** and SHA, history and work-set
   outcomes. Repeat with A followed by B, then with A followed by Reset.
5. Boundary race: repeat a save at 31 minutes, keep the replacement running until
   **29 minutes**, and let it finish with a matching crop. The ready old final
   must remain unchanged; the late replacement must be discarded. Observe the
   exact staff line at the 30-minute window. Let the post claim and post on time
   with its old final, record/export its previous-framing miss and finish the
   operation. Also exercise cancellation as the alternative terminal outcome.
   Repeat with a post already preparing at the moment of save. Download and
   inspect the retained file; a row-only assertion is insufficient.
6. Exercise combined size/color/crop saves, crop supersession and duplicate/lost
   responses through posting's tests and operator fixture: current size/color
   must reach claim without waiting for crop, and exactly one combined history
   outcome must name the retained fields. Check durable operation work-set
   membership and terminal outcomes after restart.
7. On a phone compare Wider, Closer and Reset with the matching final's framing.
   Reset must write zoom 1 and focus 0.5/0.5. Inspect the uncropped source preview,
   not a dark caption frame. Confirm Petal remains fixed. Only after all required
   evidence passes may the operator enable crop in the portal.

## What was not checked

No real Good Boy/Warner media, phone, live source still, portal UI, production
schedule, D1 row, staff feed or final installation was accessed. No real crop
race, claim timing, cancellation/outcome flow, combined-save history, full offline
CI gate, Docker build, production Python 3.11 run, or combined #179 test run was
performed. The repo instructs agents not to run its full offline gate locally.

## Cleanup and delivery

Removed drive-backed `ext/red`, `ext/red-final`, `ext/final` render/test output;
initial default pytest roots `pytest-1`, `pytest-2`, `pytest-3` identified by this
lane's unique new crop-test names; `profile.txt`, `sample.log`; and this checkout's
Python test caches (`__pycache__`, `.pytest_cache`). Exact paths are in lane
`cleanup.log`. Kept the small test venv, source checkout, state, ledger and proof
logs for review. No model was started for this job.
Branch: `gb-crop-applied`. Draft PR link and pushed commit are recorded in the lane report after publication.

LANE STUCK: Posting-side crop admission, claim/outcomes and operator proof remain outside this repo.
