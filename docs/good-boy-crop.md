# Crop in prepared Good Boy clips

This is the Lab half of Look Editor draft 48, section 5.2 item 6. Keep the portal
crop gate closed until the posting changes and operator proofs below pass.
The Lab switch `CONTENT_LAB_GOOD_BOY_CROP_ENABLED` defaults off: only the exact
value `1` enables crop admission, targets, still generation and image routes.
Do not set it until posting PR rotational-posting-agent#1964, portal delivery,
operator proofs and the full #179 combination pass. An operator-approved isolated proof instance may enable the flag to run the
proof gate; live switches stay off until it passes. No live setting was changed.
While off, existing crop-less callers keep their former source/render path;
explicit crop submissions and direct renders refuse `crop_disabled`, and crop
routes return 503. Saved crop requests remain schema-readable across restarts.
Turn it back off to stop new crop work; this does not undo post-selected finals.
Posting/portal must keep their Crop switch off too.

Drop (`acct:user6390595910283`), Off Duty (`acct:user8696130597870`) and Glass
(`acct:user2524162424686`) can send this extra record in **both** the v1 render
request and its immutable hashed slot payload:

```json
{"crop":{"zoom":1.5,"focusX":0.5,"focusY":0.5,"page_revision":7}}
```

`clipCrop` in `render_treatment_json` must have those same three framing values.
Use the revision that set the crop, not the revision of an unrelated later size
or color save. Reset sends zoom 1 and both focuses 0.5 with its crop revision.
The record is returned in queued/failed/succeeded status and in the exact hashed
receipt; receipt verification rejects a different or absent record. Replays retain
it across restart. A changed crop needs a new hashed slot payload and idempotency
key, through the posting service's normal refresh path.

This record is accepted only for the three named pages, v1, and receiptless pool
sources. Existing pool authorization still applies. It cannot be combined with
source-duration repair. Proven already-treated sources retain the existing
single-treatment contract. The Lab applies only the page crop, before caption
composition and letterboxing; it does not add grade or speed. Both clean and
burned variants, including caption QA references, use the same crop.

Old requests without the record keep their exact serialized shape. A non-default
crop on these three receiptless pool pages no longer passes the source-matches
check; rendering it without the record fails `crop_metadata_required`. Existing durable neutral requests retain their serialized shape. When enabled, new editable-page
job submissions require the record, including reset/default zoom. Petal has no opt-in.

## Source image

After an authenticated source download, workers save one uncropped frame for
each editable page under the private render root in `crop-images-v2`. A durable
server-assigned AUTOINCREMENT admission order wins under a per-page file lock;
caller timestamps cannot freeze the image. Legacy jobs receive an order once on
first execution. JPEG contents and ordering mtime are fsynced before atomic replace,
then the image directory and render root are fsynced. Temporary files are removed
on handled failure; a process kill may leave an unservable temporary file, which
the next writer replaces. Old `crop-images` files are left intact for rollback
and never used with the new ordering scheme. Images are at most 720 pixels tall and 60,000 bytes. A still
failure is logged and does not stop the final render. The first image requires
one render job for that page; before it exists the route returns 404.

`GET /api/control-plane/v1/clients/1c99ba5e/pages/{page_id}/crop-image`
requires the existing machine bearer, exact `X-RT-Page-Id`, and a separate
`X-RT-Crop-Token` identifying a server-configured tenant/page principal. Configure
`CONTENT_LAB_CROP_IDENTITIES` as a JSON list of records with `token`, `client_id`
and `page_ids` (nonempty string list). Issue separate secrets to each tenant
proxy, never browser code; keep them out of logs. Duplicate tokens, malformed or
missing configuration fail closed (503). Unknown credentials return 401; a valid
Warner principal requesting the Good Boy URL returns 404. The URL and page header
do not establish tenant membership. The closed resource map also refuses Warner
resources, Petal and unknown pages. The response is
`image/jpeg` with `Cache-Control: private, no-store`. No local path or source URL
is accepted. The portal's signed-in client proxy must enforce its own client
scope and fetch only when Crop is opened; no image is added to look JSON.

## Posting integration required before release

The Lab owns immutable jobs and artifacts, **not** current planned posts, claim,
look history or crop-operation work sets. Its succeeded job is not authority to
install a final. In rotational-posting-agent:

