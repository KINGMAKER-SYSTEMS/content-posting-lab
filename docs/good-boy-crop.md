# Crop in prepared Good Boy clips

This is the Lab half of Look Editor draft 48, section 5.2 item 6. Keep the portal
crop gate closed until the posting changes and operator proofs below pass.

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
check; rendering it without the record fails `crop_metadata_required`. Existing
neutral requests remain usable for rollout. New crop-enabled posting callers
must always send the record, including reset/default zoom. Petal has no opt-in.

## Source image

After an authenticated source download, workers save one uncropped frame for
each editable page under the existing private render root. A newer request time
wins under a per-page file lock. JPEG publication is atomic; temporary files are
removed on failure. Images are at most 720 pixels tall and 60,000 bytes. A still
failure is logged and does not stop the final render. The first image requires
one render job for that page; before it exists the route returns 404.

`GET /api/control-plane/v1/clients/1c99ba5e/pages/{page_id}/crop-image`
requires the existing machine bearer and the exact `X-RT-Page-Id`. The server's
closed tenant/page map refuses Warner, Petal and unknown pages. The response is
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

## PR #179 integration

The current #179 diff changes post-render write decorators to Worker auth and
adds a route-auth table/guard. It has no ffmpeg or post_render service patch.
Preserve those decorators. This new GET already checks the same machine bearer
inline and binds page plus tenant. When combining branches, register this exact
route as `TOKEN` in `tests/test_route_auth_guard.py`'s `TABLE` and
`docs/route-auth-table.md`, following the existing artifact GET row:

```
('GET', '/api/control-plane/v1/clients/{client_id}/pages/{page_id}/crop-image'):
    ('TOKEN', '', 'CONTROL_PLANE_TOKEN bearer; exact page and fixed client/page map')
```

Those two files do not exist on this lane's base. Until the row is added #179's
unclassified-route test will fail. Run its guard and Worker-call tests together
with the crop tests after integration. This lane did not merge either branch.