- Send and retain the crop record end to end; admit only when receipt crop equals
  the post's current target crop. A page revision copied onto a post alone proves
  nothing about its final. A stale result stays separate from the current final.
- A crop commit captures the eligible planned-post work set durably with its
  target. Refresh queues new renders without deleting existing finals. Only
  matching results may replace an unprepared final, in a conditional write that
  also rechecks today's preparation rule (ready final within 30 minutes).
- Already preparing posts retain their final. Results finishing after that
  boundary are discarded; they never revive superseded work. Claim uses the
  existing final immediately and never waits for a renderer.
- Record each captured member as delivered, previous-framing when posted, or
  cancelled. Supersession preserves finished outcomes and removes outstanding
  members. Finish the operation only using draft 48 section 4.6's rules.
- At the 30-minute boundary export exactly:
  `Crop render out of date on {page}; re-rendering.`
  Export previous-framing misses with their posts and show them in Changes.
- Fix the misleading comment in `visualRecipeCompatibility.js` (spec's old
  lines 178–185). That file is not in this Lab repo (`git ls-files` checked).

## Current-crop delivery fence

Before refresh, posting must deliver each committed crop through
`PUT /api/control-plane/v1/clients/1c99ba5e/pages/{page_id}/crop-target`, with the
same three credentials as the image route. Body is the crop record above.
Revision must increase for every crop change, including Undo and Reset, even
when zoom returns to an earlier value. An identical revision/value is idempotent;
a lower revision or conflicting same-revision value returns 409. Persist a
posting-side outbox with the crop commit and replay it until this PUT succeeds.
Deliver it before enqueueing any render for the new crop. The shared Worker
bearer alone cannot advance this target. Enqueue requires an exact current target;
a missing target refuses `crop_target_required`; a mismatch refuses
`crop_out_of_date`. Old idempotency replays return current status without changing
the target. When enabled, new editable-page submissions without a crop refuse
`crop_metadata_required`, including default zoom. Old durable requests keep their
original hashes. A legacy crop-less result retains delivery authority with no
target or with a centered zoom-1 target, regardless of that target's revision;
a non-neutral target fences it. A corrupt saved crop is skipped and logged by job
ID during backfill without changing the original submission or stopping startup.
Still extraction uses the same `RenderTools.ffmpeg` binary setting as rendering.

Crop and page metadata live in their own durable job columns; status does not
revalidate legacy requests merely to expose crop. A job whose saved crop differs
from the current target reports `state: kept_aside`, `crop_current: false`, and
`error_code: crop_out_of_date`, with no downloadable artifacts or final hashes.
Its immutable rendered bytes remain separate. Completed jobs are fenced on every
status/artifact read, including changes arriving during file verification; ACK
checks the current target in its write transaction. A late result and a replay
cannot move the page target backwards. A current result reports its exact crop
and `crop_current: true`.

This is a delivery snapshot, not a distributed installation lock. A target can
change after an HTTP response begins, or before the outbox reaches Lab. Posting
MUST compare the receipt crop against its own authoritative target and recheck
preparation/30-minute state atomically when installing the final. It must never
use Lab `succeeded`, `crop_current`, a copied revision, or an ACK as permission to
skip that conditional write. Already installed files stay available to claim.
No job status causes a post to wait.

## PR #179 integration

Read and pinned #179 at `3c73214a008f3f9007302148754c735db10447b3`.
Its diff changes write-route auth decorators, not ffmpeg or renderer services.
Preserve its Worker dependencies. Our crop routes use a header-only dependency
marked `route_auth_before_body`; its middleware discovers and checks it before
parsing the new PUT body. A lane verification runs that exact pinned middleware
against both real crop routes, including anonymous malformed bodies.

Apply `docs/pr179-crop-routes.patch` when combining with #179. It adds both routes
as TOKEN to that branch's test and documentation tables. The patch applies to the
pinned head and its `test_docs_table_matches` passes after application. These
files do not exist on this lane's main base; do not copy in #179's entire security
change merely to add two table rows. Full combined route-auth and Worker-call
suites still must run after resolving the branches' older-base differences.
This is an explicit integration prerequisite; no full combined pass is claimed.
