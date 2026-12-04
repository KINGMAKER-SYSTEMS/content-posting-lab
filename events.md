time: [17:24] [09-01-26]
agent: [codex] [gpt-5] [caption_renderer_bridge]
worktree: [feat/typed-caption-render-plan-20260901] /private/tmp/content-lab-caption-renderer
type: [feature-request]: Typed caption render contract
area: [backend]: Dossier and Calendar caption bytes for Rail

Added `POST /api/burn/caption-render/v1` and the reusable typed renderer in
`services/caption_render.py`. The contract accepts the existing Rust
`CaptionStyle` wire fields, resolves only installed non-italic TikTokSans font
bytes, preserves explicit line breaks, returns deterministic 1080x1920 PNG
bytes plus caption/style/font/plan/artifact hashes, and fails closed on missing
fonts, unknown fields, incomplete styles, or clipped output. Verification:
`tests/test_caption_render_contract.py` 14 passed; Burn API regression selection
40 passed. No deployment, video mutation, phone action, scheduling, or post.
_________________________________________________________________________________

time: [16:30 EDT] [04-10-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/miniapp-agent-authz-20261004-r2] [/tmp/content-posting-lab-pr217-envdoc]
type: [docs]: Document Mini App agent key requirement
area: [writing] [backend]

Clarified that `MINIAPP_AGENT_KEY` is required to enable Mini App agent routes,
which return 503 when blank or unset. Added no secret value. Documentation-only
PR #217 update; no merge or deployment performed.
_________________________________________________________________________________

time: [17:00 EDT] [24-09-26]
agent: [Codex desktop] [gpt-6-astra]
worktree: [fix/source-master-loop-20260924] [/Users/ecfromthedc/dev/wt/source-master-loop]
type: [bug report] [durability]: Preserve full creator masters and safe retries
area: [backend] [testing]

Adversarial review of the long-master intake found that source-import mode still
preferred a Google Drive streaming derivative over its original `source` format,
the post-download capacity gate counted bytes already present on disk, and an
expired live runner could continue deleting or writing inside a retry's reused
artifact root. Source imports now prefer the original source format with bounded
fallbacks, reserve only the additional normalized output after download, and
cancel plus join an owned expired runner before allowing an idempotent retry.
The task registry also removes only the exact completed task so an old callback
cannot evict a replacement. The expanded source-import, yt-dlp, execution, and
production-image suites pass 82 tests; a live extractor probe selects the 28:22
Google Drive master as format `source` rather than the 137+140 derivative.

_________________________________________________________________________________

_________________________________________________________________________________

time: [17:51] [09-01-26]
agent: [codex] [gpt-5] [caption_renderer_bridge]
worktree: [feat/typed-caption-render-plan-20260901] /private/tmp/content-lab-caption-renderer
type: [feature-request]: Port-8002 typed caption runtime
area: [backend]: Rail-reachable caption render contract

Exposed the existing `content-lab.caption-render-request.v1` contract through
the posting Mac's standalone `burn_server.py` route at
`POST /api/burn/caption-render/v1`. The port-8002 route calls the same renderer
module as the hosted Burn router and preserves the same fail-closed schema and
artifact hashes. Verification: `tests/test_caption_render_contract.py` 15
passed, including the standalone FastAPI route. No video, phone, scheduler,
lease, or post mutation.
_________________________________________________________________________________

_________________________________________________________________________________

time: [17:58] [09-01-26]
agent: [codex] [gpt-5] [caption_renderer_bridge]
worktree: [feat/typed-caption-render-plan-20260901] /private/tmp/content-lab-caption-renderer
type: [feature-request]: Typed caption quality gate and local rollout
area: [backend]: Content Lab Burn runtime on port 8002

Extended the existing overlay quality gate to validate typed renders against
their exact Dossier position, alignment, and offset while preserving the legacy
centered burned_003 gate for untyped callers. Deployed the typed renderer and
gate to the existing launchd port-8002 runtime; health is 200 and both
middle/center and top/left bridge smokes passed. The top/left smoke produced
style SHA `sha256:512514a815f9516244f8aeff4d0f54fa36a068fd3642c3532a11633f1d0f939f`
and overlay SHA `sha256:dc3275888cc20abf27552254596daf27cc022a0d85cff5565c7547e5dc1d1d51`.
Verification: caption-render plus quality-gate tests 24 passed. No video,
scheduler, slot, lease, device, phone, or post mutation.
_________________________________________________________________________________

_________________________________________________________________________________

time: [19:22] [09-01-26]
agent: [codex] [gpt-5] [dossier_recipe_v4_bridge]
worktree: [fix/dossier-recipe-v4-caption-20260901] /private/tmp/content-lab-caption-renderer
type: [bug report]: Dossier recipe v4 registration seam
area: [backend]: Content Lab recipe, generation, and source execution

Added closed support for `dossier.recipe-spec.v4`, preserving the exact
Control Plane caption corpus, canonical sentiment register, and optional
slingshot share beside the existing typed production selection. Content Lab
does not choose or reinterpret the caption selection. Both AI generation and
sourced-video recut resolution now retain the exact v4 recipe bytes. Focused
verification: 53 recipe, generation, source-execution, and dossier-execution
tests passed. No deployment, provider generation, video mutation, scheduler,
slot, lease, device, phone, or post action.
_________________________________________________________________________________

_________________________________________________________________________________

time: [19:58] [09-01-26]
agent: [codex] [gpt-5] [shipstream_source_projection]
worktree: [fix/shipstream-source-projection-20260901] /private/tmp/content-lab-source-vault.hRWhhH
type: [bug report]: ShipStream page source missing from Dossier and recut execution
area: [backend]: Master Pages, ShipStream, and Content Lab source projection

Projected each exact Master Pages ShipStream vault source manifest into the
existing page-scoped source-library contract. Registered page masters and
explicitly page-bound historical posted cuts now appear as Dossier source
options and resolve through the recut executor without accepting superseded
generic masters, foreign pages, or refill-cut drift. Live Love Late Night Walks
and Things I Left Unsaid manifests parsed successfully with 17 and 12 exact
page sources. Focused control-plane, Dossier, source-library, and execution
verification: 105 passed. No generation, bucket write, scheduler, phone, slot,
lease, or post action.
_________________________________________________________________________________

_________________________________________________________________________________

time: [20:05] [09-01-26]
agent: [codex] [gpt-5] [shipstream_source_projection]
worktree: [fix/shipstream-source-projection-20260901] /private/tmp/content-lab-source-vault.hRWhhH
type: [review]: Source-manifest authority and availability hardening
area: [backend]: Dossier source catalog and recut execution

Hardened the projection after independent review. Current exact-page manifests
whose Notion id lives in source authority remain compatible, manifest format
must match the Content Lab format selected by Master Pages, chunked responses
stop at the byte ceiling, transient transport failure is distinct from missing
or invalid source, and async job execution moves source resolution off the
event loop. Recipe validation reuses the already-resolved library instead of
fetching it twice. Manifest-backed version-drift coverage now exercises the
catalog-to-executor path. Focused verification: 107 passed. No deploy,
generation, bucket write, scheduler, phone, slot, lease, or post action.
_________________________________________________________________________________

time: [20:16] [09-01-26]
agent: [codex] [gpt-5] [review_sweep]
worktree: [codex/review-notion-page-id-20260901]
type: [bug report]: Missing exact Notion authority on ShipStream source manifests
area: [review]: Content Lab source projection

Addressed the Codex finding on PR #93. Source projection now refuses a missing
or blank Master Pages Notion page id before comparing any manifest fields, so
two omitted values cannot masquerade as an exact page binding. The focused
test covers null, empty, and whitespace-only authority. No generation, bucket
write, scheduler, slot, lease, device, phone, or post action.
_________________________________________________________________________________

_________________________________________________________________________________

time: [20:48] [01-09-26]
agent: [codex] [gpt-5] [shipstream_approved_cut_projection]
worktree: [fix/shipstream-approved-cut-projection-20260901] /private/tmp/content-lab-approved-cuts.lyAYF1
type: [bug report]: Dossier falsely reports existing ShipStream cuts as missing
area: [backend]: ShipStream source manifest and Dossier ingredient catalog

Added a separate typed projection for page-scoped approved derivative clips in
the same ShipStream manifest already used for source resolution. Dossier now
receives each exact output SHA and R2 key with its parent source, cut window,
speed, media facts, and review record while keeping source masters as the only
recut authority. The live recovered manifests parse as 17 parents plus 18 cuts
for Love Late Night Walks and 12 parents plus 18 cuts for Things I Left Unsaid.
Focused Dossier, source-manifest, registry, recipe, generation, and source-
execution verification: 137 passed. No generation, bucket write, scheduler,
device, phone, slot, lease, or post action.
_________________________________________________________________________________

_________________________________________________________________________________

time: [21:09] [01-09-26]
agent: [codex] [gpt-5] [page_source_link_intake]
worktree: [feat/page-source-link-intake-20260901] /private/tmp/content-lab-source-link-intake
type: [feature-request]: Page-scoped source-link intake
area: [backend]: Control-plane source artifacts and Clipper downloader

Added an authenticated, idempotent source-import job for one exact current
Master Pages page and sourced-video format. Content Lab reuses the Clipper URL
downloader under public-HTTPS, time, and byte ceilings, records the exact
download hash and probed media, then center-crops/scales to muted H.264/yuv420p
1080x1920 at 30fps before exposing the normalized hash-bound bytes through the
existing job/status/artifact contract. The route does not write ShipStream,
admit content, generate media, or mutate any scheduler, device, slot, lease, or
post state. Focused verification: 48 passed.
_________________________________________________________________________________

_________________________________________________________________________________

time: [21:29] [01-09-26]
agent: [codex] [gpt-5] [source_link_intake_hardening]
worktree: [feat/page-source-link-intake-20260901] /private/tmp/content-lab-source-link-intake
type: [bug report]: Public source-link intake deployment gate
area: [backend]: Content Lab source download, normalization, and artifact transport

Hardened the page-scoped source-link API before public rollout. Intake now
requires a server-owned exact/subdomain host allowlist, canonical permanent
URLs without credential query parameters, a complete commissioned format,
bounded per-page/global admission, TLS-verified owned yt-dlp process groups,
workspace/disk/duration/output ceilings, failure cleanup, and configured-origin
artifact URLs. An exact repeat after `source_import_runtime_restarted` safely
requeues the same durable job; other failures stay terminal. Normalized and
original byte/hash/media lineage remains exact and the source artifact schema
is unchanged. Verification: 114 control-plane, format-contract, and downloader
tests passed; compileall and diff checks passed. The repository-wide suite still
stops during collection because the pre-existing `tests/test_cards_no_shell.py`
cannot import `factory.formats`. No deploy, storage write, generation,
scheduler, phone, slot, lease, or post action.
_________________________________________________________________________________

_________________________________________________________________________________

time: [21:36] [01-09-26]
agent: [codex] [gpt-5] [source_link_intake_hardening]
worktree: [feat/page-source-link-intake-20260901] /private/tmp/content-lab-source-link-intake
type: [bug report]: Recursive source-import workspace accounting
area: [backend]: Content Lab source downloader resource ceiling

Changed the source-import workspace meter to count every nested regular file,
including downloader fragment directories, while ignoring symlinks. Added a
regression proving a nested fragment overflow cancels the active downloader and
removes the complete partial workspace. Focused source-import verification: 30
passed; compileall and diff checks passed. No deploy, storage write, generation,
scheduler, phone, slot, lease, or post action.
_________________________________________________________________________________

_________________________________________________________________________________

time: [21:41] [01-09-26]
agent: [codex] [gpt-5] [source_link_intake_hardening]
worktree: [fix/source-import-artifact-origin-20260901] /private/tmp/content-lab-source-link-intake
type: [bug report]: Separate Content Lab artifact and Control Plane origins
area: [backend]: Source-import artifact transport

Separated the pinned public origin used for Content Lab's tokenized job
artifacts from the existing Control Plane origin used to retrieve authoritative
page-vault media. Source imports now require `CONTENT_LAB_PUBLIC_ORIGIN`, while
`CONTENT_LAB_CONTROL_PLANE_ORIGIN` retains its original responsibility. Focused
source-import, source-execution, and downloader verification: 45 passed;
compileall and diff checks passed. No storage write, generation, scheduler,
phone, slot, lease, or post action.
_________________________________________________________________________________

_________________________________________________________________________________

time: [22:27] [09-01-26]
agent: [codex] [gpt-5] [review_sweep]
worktree: [codex/review-notion-page-id-20260901]
type: [review]: Rebase onto approved-cut projection
area: [backend]: ShipStream manifest authority contracts

Rebased the Notion page-identity fix onto current main while preserving the
newer approved-cut projection, page-source intake, and artifact-origin
contracts plus every append-only ledger entry. The source-master authority
check remains separate from the approved derivative catalog. No generation,
bucket write, scheduler, slot, lease, device, phone, deployment, or post action.
_________________________________________________________________________________
time: [16:19] [02-09-26]
agent: [codex desktop] [gpt-5.6-sol]
worktree: [fix/roster-completeness-proof-20260902] /private/tmp/content-lab-roster.L7umT8
type: [bug report]: Bind roster refresh completeness to the canonical projection
area: [backend]: Master Pages roster machine contract

The refresh route now reports the exact bounded canonical projection count,
legacy short snapshot version, full SHA-256 projection hash, and a server-owned
completeness flag from the same projection returned by the roster snapshot.
Raw Notion row count remains diagnostic and no longer stands in for canonical
page count. Errors or projection overflow force completeness false; a later
consumer read must match the count, version, and full hash before any
destructive alias cleanup is eligible. The response remains credential-free.

Focused roster verification passed 15 tests. The complete control-plane,
Notion, and roster regression set passed 133 tests after the full-hash
hardening. The repository-wide suite remains
stopped at collection by the pre-existing missing `factory.formats` package in
`tests/test_cards_no_shell.py`. Independent P1/P2 review is clean. No
generation, storage, scheduler, device, phone, slot, lease, or post mutation
occurred.
_________________________________________________________________________________

_________________________________________________________________________________

time: [03:09] [09-03-26]
agent: [codex desktop] [gpt-5.6-sol]
worktree: [codex/commission-pov-scenic-source] /private/tmp/content-lab-scenic.so3ESQ
type: [bug report]: Commission the existing POV Scenic source libraries
area: [backend]: Content Lab page-bound source execution

Changed POV Scenic from an undefined blocker to the existing commissioned
source recut executor. Each page remains bound to its own Master Pages identity
and ShipStream source library, with unique 6-8 second cut windows, exact source
lineage, 9:16 output, text scan, and no cross-page or AI fallback. Added a
positive execution regression for a page-owned Scenic library and retained the
separate AI resolver boundary. Focused Content Lab verification passed 75 tests;
the expanded control-plane suite was also run before release. No storage,
scheduler, device, phone, slot, lease, or post mutation occurred.
_________________________________________________________________________________

_________________________________________________________________________________

time: [21:05] [06-09-26]
agent: [codex desktop] [gpt-5]
worktree: [fix/source-capacity-aware-capabilities-20260906]
type: [bug report]: Bound source refill plans to reservable windows
area: [backend]: Content Lab sourced-video capability contract

Sourced-video capabilities now advertise only the unique immutable-master
windows that durable queued, running, and completed jobs have not reserved.
An exhausted library disappears from capabilities, while job creation remains
exact and all-or-nothing. This prevents Control Plane from requesting a batch
larger than remaining source inventory and losing the entire refill instead of
using the safe remainder. Added focused coverage for declining capacity and
complete exhaustion. The expanded Content Lab Control Plane suite passed 88
tests. No generation, storage, scheduler, device, phone, slot, lease, or post
mutation occurred.
_________________________________________________________________________________

_________________________________________________________________________________

time: [09:21pm] [06-09-26]
agent: [codex desktop] [gpt-5]
worktree: [fix/zero-capacity-contract-20260906]
type: [bug report]: Preserve exhausted source recipe identity
area: [backend]: Content Lab capability contract

Exhausted page-bound source recipes now remain visible to Control Plane with
`maxQuantity: 0`. This preserves exact recipe identity while allowing the
deployed consumer to classify source-library exhaustion separately from a
missing recipe and direct the operator to add a page source master. Job
creation remains exact and still rejects any quantity above current reservable
capacity. No generation, storage, scheduler, device, phone, slot, lease, or
post mutation occurred.
_________________________________________________________________________________
_________________________________________________________________________________

time: [01:21P] [11-09-26]
agent: [codex desktop] [gpt-6]
worktree: [caption-stroke-fix at origin/main]
type: [bug report]: Restore caption outline thickness
area: [backend]: Prepared-post caption rendering

The final-size Pillow renderer incorrectly scaled a 4 px preview stroke to 10 px,
which merged letters and adjacent lines into heavy black blocks. Prepared-post
caption rendering now uses the established 3 px final-resolution outline, and
the caption contract test pins that value. Fifteen focused caption-render tests
passed before deployment.
_________________________________________________________________________________
_________________________________________________________________________________

time: [07:05 am] [11-09-26]
agent: [codex desktop] [gpt-6]
worktree: [fix/reuse-source-windows-after-recipe-change-20260911]
type: [bug report]
area: [backend]

Completed source-DNA jobs reserved raw page-bound cut windows across every later
recipe revision, permanently exhausting finite masters even when a newly locked
recipe required different video treatment and new provenance. Completed outputs
now reserve windows only for the exact recipe-spec hash that produced them;
queued and running jobs remain exclusive across revisions, failed jobs still
release their windows, and page/library/hash isolation remains unchanged. The
source execution, dossier, generation, and format contract suites passed 56
checks. Local Docker release verification was unavailable because the Docker
daemon was not running; the Railway remote image build remains the release gate.
_________________________________________________________________________________
_________________________________________________________________________________

time: [07:16 am] [11-09-26]
agent: [codex desktop] [gpt-6]
worktree: [main]
type: [bug report]
area: [backend]

Merged PR #108 as 830c530. Railway served the changed recipe-scoped capacity
behavior: Missed Exit's current dossier recipe advertised ten windows while its
completed older recipe remained at zero. Two authenticated control-plane refill
jobs then produced and admitted ten page-bound assets; macOS Vision accepted
eight and rejected two. The scheduler materialized all five required Missed Exit
slots for September 11, and the page disappeared from the materializer blocker
set. Dashboard Confessions and Hopecore remain capacity-exhausted under their
exact current recipes and require separate source repair.
_________________________________________________________________________________
_________________________________________________________________________________

time: [07:43 am] [11-09-26]
agent: [codex desktop] [gpt-6]
worktree: [fix/release-stale-source-job-windows-20260911]
type: [bug report]
area: [backend]

Sourced-video capability calculation now applies the existing runtime-restart
fence before counting reserved source windows. Queued or running async jobs from
a dead process become failed with their bounded restart reason, releasing only
their unrendered windows; current-runtime work and completed outputs remain
unchanged. This prevents abandoned jobs from advertising permanent zero capacity.
The source execution, dossier, generation, and recipe suites passed 65 checks.
_________________________________________________________________________________

_________________________________________________________________________________

time: [6:28pm] [09-11-26]
agent: [Codex desktop] [GPT-6]
worktree: [fix/reopen-exhausted-source-jobs-20260911]
type: [bug report]
area: [backend]

A repaired Control Plane source route could not revive 106 post-render jobs
because Content Lab retained the terminal slot/hash job at three attempts even
when the caller supplied a fresh idempotency key. An identical exhausted
source_response_rejected job now reopens only for a new authenticated key; a
replay of that recovery key only observes the current job. The focused durable
post-render suite passed 32 checks.
_________________________________________________________________________________
_________________________________________________________________________________

time: [6:37pm] [09-11-26]
agent: [Codex desktop] [GPT-6]
worktree: [fix/accept-wan-near-vertical-20260911]
type: [bug report]
area: [backend]

Wan I2V can return 704x1280 for a requested vertical clip. The prepared-post
gate treated that provider-native sizing as regeneration_required even though a
small center crop makes exact 9:16 delivery without stretching. The renderer now
accepts upright square-pixel inputs within three percent of 9:16, center-crops
only the excess edge, and still emits verified 1080x1920 output. The prepared
render and durable job suites passed 68 checks, including an actual 704x1280 MP4.
_________________________________________________________________________________

_________________________________________________________________________________
time: [11:39pm] [09-11-26]
agent: [Codex desktop] [GPT-6]
worktree: [fix/ffmpeg-source-refill-capacity-20260912]
type: [bug report]
area: [backend]

A burst of scheduler refill jobs started independent 1080x1920 libx264 processes in Content Lab and six were killed during encoder initialization. Serialized services.ffmpeg.run_color_correct through one process-local permit so asynchronous jobs wait instead of exhausting the production container. Added a concurrency regression; the focused FFmpeg suite passed 47/47.
_________________________________________________________________________________
_________________________________________________________________________________
time: [12:09am] [09-12-26]
agent: [codex desktop] [gpt-6]
worktree: [fix/source-treatment-artifact-receipts-20260912]
type: [bug report]
area: [backend]

Content Lab generated and sourced clips with the requested video treatment but omitted the producer treatment receipt from the artifact contract, so Control Plane excluded paid clips before scheduling. Wired source-treatment receipts into generated, sourced-video, slideshow, and inherited truck-recovery manifests. The artifact serializer can recover completed jobs only from persisted applied speed/crop plus the exact registered recipe hash. Focused generation, sourced-video, and receipt tests passed (56).
_________________________________________________________________________________
_________________________________________________________________________________
time: [12:11am] [09-12-26]
agent: [codex desktop] [gpt-6]
worktree: [fix/source-treatment-artifact-receipts-20260912]
type: [bug report]
area: [backend]

Correction to the preceding entry: this change wires receipts for generated, sourced-video, and slideshow outputs. It leaves truck-master recovery unchanged because that path must preserve its parent producer receipt rather than restate the current job recipe hash. Focused tests remain 56 passing.
_________________________________________________________________________________

## 2026-09-12 — Fleet visual admission

worktree: /Users/ecfromthedc/dev/wt/lab-fleet-vision

Added authenticated exact-job/page/SHA/byte-bound visual decisions, native every-frame OCR and GLM-4.6v-flash evidence before ready-clip admission. Decisions persist in job truth. Decoder/OCR/model/coverage failures remain unavailable. Docker installs Tesseract. Tests include real 1/30-second text and endpoint authentication/identity/persistence. Full deployment and live fleet acceptance remain integration-owned.

Source planning now skips original timestamps below 60 seconds and consumes the Worker's bounded global source-window exclusions before rendering. Native 1080x1920 throughput: 7s/210 frames in 228.38s with fixture model; 9s/270 frames completed OCR in 211.53s total with unavailable live model evidence. Flash API independently returned 429/provider 1305 overload. Decisions remain unavailable and paid jobs remain resumable; this is not a live-clean claim.

Final focused suite: 77 passing across visual admission, packaged imports, recipe/generation and source execution. Peer review repaired stale wrong-page cached decisions with full identity checks in the sweep and a recovery regression.

Follow-up review: capabilities expose current-recipe canonical source identities before the Worker exclusion limit. Multi-crop provider calls now require complete commissioned groups; the artifact endpoint preserves boundary groups for non-multiple quantities. Malformed candidate sets fail before artifact processing.

Expanded verification passes 105 tests including actual generated-job malformed crop-set regressions and source-identity capability checks. Candidate indices are normalized into order before whole-group transport.

## 2026-09-13 — Vision fallback transport honesty

worktree: /Users/ecfromthedc/dev/wt/lab-fleet-vision

Fixed the Lab GLM-to-Ollama vision ladder after adversarial review: httpx transport failures now trigger the fallback, and dual transport failure returns `vision_unavailable_all_providers` while naming the Ollama model that actually failed. Primary malformed or oversized responses now trigger the fallback as documented; if both legs fail, the decision remains unavailable. Added behavioral coverage for primary transport fallback, dual transport failure, and oversized-body fallback. Focused visual-admission suite: 22 passed, 1 existing warning.

## 2026-09-14 — Hosted vision fallback credential boundary

worktree: /Users/ecfromthedc/dev/wt/lab-fleet-vision

Added `CONTENT_LAB_VISION_FALLBACK_API_KEY` as an optional fallback-only credential. The primary Z.AI key is never forwarded to the fallback host; unset fallback credentials produce no Authorization header. Corrected deployment truth: production is Railway at `https://risingtides-content-lab-production.up.railway.app`, so the configured fallback endpoint must be reachable from the Railway container.

## 2026-09-14 — Configurable primary vision endpoint

worktree: /Users/ecfromthedc/dev/wt/lab-fleet-vision

Added the optional `CONTENT_LAB_VISION_URL` override, restricted to the server-owned `api.z.ai` and `open.bigmodel.cn` chat-completions URLs. The selected URL host is recorded in the decision model block. HTTP 429/provider-1305 primary responses remain unavailable and trigger the existing fallback ladder; unallowlisted endpoints fail closed. No API key values are read or logged.

## 2026-09-14 — OpenAI-compatible vision fallback

worktree: /Users/ecfromthedc/dev/wt/lab-fleet-vision

Added the allow-listed `gpt-4o-mini` fallback on OpenAI's compatible chat-completions endpoint. Fallback requests retain image data-URL parts, omit provider-specific thinking controls, use the fallback-only credential, and record `name`, `provider`, and fallback status in every decision. Added request-shape and provider attribution coverage.

## 2026-09-14 — Remove Lab posting obstacles without bypassing evidence

worktree: /Users/ecfromthedc/dev/wt/lab-fleet-vision

Capabilities now expose the commissioned format route implied by a page's current Master Pages niche/engine before its first registered Dossier publication, while registered versions remain authoritative. Transient visual-admission/provider/runtime failures now persist as retryable `scan_pending` decisions; positive text and artifact identity refusals remain unchanged. Added coverage for bootstrap capabilities and retry behavior.
_________________________________________________________________________________

time: [03:46pm] [16-09-26]
agent: [codex desktop] [gpt-6]
worktree: [fix/dossier-capacity-20260916] /private/tmp/content-lab-caption-capacity-20260916
type: [bug report]: Restore sourced-video refill after dossier revisions
area: [backend]: Content Lab capability and source-window authority

Completed sourced-video jobs now reserve windows only for the exact locked
recipe that produced them, while active jobs still reserve windows across
revisions. Sourced capabilities also return their immutable source identities
so Control Plane can calculate cross-page exclusions before job creation. The
focused source, dossier, and source-library suite passed 53 tests.
_________________________________________________________________________________
_________________________________________________________________________________

time: [04:11pm] [16-09-26]
agent: [codex desktop] [gpt-6]
worktree: [fix/source-window-master-binding-20260916] /private/tmp/content-lab-caption-capacity-20260916
type: [bug report]: Bind shared-library exclusions to one master clip
area: [backend]: Content Lab source cut planning

Source-window exclusions now accept an exact master SHA so separate clips that
share one library URL do not suppress each other's timelines. Legacy exclusions
without a master SHA stay broad. The focused source and dossier suites passed
69 tests.
_________________________________________________________________________________
_________________________________________________________________________________

time:      [05:10pm] [09-16-26]
agent:     [codex desktop] [gpt-6]
worktree:  [fix/source-import-active-deadline-20260916]
type:      [bug report]
area:      [backend]

Content Lab status now retires a page-source import that remains active beyond
its 20-minute bounded download and normalization runtime, using the existing
idempotent runtime-restart path. This prevents a dead running job from holding
the page's only dossier import slot and the two-job global capacity indefinitely.
The exact source-import suite passes 12 tests and the production-image import
suite passes 2 tests. A local Docker build could not start because Docker Desktop
was not running; the repository's packaged-app import checks passed.
_________________________________________________________________________________
_________________________________________________________________________________

time:      [05:26pm] [09-16-26]
agent:     [codex desktop] [gpt-6]
worktree:  [fix/source-import-restart-clock-20260916]
type:      [bug report]
area:      [backend]

Corrected the page-source import deadline to measure from restartedAt when an
old durable job is resumed. The first live rollout exposed that createdAt stays
immutable across a restart; using it as the active-runtime clock immediately
expired the resumed job on every status poll. The regression now proves an
expired job is retired once, restarts under the same idempotency key, and then
remains queued inside its fresh runtime window. All 12 source-import tests pass.
_________________________________________________________________________________
_________________________________________________________________________________

time:      [05:36pm] [09-16-26]
agent:     [codex desktop] [gpt-6]
worktree:  [fix/source-import-exact-copy-20260916]
type:      [bug report]
area:      [backend]

Page source intake now retains an input byte-for-byte when it already satisfies
the refillable master contract: 1080x1920 H.264/yuv420p at 30 fps with no audio.
The live Healing and Soul inputs both have exactly those facts, so re-encoding
them consumed minutes without changing their deliverable shape. Nonconforming
inputs still use the bounded normalization path and the final contract check.
The exact-copy regression plus all 12 source-import route tests pass, and both
production-image import checks pass.
_________________________________________________________________________________

_________________________________________________________________________________

time:      [05:51pm] [09-16-26]
agent:     [codex desktop] [gpt-6]
worktree:  [fix/source-import-public-no-auth-20260916]
type:      [bug report]
area:      [backend]

Page source intake now bypasses every shared platform and browser cookie store.
This lane already accepts only validated public, permanent URLs, so loading a
stale or oversized TikTok cookie jar added latency without adding access. The
regression proves source-import yt-dlp calls use verified TLS, one owned process
group, and no cookie flags. All 9 downloader diagnostics and all 12 page-source
import route tests pass. The broader local media-service suite could not run its
2.5 GB free-space preflight because this Mac had under 400 MB free.
_________________________________________________________________________________

_________________________________________________________________________________

time:      [06:06pm] [09-16-26]
agent:     [codex desktop] [gpt-6]
worktree:  [fix/accept-imported-source-authority-20260916]
type:      [bug report]
area:      [backend]

Content Lab now projects ShipStream `content_lab_page_source_import` masters as
exact page-bound source libraries when the authority repeats the active Control
Plane page id, page handle, Notion page id, and replacement eligibility. This
aligns the Dossier reader with the source-registration producer while rejecting
a different page id. The source-manifest and Dossier ingredient suites pass 36
tests.
_________________________________________________________________________________
_________________________________________________________________________________

time:      [06:27pm] [09-16-26]
agent:     [codex desktop] [gpt-6]
worktree:  [fix/accept-imported-source-authority-20260916] /private/tmp/content-lab-caption-capacity-20260916
type:      [bug report]: Restore capacity for short imported page masters
area:      [backend]: Content Lab source cut planning

Exact page-bound ShipStream masters now begin at their first immutable frame instead of receiving the raw-source 60-second skip a second time. Deterministic cut duration selection uses only durations that fit the remaining master bytes, so a valid 7.5-second imported master advertises and executes one cut instead of zero. Raw original-source libraries retain the 60-second minimum. The source execution, source library, and dossier execution suites pass 76 tests.
_________________________________________________________________________________

_________________________________________________________________________________

time:      [10:21] [09-18-26]
agent:     [codex desktop] [gpt-5]
worktree:  [fix/visual-replicate-fallback-20260918] /tmp/content-lab-live.VMR5lI/repo
type:      [bug report]: Unblock fail-closed visual admission for automatic source recuts
area:      [backend]: Content Lab visual admission and bucket replenishment

Live Control Plane and Content Lab evidence showed that automatic sourced-video
replenishment is producing new six-second outputs from the same approved page
masters with distinct output hashes. Those completed recuts remained outside
ready buckets because Z.ai was rate-limited and the configured OpenAI fallback
had exhausted quota. Visual admission now uses the already-configured Replicate
token as a third, fixed-host fallback through the official
google/gemini-2.5-flash model. It sends every sampled frame in bounded batches
of at most ten, validates strict JSON verdicts, polls only fixed Replicate
prediction URLs, and still fails closed on missing, invalid, incomplete, or
uncertain evidence. Existing two-provider error attribution is unchanged when
Replicate is not configured. Visual admission, sourced-video execution, and
production-image import verification pass 96 tests.
_________________________________________________________________________________

_________________________________________________________________________________

time:      [10:43] [09-18-26]
agent:     [codex desktop] [gpt-5]
worktree:  [fix/serialize-visual-sweeps-20260918] /tmp/content-lab-live.VMR5lI/repo
type:      [bug report]: Serialize automatic visual-admission sweeps
area:      [backend]: Content Lab admission throughput

The first live autonomous poll after the Replicate fallback deployed proved a
second blocker: Control Plane concurrently requested several completed jobs,
while Content Lab allowed only one scanner. The winning sweep ran and the rest
persisted `scan_pending` with `scanner_busy_retry`, including Soul's new
same-master six-second recut. Authenticated whole-job sweeps now enter a single
process-wide executor. They remain page and byte bound, execute one at a time,
do not duplicate while queued in the current runtime, and become eligible for
resubmission immediately after a process restart. Visual admission,
sourced-video execution, and production-image import verification pass 97
tests, including an overlap regression that proves peak scanner concurrency is
one.
_________________________________________________________________________________

_________________________________________________________________________________

time:      [10:59] [09-18-26]
agent:     [codex desktop] [gpt-5]
worktree:  [fix/replicate-verdict-contract-20260918] /tmp/content-lab-live.VMR5lI/repo
type:      [bug report]: Require complete Replicate visual verdicts
area:      [backend]: Content Lab visual admission

The first serialized live sweep reached Replicate but its response stopped in
the middle of the reason string under the old pseudo-JSON union prompt. Strict
parsing correctly refused that evidence. A live bounded probe established that
the same official model returns complete JSON when given a natural-language
two-field schema, a reason limit, and a 1024-token ceiling. The fixed prompt
retains strict verdict parsing and complete sampled-frame coverage. A transient
pending verdict now stops the rest of that job's sweep so provider trouble does
not spend calls or hold the serialized scanner ahead of other pages. Visual
admission, sourced-video execution, and production-image import verification
pass 98 tests.
_________________________________________________________________________________

_________________________________________________________________________________

time:      [11:35] [09-18-26]
agent:     [codex desktop] [gpt-5]
worktree:  [fix/fair-visual-sweep-queue-20260918] /tmp/content-lab-live.VMR5lI/repo
type:      [bug report]: Make visual-admission queue fair across pages
area:      [backend]: Content Lab admission throughput

Live inspection after serialized scanning showed fourteen active whole-job
sweeps. Ten-output jobs could hold the only scanner for minutes while a
one-output sourced recut waited behind the entire batch. A sweep executor turn
now scans one nonfinal artifact. A final decision requeues any remaining work
at the tail under the same runtime-bound sweep id; a transient pending decision
stops until the next authenticated poll. This preserves one scanner and exact
full-frame QA while giving small depleted pages a turn between large batches.
Visual admission, sourced-video execution, and production-image import
verification pass 99 tests, including one-artifact tail-requeue and peak-one
concurrency regressions.
_________________________________________________________________________________

_________________________________________________________________________________

time:      [6:56pm] [09-22-26]
agent:     [codex desktop] [gpt-5]
worktree:  [codex/dossier-syzygy-timeout] /tmp/content-lab-probe.Wlgd6c
type:      [bug report]: Restore fleet-wide Dossier loading
area:      [backend]: Content Lab Dossier ingredient catalog

Live Control Plane probes showed every tested Dossier timing out on the shared
ingredient catalog while fonts, captions, and ShipStream manifests remained
available. The catalog queried both live Syzygy slideshow libraries for every
page, including unrelated AI and sourced-video pages, and each query could hold
15 seconds behind the Control Plane's five-second request budget. The catalog
now reads Syzygy only for the page's exact Master Pages slideshow niche and
engine, and bounds that one relevant read to two seconds. Verification: 15
Dossier ingredient tests and 88 recipe, generation, source, and slideshow
execution tests passed. No production deployment or service mutation occurred.
_________________________________________________________________________________

_________________________________________________________________________________
time: [05:09 EDT] [24-09-26]
agent: [Codex desktop] [gpt-6-astra]
worktree: [codex/page-scoped-recipe-reads] [/tmp/rt-lab-registry.WCseqY]
type: [bug report] [refactor]: Shared Content Lab capability-read congestion
area: [backend] [testing]

Railway live stack sampling found all 40 AnyIO request workers inside capability reads, predominantly reopening all 402 immutable recipe publications. The last 300 upstream requests to capabilities, Dossier ingredients and format contracts timed out at about three seconds; a container-local authenticated registry read also timed out while health answered. The volume has 143 GiB free, so this is not disk exhaustion. Recipe listing now coalesces cold reads and reuses each unchanged file only after checking its device/inode/size/mtime/ctime; additions, removals, corruption and edits remain immediately visible, and selected records are copied before returning to callers. Exact page/Notion identity and ambiguous-alias checks are unchanged. All 166 targeted recipe, Dossier, generation, source, format and production-image-import tests passed. A separate read-only process on the production volume returned identical results for 16 concurrent page registry probes, improving 2.787s to 0.405s. No production source, settings, content, or posting authority was changed during this test. Root AGENTS records cache freshness/copy ownership; no child boundary changed. Separately, Replicate rejected Dallas and Rhett refills for insufficient credit; no purchase or provider substitution was made. Release and authenticated post-deploy proof follow separately.


_________________________________________________________________________________
time: [05:20 EDT] [24-09-26]
agent: [Codex desktop] [gpt-6-astra]
worktree: [codex/coalesce-capability-job-reads] [/tmp/rt-lab-registry.WCseqY]
type: [bug report] [refactor]: Capability job-history decode herd
area: [backend] [testing]

PR #150 merged as 11ddc57; branch deleted; Railway deployment 336ad350-c7cf-4a0e-9c3a-3f8600f043a5 and Docker app-import succeeded. Authenticated format registry and Healing/Chase catalogs initially returned 200 in 79/262/189ms; both live Dossiers reopened. Sustained verification caught renewed timeouts on the next capability burst, so that release is not full outage resolution. Live stack sampling found concurrent capability calls still decoding the entire 28 MB jobs store while recipe readers waited. Capability planning now shares a file-identity-checked read-only history snapshot; transaction writers still use fresh mutable loads and existing locks. All 171 focused tests pass, including immediate progress updates, same-size replacement with retained mtime, corrupt/missing history, and 120 concurrent reads decoding once. A separate read-only production-volume benchmark produced identical complete capability responses, improving 16 calls from 8.999s to 1.893s. Root AGENTS records read-only ownership; no child boundaries changed. No paid work, provider substitution, account changes or phone action performed. Follow-up live burst verification remains required.


_________________________________________________________________________________
time: [09:52am] [24-09-26]
agent: [Codex desktop] [gpt-6-astra]
worktree: [codex/silhouette-static-still-20260924] [/Users/smathdaddy-macbook/content-posting-lab-silhouette-still]
type: [feature-request] [refactor]: Replace silhouette I2V with a static generated photo
area: [backend] [research] [testing]

Replicate model research selected official Black Forest Labs FLUX.2 Pro for the
silhouette format's portrait-native photorealistic stills. The prompt family now
produces exactly two adult lovers embracing beside one complete pickup in a field,
keeps the upper 45 percent as clean caption sky, and rejects anatomy, vehicle,
count, text, and geometry failures. Content Lab retains the exact generated JPG
and byte hash, then holds it without pan, zoom, interpolation, or subject motion
in a seven-second 1080x1920 MP4 so downstream captions, sounds, QA, and posting
remain unchanged. The WAN I2V provider, motion prompt, and anchor pool are removed
from this format. The focused provider, contract, Dossier, and ffmpeg suites pass
86 tests. A broader run reached 1,535 passes and 23 skips before the machine filled
its temporary disk; its two genuine failures are pre-existing Agentic Broadcast
Network card-background promotion tests, unrelated to the files changed here.
No production deployment or paid Replicate generation was performed; no local
Replicate credential is configured.
_________________________________________________________________________________
_________________________________________________________________________________
time: [17:26 EDT] [24-09-26]
agent: [Codex desktop] [gpt-6-astra]
worktree: [feat/source-start-floor-20260924] [/Users/ecfromthedc/dev/wt/source-master-loop]
type: [feature]: Durable per-page earliest source timestamp
area: [backend] [source recut planning]

Sourced-video recipes may now carry an optional `sourceStartMs` scalar in the
existing production-controls map. The recut planner combines that page choice
with the established raw-library/page-master minimum, so every refill skips the
same unusable lead-in while absent controls preserve current behavior. The
control is bounded to the supported two-hour master duration and invalid values
make the recipe unexecutable. This deliberately leaves the shared executor
catalog bytes unchanged, avoiding a fleet-wide catalog-version invalidation.
The focused source-execution suite passes: 46 tests.

_________________________________________________________________________________
time: [08:12 EDT] [25-09-26]
agent: [Claude Code] [claude-opus-5-5]
worktree: [fix/ai-gen-transient-retry] [/Users/ecfromthedc/dev/wt/lab-gen-retry]
type: [bug report]: AI refill `provider_generation_failed` classified; transient Replicate faults retried
area: [backend] [providers] [testing]

All 70 `provider_generation_failed` AI refills since 2026-09-20 in Control Plane
D1 were joined to Railway provider logs (69 classified, 1 log expired). 52 were
Replicate account credit: 43 HTTP 402 insufficient credit plus 9 HTTP 429
throttles that Replicate applies while credit is under $5. The throttles are now
retried, but credit exhaustion itself needs an operator top-up/auto-reload. The other 17 were transient:
6 submission 5xx, 6 600-second prediction timeouts, 3 transport faults (two on
the poll of an already-created prediction), 1 "interrupted (code: PA)", and 1
provider-side moderation 401. There was no retry anywhere in the generation
path. Replicate generation now retries only faults that cannot create a second
paid prediction, cancels timed-out predictions, and persists a closed
`providerFailure` class in the job store without changing the status response
the Control Plane validates strictly. New tests fail on main and pass here. No
paid generation, purchase, provider substitution or deploy was performed.

_________________________________________________________________________________
time: [15:52 EDT] [26-09-25]
agent: [Claude Code] [claude-opus-5-5]
worktree: [fix/recipe-reregister-identical-bytes] [/Users/ecfromthedc/dev/wt/lab-recipe-reregister]
type: [bug report]: identical-bytes recipe re-registration no longer 409s
area: [backend] [control-plane] [testing]

A content-neutral Dossier relock of page rhett re-sent the exact recipe bytes
already registered for its tuple under a new dossier revision and idempotency
key. `register_recipe` compared the whole stored record, so those two fields
alone produced `409 recipe tuple is already registered with different bytes`
on every retry, and the Worker could only recover by forcing a new recipe
version. Byte-identical re-registration now succeeds, advances the stored
revision/key atomically and keeps the superseded pairs; replays of any known
pair are answered without a rewrite; different bytes still 409. Validation,
including exact pinned-legacy catalog binding, runs before the store as
before. The recipe test file goes from 3 failed / 18 passed on main to 21
passed; the six recipe, generation and execution test files pass: 151 tests.
No deploy was performed.

_________________________________________________________________________________
time: [18:46 EDT] [26-09-25]
agent: [Claude Code] [claude-opus-5-5]
worktree: [fix/frontend-no-default-password] [/Users/ecfromthedc/dev/wt/lab-fe-default-pw]
type: [security]: default account password removed from the bundle; intake fails closed
area: [frontend] [backend] [security] [testing]

The Pipeline intake modal printed the shared default TikTok account password
as literal text in three places, so Vite compiled it into the public JS bundle
(3 occurrences in the live production bundle). It has been in the frontend
since the Pipeline tab landed (#38, 2026-04-29). The backend copy moved to the
`DEFAULT_INTAKE_PASSWORD` env var on 2026-06-19 but kept a guessable hard-coded
fallback, and that variable is unset in production, so intakes since then
wrote the fallback to Notion while the UI still named the old literal. The
modal now refers to "the team's standard intake password"; `/mint-alias` and
`/intake` read the env var per request and return 503
`intake_password_not_configured` before minting an alias or writing Notion or
roster state when it is unset or blank. The fallback literal is gone and
`.env.example` documents the variable. `tests/test_no_shipped_default_password.py`
stores only SHA-256 digests of both retired values and fails if either appears
in backend sources, other repository text or a built `frontend/dist`. Both
values remain in git history (including the messages of 0649233 and 4e03918)
and previously served bundles; the old literal must be rotated by the
operator, and history was not rewritten. Until the operator sets
`DEFAULT_INTAKE_PASSWORD`, intake is refused. No deploy was performed.

_________________________________________________________________________________
time: [15:25 EDT] [25-09-26]
agent: [Claude Code] [claude-opus-5-5]
worktree: [fix/replenish-unique-cuts] [/Users/ecfromthedc/dev/wt/lab-unique-cuts]
type: [bug report]: sourced replenish re-cut the same time frames after every recipe revision
area: [backend] [testing]

Sourced-video cut planning walked one fixed 9-second grid (+3 s/+6 s phases,
then a 6-second grid) from the page floor, with each slot's length a pure hash
of library and master. Completed cuts reserved their positions only for the
exact recipe version that made them, so every dossier republish re-cut the same
time frames from the first slot; and a grid id (`sha:start`) and a 6-second id
(`sha:start:6000`) could name the same time frame, so one version could cut it
twice. Control Plane D1 (read-only, 2026-09-25) holds page masters whose
identical original windows were cut 3-5 times, e.g. ourbriefhourstogether
0-6 s four times across three recipe versions (twice within one) and 18-26 s
four times across four. The planner now enumerates every whole-second start at every allowed
length, excludes every time frame already cut from the same master under any
recipe or library version, prefers the least-overlapping fresh footage, and
orders ties by a per-job seed recorded as `cutPlanSeed`. Exhaustion answers 409
`master_windows_exhausted`. Output-SHA duplicate checks in Control Plane are
unchanged. Separately, the `duplicates` counts on Worker source_replenish rows
are mostly the Worker's own multi-pass continuation re-counting clips the same
Lab job admitted in an earlier pass (admitted + duplicates equals that job's
asset count on every row checked); that accounting is Worker-side and not

_________________________________________________________________________________
time: [18:00 EDT] [26-09-25]
agent: [Claude Code] [claude-opus-5-5]
worktree: [fix/roster-routes-auth] [/Users/ecfromthedc/dev/wt/lab-roster-auth]
type: [security]: /api/roster no longer serialises account credentials
area: [backend] [security] [testing]

Production does not set APP_API_KEY, so the /api key middleware is off and
every /api/roster route answers the public internet. GET /api/roster/, GET
/api/roster/project/{name}, PUT /api/roster/{id} and POST
/api/roster/sync-notion and /sync returned full roster rows, including the
Notion signup email and password, forwarding address and Cloudflare email
alias/rule/destination. Every roster row now leaves through an allowlist
(`services/roster_public.py`) and every roster router JSON body through a
credential-key scrub; the credentials stay in the roster cache for the
server-side code that uses them. DELETE /api/roster/{id}, which no UI calls,
now requires CONTROL_PLANE_TOKEN or APP_API_KEY and fails closed when neither
is configured. The operator UI sends no credential, so the routes it calls
stay unauthenticated; their responses are credential-free. The UI's email
alias, signup and forward columns now read "hidden pending operator auth"
(the Create/Mint alias buttons are hidden with them, since the alias state is
unknown), and alias removal reports that it is disabled pending operator auth
instead of silently doing nothing. POST /dedup and PUT /{id} remain anonymous
pending operator auth. The key scrub normalises spellings and also removes
notes, pwd/pw/pass, passcode, recovery/backup codes, email and login keys. New HTTP tests fail on main (12 of 16) and pass here.
/api/pipeline and /api/email still serialise full roster rows and are not
changed here. No deploy was performed.

_________________________________________________________________________________
time: [19:45 EDT] [26-09-25]
agent: [Claude Code] [claude-opus-5-5]
worktree: [fix/telegram-auth] [/Users/ecfromthedc/dev/seats/LAB-TELEGRAM-AUTH]
type: [security]: /api/telegram behind the API key; /send confined to media
area: [backend] [frontend] [security] [testing]

`app.py` exempted every `/api/telegram/` route from the API-key middleware and
the Telegram router has no auth of its own, so with APP_API_KEY set anyone
could still replace or delete the bot token, repoint the staging group and
`POST /api/telegram/send` any file under the repo root to that chat. The
Railway volume is mounted at /app/projects, so that included the roster
(passwords), cookies.txt, control_plane_jobs.json and telegram_config.json.
The bot long-polls; no webhook route exists, so the prefix is no longer
exempt (only /api/health and the initData-verified /api/miniapp/ remain).
`/send` now accepts only a media file whose real path is inside a project
media dir or the legacy output dirs; `/send-batch` and `/assign-batch` refuse
a traversing batch id and skip files that resolve outside the batch. The
video router's `project` parameter is one safe directory name, and its
string-prefix containment checks (which let `videos-evil/` pass as inside
`videos/`) are real-path checks. The Distribution and Slideshow Telegram calls
now send the key through `withApiKey`. Earlier reviews report APP_API_KEY
unset in production; while it is, the middleware stays inert there, and the
`/send` confinement is what applies. Campaign Hub's sound-assignment proxies call
/api/telegram without a key and will need one if APP_API_KEY is set. New tests
fail on main (150 of 163) and pass here. No deploy was performed.
Follow-up in the same branch: `/api/burn/overlay` checked its source with a
string prefix, so project `p` (a prefix of `projects/page_roster.json`) or `c`
(`cookies.txt`) queued a copy of that file into
`projects/<p>/burned/<batch>/burned_000.mp4`, which /send and the /projects
mount then serve. It now uses the shared real-path `services.fsutil.is_within`
and takes `batchId` as one directory name. A sweep of routers/ and services/
found no other string-prefix filesystem containment. New burn tests fail on
main (10 of 13) and pass here.
Second follow-up: `/api/burn/overlay`, `/send-batch`, `/assign-batch` and the
video router still accepted service-state volume dirs as a project name
(`_post_render` holds jobs.sqlite and private renders; also
control_plane_generated/recipes), and `/send` and the recent-videos listing
did not skip `_post_render`. `sanitize_project_name` now refuses
`project_manager.is_reserved_volume_dir` names (that set plus any leading
underscore), listings skip them and `/send` uses the same predicate. New
tests: 37 of 45 fail before, 45 pass.

_________________________________________________________________________________
time: [19:50 EDT] [26-09-25]
agent: [Claude Code] [claude-opus-5-5]
worktree: [fix/pipeline-email-credential-scrub] [/Users/ecfromthedc/dev/wt/lab-pipeline-scrub]
type: [security]: /api/pipeline and /api/email no longer serialise account credentials
area: [backend] [frontend] [security] [testing]

The same unauthenticated exposure as /api/roster existed one router over:
GET /api/pipeline/stages returned every page's full roster row (signup email,
password, forwarding address, email alias/rule/destination, notes), and
/workspace, /setup, /transition and POST /api/email/auto-create returned the
full row for one page. Both routers now use the roster credential guard route
and the public row allowlist. The only credential-shaped keys still served are
the alias a mint/intake/auto-create request itself just created and the team's
verified destination inboxes, each pinned by a test. The Slack pipeline
handoff now says "see Notion" instead of carrying the password. The Pipeline
workspace, stage cards, Roster and Email tabs label the hidden fields
"hidden pending operator auth". New HTTP tests fail on main (16 of 21) and pass
here. A whole-app sweep test calls all 104 non-streaming GET routes
(anonymously and with every machine credential) against a roster seeded with
sentinel credentials; on main it catches /api/roster/, /api/roster/project,
/api/pipeline/stages and /api/pipeline/{id}/workspace, and here it passes.
Pages, miniapp/poster content and telegram routes build named safe fields.
time: [22:10 EDT] [26-09-25]
agent: [Claude Code] [claude-opus-5-5]
worktree: [fix/email-routing-lockdown] [/Users/ecfromthedc/dev/wt/lab-email-lockdown]
type: [security]: email routing routes no longer re-point page mail anonymously
area: [backend] [security] [testing]

POST /api/email/destinations, DELETE /api/email/rules/{id} and POST
/api/email/auto-create were unauthenticated in production and chained into a
forwarding takeover: add and self-verify a destination, delete a page's rule
(its id had leaked via /api/roster and /api/pipeline), recreate the same
account_name-derived alias forwarding to that destination, then receive the
page's TikTok reset mail. All three now require CONTROL_PLANE_TOKEN (Bearer or
X-API-Key, constant time) and only it: APP_API_KEY ships in the public
frontend bundle, so it is refused here. They fail closed (503) when
CONTROL_PLANE_TOKEN is unset. Destinations are normalised once (ASCII, exactly
one '@', lowercased) and that same value is validated and sent to Cloudflare. An optional
EMAIL_DESTINATION_DOMAINS allowlist refuses outside domains on add-destination
and auto-create. Auto-create refuses (409) to re-point an alias that any roster
page records with a different alias/destination unless replace=true; recreating
the identical alias -> destination pair still works. The Distribution tab's
add-destination, create-alias and remove-alias buttons send no credential and
now fail until operator auth exists; GET status/destinations stay open.
Pipeline mint-alias/intake call the CF service directly and are unchanged.
No deploy was performed.

_________________________________________________________________________________
time: [23:20 EDT] [26-09-25]
agent: [Claude Code] [claude-opus-5-5]
worktree: [fix/email-destinations-and-slack-scrub] [/Users/ecfromthedc/dev/wt/lab-email-dest-slack]
type: [security]: team inbox list and Slack handoff stop carrying addresses
area: [backend] [security] [testing]

Follow-up to #176, stacked on it for require_control_plane_auth. GET
/api/email/destinations served every Cloudflare forwarding destination (the
team's real inboxes) to anonymous callers; it now requires CONTROL_PLANE_TOKEN
and fails closed. The Distribution Email tab reads it without a credential and
shows an empty destination list; Pipeline mint-alias reads destinations
server-side and is unaffected. The Slack pipeline handoff no longer posts the
page login email, password or free-text notes (notes can hold backup codes);
those fields say "see Notion" and the Notion button remains. An anonymous
POST /api/pipeline/intake is refused with a generic 409, before any mint,
Notion or roster write, when its handle names an existing roster page (under
both the intake id and the Notion-sync id) or its notion_page_id names a roster
page that is not an unfinished step-1 placeholder; completing a placeholder
anonymously also requires that placeholder's own alias, and a placeholder
synced before step 2 (handle == email name) may still be completed. Before
this, a fresh handle plus a live page's notion_page_id renamed that Notion row,
the sync pruned the live roster page and its rule link, and /setup wrote the
caller's alias into the row's Notion email. The notion_page_id is first
reduced to one canonical Notion page id (32 lowercase hex, dashes optional);
anything else, such as a '#', '?', '/', '%', inner whitespace or non-ASCII
digits, is a 400 for every caller before any lookup or write, and that same
canonical value is used for the roster check and every Notion call. The Notion
write-back helper also refuses a non-canonical id before any request. A page
whose Notion row is absent from the roster cannot be matched by the ownership
check. CONTROL_PLANE_TOKEN holders may override the ownership check, not the
id format. The mint-alias and
auto-create 409s no longer echo the alias or a page's recorded alias. No
deploy was performed.

_________________________________________________________________________________
time: [04:56 EDT] [26-09-26]
agent: [Claude Code] [claude-opus-5-5]
worktree: [sec/lab-no-prod-defaults] [/Users/ecfromthedc/dev/wt/lab-no-prod-defaults]
type: [security]: no Lab code defaults to a production URL
area: [backend] [security] [testing]

During a review a local probe ran the sound-sync handler un-stubbed; its
hardcoded Campaign Hub default made one unauthenticated read-only GET to
production /api/campaigns (404, nothing written). CAMPAIGN_HUB_URL and the new
SHIPSTREAM_VAULT_ORIGIN are now required: unset or malformed, the Hub and
ShipStream vault code raise ConfigError before building a request, and
POST /api/telegram/sounds/sync and /api/slideshow/sounds/prepare answer 503
"Campaign Hub not configured". A ShipStream vault that is not configured reads
as "unavailable", the state an unreachable vault already produced. The
.env.example template no longer carries production origins, and a usage
docstring no longer names the Supabase project. tests/test_no_production_host_guard.py
fails on any production hostname in app Python, and on production URLs in
other tracked files outside a justified docs allowlist. A conftest audit hook
refuses and fails any test that looks up or connects to a non-loopback host. Its first
full run found two live leaks in the suite: every TestClient lifespan started
the ABN factory, which scraped HN, GitHub, Reddit and lobste.rs, and the
source-execution tests fetched page manifests from the production ShipStream
vault. Only TestClient lifespans now get an idle factory start, and those
tests answer manifest reads as an unreachable vault.
Production needs CAMPAIGN_HUB_URL and SHIPSTREAM_VAULT_ORIGIN set before this
deploys; neither was set on 2026-09-26. No deploy was performed.


_________________________________________________________________________________
time: [10:00pm] [09-26-26]
agent: [Codex desktop]
worktree: [codex/restore-boat-minimax-five-crops]
type: [bug report]
area: [backend]
Restored boat-lake to the operator-requested MiniMax/Hailuo five-way crop using six existing boat-bucket prompts verbatim. Removed the fixed Wan boat-anchor requirement through a boat-only catalog overlay; unrelated catalog/provider versions remain unchanged. Both active boat pages must adopt the advertised selection and existing usable Minimax inventory.

_________________________________________________________________________________
time: [05:14 EDT] [26-09-27]
agent: [Claude Code] [claude-sonnet-5]
worktree: [test/shipstream-pin-scope] [/Users/ecfromthedc/dev/wt/lab-shipstream-pin-scope]
type: [test]: narrow the ShipStream identity pin off the whole-catalog digest
area: [testing]

tests/test_shipstream_identity_pin.py::test_configured_origin_derives_the_pre_pr_identities
has been red on main since PR #183 (boat Minimax format-contract change,
merged at 8ad9ab3): the only values that moved were `.historical.catalogVersion`
and `.master.catalogVersion`, the digest of the ENTIRE Dossier ingredient
catalog (`catalog["catalogVersion"]`), which legitimately changes whenever
ANY format contract changes. The pin's actual job — guarding the ShipStream
identity FORMULA per #180 — is unaffected: libraryId, librarySha256,
approved-cut ids/hashes, sourceUrls, manifestUrl, and the per-selection
`selectionCatalogVersion` (what published policies store as
production.catalog_version) were all unchanged. The test no longer pins the
whole-catalog `catalogVersion` value; it still asserts that value is a
well-formed sha256 digest, and keeps pinning everything else byte-for-byte.
Mutation-proofed: still goes red on a change to the sourceUrl formula or
library-id derivation in services/shipstream_source_manifest.py; stays green
when an unrelated format's contract entry changes. Test-only change, no
production code touched, no deploy.

_________________________________________________________________________________
time: [05:24 EDT] [26-09-27]
agent: [Claude Code] [claude-sonnet-5]
worktree: [test/shipstream-pin-scope] [/Users/ecfromthedc/dev/wt/lab-shipstream-pin-scope]
type: [test]: pin ShipStream vault-origin case normalisation
area: [testing]

Follow-up to the catalogVersion-scope fix above, same PR (#186), flagged by
review: shipstream_origin() in services/shipstream_source_manifest.py
lowercases the configured host before it enters any identity, but nothing
pinned that. A new test sets SHIPSTREAM_VAULT_ORIGIN to a mixed-case variant
of the synthetic ORIGIN and asserts libraryId, librarySha256, sourceUrls,
manifestUrl and selectionCatalogVersion come out byte-identical to the
lowercase pin. Mutation-proofed: removing the `.lower()` call turns the new
test red (the mixed-case host leaks into the identities); restoring it goes
green. Test-only change, no production code touched, no deploy.

_________________________________________________________________________________
time: [04:59 EDT] [26-09-26]
agent: [Claude Code] [claude-opus-5-5]
worktree: [claude/lab-moderation-retry] [/Users/ecfromthedc/dev/seats/LAB-MODRETRY]
type: [feature-request] [supply self-healing]: Bounded varied retry of a confirmed moderation refusal
area: [backend] [testing]

A confirmed Replicate moderation refusal (E005) on a planned generation call
is now retried at most twice, each time with the next fixed deterministic
prompt rewording (`services/moderation_retry.py`), on the same engine, model
and safety settings. Retries draw on a per-page UTC-day budget
(`CONTENT_LAB_MODERATION_RETRY_DAILY_BUDGET`, default 6) counted from durable
`generationAttempts` rows; first attempts never consume it. Each retry has its
own prediction checkpoint, records its estimated cost, and a retried clip
records the sent prompt hash plus the plan's base hash and variant id, which
restart recovery accepts only from a succeeded attempt row. Credit (402),
provider auth (401/403, new `provider_auth` class) and all other classes still
fail fast with no retry; the job status contract is unchanged. New tests in
`tests/test_generation_moderation_retry.py` fail on main and pass here. No
deployment was performed.

_________________________________________________________________________________
time: [08:10 EDT] [26-09-26]
agent: [Claude Code] [claude-opus-5-5]
worktree: [claude/lab-moderation-retry] [/Users/ecfromthedc/dev/seats/LAB-MODRETRY]
type: [bug-fix] [supply self-healing]: #181 review round 2, narrower retry trigger and pinned spend guards
area: [backend] [testing]

Review defects on #181 fixed. The retry trigger is now exactly E005
(`moderation_retry.retry_blocked`): moderation-class text without E005, or with
an embedded HTTP status (a 429/5xx/402 from the provider's moderation
dependency, failed-prediction logs mentioning "safety"), stays a terminal
refusal named `moderation_not_e005_not_retried`. "Error code: 401/403" (the
auth failure observed inside the moderation check on 2026-09-25) is now
classed `provider_auth` with errorDetail `HTTP 401`, and fails fast; the
errorClass/errorDetail charsets are unchanged. Rewordings no longer add people
to people-free prompts (variant ids bumped to `family-safe.v2` and
`backlit-shapes.v2`), and the cost table is pinned to the catalog. New tests
pin the durable reservation before the paid retry, in-flight retries counting
against the page budget, and the prediction-id + "Replicate failed:" guard;
each is killed by its mutation. No deployment was performed.

_________________________________________________________________________________
time: [08:57 EDT] [26-09-26]
agent: [Claude Code] [claude-opus-5-5]
worktree: [claude/lab-moderation-retry] [/Users/ecfromthedc/dev/seats/LAB-MODRETRY]
type: [bug-fix] [supply self-healing]: #181 review round 3, negation-aware person gate and wider status guard
area: [backend] [testing]

The person-wording gate for moderation-retry rewordings matched negations, so
the scenic, ugc, boat and coffee catalog families ("no people") would have
received "fully clothed" / silhouette-adult wording on an E005 retry. A person
term now counts only when no negation (no, without, zero, not any, free of,
devoid of, never) precedes it within three words of the same clause;
"figure(s)" and "body/bodies" are no longer person terms. A test composes
every combination of every catalog family. The embedded-HTTP-status guard
that blocks a retry even with (E005) is now pinned and also matches
`Error code 429`, `{'status': 500}`, `status_code=429`, `HTTP 503` and httpx
`Server error '503 …'`; the real 09-25 E005 message is pinned as retried. By
lead decision, the moderation model's own 401/403 keeps class `provider_auth`
with errorDetail `moderation model HTTP 401`/`403`; our own token keeps
`HTTP 401`/`403`. No deployment was performed.

_________________________________________________________________________________
time: [09:32 EDT] [26-09-26]
agent: [Claude Code] [claude-opus-5-5]
worktree: [claude/lab-moderation-retry] [/Users/ecfromthedc/dev/seats/LAB-MODRETRY]
type: [bug-fix] [supply self-healing]: #181 review round 4, any 4xx/5xx number blocks an E005 retry
area: [backend] [testing]

The E005 retry no longer enumerates HTTP-status formats. Any standalone
4xx/5xx number outside a URL refuses the retry even when (E005) is present,
which also catches "429 Too Many Requests", urllib "HTTP Error 503", requests
"429 Client Error", JSON "code": 500, error_code=503 and "RateLimitError 429".
The real 09-25 E005 message carries no number and stays retried. A test pins
the clause split of the person gate ("No cars; adults walk at dusk." depicts
people). No deployment was performed.

_________________________________________________________________________________
time: [19:52 EDT] [26-09-28]
agent: [Claude Code] [claude-opus-5-5]
worktree: [dossier/page-frame] [/Users/ecfromthedc/dev/wt/lab-page-frame]
type: [feature] [per-page frame]: page picture frame applied at prepared-post render
area: [backend] [testing]

A page may pick a picture frame: 9:16 (default, full-bleed), 16:9, 1:1, 3:4 or
4:3. The Control Plane sends `frame` in the slot/render treatment only when it
is not vertical; "9:16" is accepted as absent and anything else fails closed.
Prepared-post rendering keeps the delivered 1080x1920 H.264 canvas and, after
the existing near-9:16 normalization, applies
`crop=1080:H:0:(1920-H)/2,pad=1080:1920:0:(1920-H)/2:black` (H 608/1080/1440/810)
before the unchanged caption overlay. Frame is not source treatment: the
normalized visual treatment, applied-video evidence and render capability
schema are unchanged, so existing inventory stays reusable and a frame change
reaches the next prepared post. Recipe registration (v2/v3/v4) and the
generation decoder accept an optional valid `frame`; recipe bytes round-trip
unchanged. With no frame the ffmpeg graph and final bytes are identical to
before. Real-ffmpeg tests on the committed 1080x1920 portrait fixture prove
black bars and the untouched centred band for every frame. The band's top row
is rounded down to an even row so every source lands on the chroma grid the
same way (4:3 is rows 554-1363). On a framed page the caption is drawn in the very middle (position middle,
offset 0) whatever the slot's caption style places it, so a caption that fits
the band stays off the bars (a very tall one can still reach onto them); font,
size, colour and line breaks are unchanged (owner decision 2026-09-28). No
deployment was performed.

_________________________________________________________________________________
time: [19:00 EDT] [26-09-29]
agent: [claude] [opus 5.5]
worktree: [frames/lab-fit-fill-20260929] [/Users/risingtidesdev/dev/.worktrees/frames-lab-fit]
type: [feature-request] [page frame fit and fill]: the page frame shapes the cut, not only the letterbox
area: [backend] [testing]

#193 letterboxed the centred band of a clip already cut 9:16, so a wide master on
a 16:9 page posted about a third of its width (roughly 3x zoom; 1:1 about 1.8x).
A framed page (16:9, 1:1, 3:4, 4:3) now has its clips cut into the band at cut
time by the sourced and AI-video executors through one helper in
services/ffmpeg.py: `frameFit` "fill" covers the band with the page's clipCrop
evaluated against the band, "fit" shows the whole crop window at the source's
own shape inside the band; absent means fit beside a non-9:16 frame. Framed cuts
run on square display pixels and never refuse a source: an unprovable size is
cut fill with a log line. The clip stays a 1080x1920 H.264 canvas with black
outside the picture, so receipts (visualTreatment unchanged; sourceRecipeTreatment
carries frame and frameFit), post_render (its letterbox is idempotent on such a
clip), the gate and the Worker contracts are unchanged. 9:16 pages are
byte-identical: goldens frozen from 7a97021, and an end-to-end QA run matched
36/36 cut, final and QA-frame bytes. Real renders sit on the shared 360-case
geometry table within 2 px under ffmpeg 8.1.1 and the production image's 5.1.
Full suite on 626e809: 4370 passed, 19 skipped, 4 failed, the same 4 that fail
on untouched origin/main 7a97021 (two test_abn_factory card-background tests,
test_offline_guard needing pygments, test_shipstream_identity_pin). Needs john's
OK; merging deploys to Railway, so merge only in a posting-block gap after
pinging the fleet lead. No deployment was performed.

time: [21:40 EDT] [26-09-30]
agent: [Claude Code] [claude-opus-5-5]
worktree: [closeout/varied-recut] [/Users/ecfromthedc/dev/seats/CLOSE-LABRECUT]
type: [feature] [re-cut variety]: every re-cut uses a new section at a new length; no window is cut twice
area: [backend] [testing]

Operator rule 2026-09-30: when the Lab re-cuts a master it uses a different
part of the footage and a different length than the cuts before it, lengths
5 to 9 s in 0.5 s steps, for every sourced page. `plan_source_cuts` now scores
every candidate (whole-second start x 0.5 s length): never-cut footage first,
then a start far from the master's last three starts, then a length unlike the
last three lengths, then least recently cut footage, then the seeded tiebreak.
The first cut on a master uses the page's Cut length. Lengths are 5-9 s (the
Worker's bound stays the maximum) and the delivered clip at the saved speed
stays inside the same range. `constraints.priority: "low_runway"` and unknown
constraint keys are accepted; `supportedConstraints` is advertised only with
`CONTENT_LAB_ADVERTISE_SUPPORTED_CONSTRAINTS`, because the deployed Worker
rejects unknown capabilities fields. The job ledger now carries when each
window was cut (archive entries keep `usedAt`/`cutIndex`; older entries count
as oldest). A window is never cut twice: once every whole-second start x
length is cut, starts move to half, then quarter and three-quarter seconds
(at least 250 ms apart, so different first frames at any frame rate above
4 fps), and a cut repeats the master's last length only when nothing else
fits. When every window is cut, capability reads 0 and job creation answers
409 `source_windows_exhausted` (the page needs new footage) instead of
`master_windows_exhausted`; `source_master_too_short` and
`source_windows_reserved_by_other_pages` name the other empty plans. A census
test fails any code
path that builds source cuts without the planner. No deployment was performed.
time: [03:04 EDT] [10-04-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/public-health-budget-redaction] [/private/tmp/content-posting-lab-health-redaction-20261004]
type: [bug report]: Public health endpoint exposed exact paid-generation accounting
area: [backend] [security] [testing]

After PR #210 deployed, an anonymous production GET to `/api/health` exposed
the exact configured generation budget and reserved spend. The public response
now preserves only the budget-integrity corruption boolean; exact monetary
accounting remains on authenticated Control Plane routes. Added a smoke
regression for both healthy and corrupt ledger states and recorded the
anonymous-health boundary in this contract. Local pytest is unavailable and
the app import is blocked by missing `boto3`; hosted checks are required before
merge. No deployment performed.

_________________________________________________________________________________

time: [03:10 EDT] [10-04-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/public-health-budget-redaction] [/private/tmp/content-posting-lab-health-redaction-20261004]
type: [documentation correction]: Anonymous health data boundary
area: [backend] [analysis]

Corrected the PR description and source contract: this repository does not
expose an authenticated exact-budget read endpoint. Public health preserves
only the corruption signal; no route is claimed for exact accounting reads.

_________________________________________________________________________________

time: [03:11 EDT] [10-04-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/public-health-budget-redaction] [/private/tmp/content-posting-lab-health-redaction-20261004]
type: [documentation correction]: Retract authenticated budget-route claim
area: [backend] [analysis]

Explicitly retracts the earlier event-log statement that exact monetary
accounting remains on authenticated Control Plane routes. Repository review
found no such read endpoint; this PR only redacts the anonymous health route.

_________________________________________________________________________________

time: [03:18 EDT] [10-04-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [main]
type: [gh actions]: Pull Request #211 post-merge verification
area: [backend] [deployment] [testing]

PR #211 merged as ba958a67e5251a6b255406aa4c327ee74f3c1204 at 03:17 EDT.
Railway production deployment 6838117246 for that exact merge SHA completed
success at 03:17:51 EDT. Anonymous GET /api/health returned HTTP 200 with
generation_budget {corrupt:false}; day, budgetUsd, spentUsd, remainingUsd,
resetsAt and note were absent. The branch has no CI workflow or check runs;
local compileall and diff-check passed before merge, but pytest could not run
because dependencies and disk space were unavailable. No paid generation was
submitted. This verifies the public response redaction, not paid-generation
accounting behavior.

_________________________________________________________________________________

_________________________________________________________________________________

time: [14:15 EDT] [04-10-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/fix-seekable-frames-dir-safety] [seekable-frames-dir-safety]
type: [bug report]: Seekable renderer deleted caller-selected frame directories
area: [backend] [testing]

The seekable HTML renderer previously recursively removed --frames-dir before
rendering and could erase the working directory or unrelated user files. It
now refuses populated or symlink frame paths, checks directory identity around
writes and cleanup, writes frames exclusively, and
cleans only the files created by this render in caller-owned directories.
Recursive cleanup is restricted to the renderer's unique managed temporary
directory. Regression tests cover the current directory and arbitrary populated
paths, directory replacement, precise caller-directory cleanup, and managed temporary-directory
cleanup. Failed renders clean only frame files created by that attempt. No
deployment performed.

_________________________________________________________________________________

_________________________________________________________________________________

time: [14:20 EDT] [04-10-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/fix-seekable-frames-dir-safety] [seekable-frames-dir-safety]
type: [documentation correction]: State seekable frame-path guarantees precisely
area: [writing] [analysis]

Clarified that explicit --frames-dir paths may be existing empty directories or
missing paths that the renderer creates. Directory identity is checked before
writes and before cleanup; each frame path is created exclusively, and cleanup
unlinks only tracked files whose identity still matches. These checks guard
ordinary replacement and preexisting-file accidents, not a hostile concurrent
process running as the same account. Recursive cleanup remains limited to the
renderer-created unique temporary directory.

_________________________________________________________________________________

_________________________________________________________________________________
time: [02:22pm] [10-04-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/secure-gh-capture-navigation] [/tmp/content-posting-lab-security]
type: [security]: Restrict GitHub capture navigation and shell inputs
area: [backend] [testing] [review]

The GitHub capture workflow now accepts only bounded HTTPS github.com repository
URLs, ignores caller-selected output directories and names, quotes fixed shell
arguments, and blocks Playwright requests outside the GitHub and fixed asset
host allowlist. The capture CLI bounds duration and confines new MP4 output to
the repository without overwriting an existing file. Added six Node regression
tests for URL, request, duration and filesystem boundaries. `node --test
tools/gh-capture/target_policy.test.cjs`, syntax checks for both CommonJS files
and the workflow, and `git diff --check` passed. No deployment performed.

_________________________________________________________________________________

_________________________________________________________________________________
time: [02:30pm] [10-04-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/secure-gh-capture-navigation] [/tmp/content-posting-lab-security]
type: [security]: Create first-run capture output safely
area: [backend] [testing] [review]

Independent review found that a clean checkout lacks the fixed footage parent,
which made capture fail before navigation. Output validation now creates missing
parent components one at a time under the canonical repository root, rejects
symlink components and traversal before creation, and still refuses overwrites.
A regression test covers the missing nested parent. The checkout reproduced the
absent fixed directory; all seven focused Node tests passed. No deployment
performed.

_________________________________________________________________________________

_________________________________________________________________________________
time: [12:40pm PDT] [10-04-26]
agent: [Claude Code] [claude-opus-5-5] [lead 13 Lab builder]
worktree: [l13-frame-fit] [/Users/ecfromthedc/dev/seats/L13-lab-fit]
type: [feature-request]: Captions shrink to fit inside the visible picture
area: [backend] [testing]

Owner rule 2026-10-04: a typed caption stays inside the visible picture - every
row of the 1080x1920 canvas on a full-screen page, or the band of rows a framed
page keeps (16:9 656-1263, 4:3 554-1363, 1:1 420-1499, 3:4 240-1679) - and 44 px
in from each side (the gate's existing 4% side margin). The style's size is the
maximum. A caption inside that area is drawn exactly as styled at any size; one
that would leave it shrinks to the largest size that fits, never below 12 pt
(30 px). Lines are scaled, not re-wrapped. Only a caption that cannot fit at
12 pt refuses (CAPTION_OUT_OF_FRAME). CAPTION_LINE_TOO_WIDE and the fixed 80%
column / full-canvas block checks are gone. The typed quality gate drops its 80%
width and 45% height caps for "inside the same area"; the legacy untyped gate
is unchanged. The plan records fitted_font_size_px only when a caption shrank,
so captions that fit keep byte-identical overlays, plans and hashes. (Lead 13
ruling, later the same day: no top/bottom inset, so the earlier 4% top/bottom
inset and its near-edge fallback were removed.)
Verification on maj: see PR #216 (focused files and full suite, plus an
11,664-style old-vs-new render comparison). No deployment.

time: [10:14pm] [04-10-26]
agent: [Codex desktop] [gpt-6]
worktree: [l13-frame-fit] [/private/tmp/cpl-pr216-contract]
type: [refactor]: Frame-aware caption render v2 contract
area: [backend] [testing]

Closed the cross-service PR #216 mismatch with an explicit caption-render/v2
request/result contract. V2 requires a closed picture_frame enum, binds that
frame into the strict plan/hash, and returns fitted_font_size_px only when the
caption shrinks. Both the hosted router and port-8002 burn server expose the
same v2 behavior. V1 retains its original response shape and returns typed 422
when a caption requires shrinking. Regression coverage verifies all five
supported frames, visible-area containment, strict enum/unknown-field behavior,
plan and PNG hashes, endpoint parity, and v1 compatibility. Focused checks:
caption contract 70 passed; post-render and quality gate 101 passed. No merge or
deployment.

time: [16:52 EDT] [04-10-26]
agent: [Codex desktop] [gpt-6]
worktree: [l13-frame-fit] [/private/tmp/cpl-pr216-contract]
type: [testing]: Bind endpoint tests to the bundled caption font fixture
area: [testing]

The first hosted-style focused run exposed that the global test isolation
fixture redirects the Burn router font directory to an empty temporary path.
The new v2 frame-parity cases and v1 compatibility case now explicitly bind
their existing `font_dir` fixture to the router, matching the port-8002 parity
test. The focused caption-render, post-render, and burn-quality suites pass
171 tests with the isolated router client using
`pytest --noconftest -p no:cacheprovider -p cplcaptiontest_plugin -q
tests/test_caption_render_contract.py tests/test_post_render.py
tests/test_burn_quality_gate.py`. The checkout's regular conftest cannot import
because boto3 is unavailable in its interpreter; tests were run with
`--noconftest` and the router-only client plugin. No merge or deployment.

time: [05:53pm] [10-04-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [l13-frame-fit] [/private/tmp/cpl-pr216-contract]
type: [refactor]: Build TgCrypto on ARM64 without shipping gcc
area: [backend] [testing]

The ARM64 production-image build could not compile TgCrypto because gcc was
missing. The Docker dependency-install layer now installs gcc, installs the
existing production requirements, and purges gcc and its auto-installed build
dependencies in the same layer. The root Docker verification contract now
requires a target-architecture TgCrypto build and confirms gcc is absent from
the completed image. Validation is in progress; no push, merge, or deployment.

time: [05:55pm] [10-04-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [l13-frame-fit] [/private/tmp/cpl-pr216-contract]
type: [refactor]: Keep TgCrypto build toolchain out of image layers
area: [backend] [testing]

Adversarial review caught that purging gcc from a later Docker RUN would leave
its binaries in a lower image layer. Moved gcc installation into the same RUN
as pip installation and purge, leaving the ffmpeg/tesseract runtime layer
unchanged. The ARM64 build then exposed a missing `stdint.h`, so libc6-dev is
also installed and purged in that same RUN. The corrected full image build is
in progress; no push, merge, or deployment.

time: [06:00pm] [10-04-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [l13-frame-fit] [/private/tmp/cpl-pr216-contract]
type: [testing]: Verify ARM64 TgCrypto image build
area: [testing]

The corrected full Docker build passed with `--platform linux/arm64`. TgCrypto
compiled into a CPython 3.11 aarch64 wheel; pip installed all production
requirements; apt purged gcc, libc6-dev, and their auto-installed toolchain in
the same RUN layer; and the packaged `import app` smoke check passed. Running
the resulting image reported `aarch64` and imported the TgCrypto extension.
Separate image checks confirmed both the `gcc` executable and Debian gcc
package are absent. `git diff --check` passed. No push, merge, or deployment.

time: [10:05pm] [10-04-26]
agent: [Codex desktop] [gpt-6]
worktree: [l13-frame-fit] [/private/tmp/cpl-pr216-contract]
type: [bug report]: Keep framed top and bottom captions renderable
area: [backend] [testing]

Adversarial review reproduced 422 responses for short top/bottom captions on
16:9, 4:3, and 1:1 frames because the frame-aware fitter kept their anchors at
15%/85% of the full canvas, outside the visible band. Frame-aware rendering now
positions those anchors at 15%/85% of the band, keeps zero-offset middle at the
established canvas center, interprets offset as a band-relative adjustment, and
minimally shifts ink into the band when needed. Full-screen v1/9:16 placement
remains unchanged. Added band-position, fit/no-false-422, hosted-route, and
portrait-compatibility regressions; updated the owning contract. Focused
caption-render tests: 111 passed; prepared-post and quality-gate tests: 101
passed; compileall, Python compilation, and `git diff --check` passed. No push,
merge, or deployment.

time: [16:25 EDT] [04-10-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/miniapp-agent-authz-20261004-r2] [/private/tmp/cpl-miniapp-authz]
type: [security]: Close Mini App agent and page authorization gaps
area: [backend] [testing] [review]

The independent review of Content Lab PR #43 identified two authorization gaps
that were also present on current main `8f7f83343a6b4594ffe9db5c81dcd705751f70d4`:
Mini App agent queue list/update routes allowed anonymous access when
`MINIAPP_AGENT_KEY` was unset, and `POST /api/miniapp/requests` persisted a
caller-supplied `page_id` without proving it belonged to the authenticated
poster. Video filtering also silently accepted a foreign page ID as an empty
result. Agent routes now return 503 when the server key is unset and 401 for a
missing/incorrect key; page-scoped video and request calls return 404 for
unknown or foreign pages, while owned pages continue to work. Added regressions
for unset-key list/mutation (including unchanged request state), foreign and
owned page IDs, and updated queue tests to send the key. All 45 tests in
`tests/test_miniapp_api.py` passed with a temporary router-only fixture. The
standard pytest setup could not import repository `tests/conftest.py` because
`boto3` is unavailable in this environment. `compileall` and `git diff --check`
passed. No merge or deployment performed.
_________________________________________________________________________________

_________________________________________________________________________________

time: [16:26 EDT] [04-10-26]
agent: [Codex desktop] [gpt-6.1]
worktree: [codex/miniapp-agent-authz-20261004-r2] [/private/tmp/cpl-miniapp-authz]
type: [handoff]: Publish Mini App authorization repair for independent review
area: [review] [testing]

Opened PR #217: https://github.com/KINGMAKER-SYSTEMS/content-posting-lab/pull/217
from `1f3a84c06adc4128db4ca449a66503bd7b1afa59` against main
`8f7f83343a6b4594ffe9db5c81dcd705751f70d4`. GitHub reports the PR open and
clean with no hosted checks reported. Independent review and hosted gates remain
pending; no merge or deployment performed.
_________________________________________________________________________________

_________________________________________________________________________________
time: [22:38] [04-10-26]
agent: [Codex desktop] [gpt-6.1-sol]
worktree: [codex/freddy-vault-projection] [/tmp/rt-merge-lab217]
type: [workflow]: Ready exact vault-path source projection
area: [backend] [review] [testing]

Reviewed draft #208 and merged current main without losing its case-insensitive page identity checks or exact vault-path storage binding. The owning devlog now describes that storage contract. Source-manifest regressions run on the isolated test host before merge; no vault writer, phone driver or runtime configuration was changed.

time: [22:32] [04-10-26]
agent: [Codex desktop] [gpt-6.1-sol]
worktree: [l13-frame-fit] [/tmp/rt-merge-lab217]
type: [bug report]: Align frame-aware caption quality checks
area: [backend] [testing] [review]

Reviewed PR #216 against current main and retained the Mini App authorization repair. The local quality-check endpoint now accepts the same picture frame used to render the caption and evaluates its position against that band, including the renderer's minimal anchor adjustment. Frame-relative top/middle/bottom coverage and invalid-frame controls accompany the repair; the existing 253 focused renderer, gate and prepared-final tests passed before the correction. No phone input or runtime installation was performed.
_________________________________________________________________________________
time: [05:57pm] [10-07-26] EDT; actual UTC: 2026-10-07T21:57:54Z
agent: [codex] [gpt-6.1-sol] [focused builder]
worktree: [codex/job-signed-url-rotation] /Users/smathdaddy-macbook/content-lab-rotation
base: [origin/main] fe1f514e2d4323675887da5c05f308fce4b3983f
type: [bug report]: operator-only per-job signed URL credential rotation preparation
area: [backend], [testing], [review]

Prepared an offline operator CLI for one explicit terminal live Content Lab job's download/thumbnail credential. It requires an absolute existing private job-store path, dry-run job revision, and explicit apply; a changed target revision refuses under the existing cross-process job-store lock. It writes through the existing atomic save with a private process umask, updates only the selected token plus bounded UTC audit metadata, and never outputs a token. Missing or archived jobs are no-ops; active and malformed jobs refuse. Rollback must rotate forward rather than restore the prior credential. The production Docker image copies services/, so the operator entrypoint is python -m services.job_token_rotation; the scripts/ wrapper is checkout convenience only. Synthetic tests proved dry-run secrecy and no write, other-job preservation, lock blocking, compare-and-set refusal, archived no-op, and old-token 403/new-token FileResponse for both download and thumbnail. Fifty-two focused Content Lab tests passed; local app/module import and module CLI help passed. No historical leaked token, production job store, live endpoint, publication, push, PR, merge or deployment was used. Applying rotation in production would require the exact current store path and downstream URL-consumer coordination; no old token can be recovered from this change.
_________________________________________________________________________________
_________________________________________________________________________________
time: [06:02pm] [10-07-26] EDT
agent: [codex] [gpt-6.1-sol] [focused builder]
worktree: [codex/job-signed-url-rotation] /Users/smathdaddy-macbook/content-lab-rotation
type: [bug report]: harden operator-only job token rotation preparation
area: [backend], [testing], [review]

Closed exact-head review findings: malformed completed-job clip metadata now gives a bounded secret-free refusal; malformed existing token-rotation audit cannot silently reset the count. The operator apply path requires an owner-only immediate store directory and refuses a pre-existing atomic-save temporary filename before writing, guarding the existing writer's predictable tmp/reopen behavior without modifying the shared writer or production store permissions. Synthetic regressions cover malformed shapes, unchanged bytes and no secret diagnostics, a shared-writable directory, and pre-existing tmp preservation. Sixty-two focused Content Lab tests passed, and the devlog contract was updated. This is local preparation only; no production store/token, push, PR, merge or deployment was used.
_________________________________________________________________________________
_________________________________________________________________________________
time: [05:02am] [10-10-26] EDT; actual UTC: 2026-10-10T09:02:00Z
agent: [Codex desktop with Mac mini builder] [GPT-6.1] [root release owner]
worktree: [codex/lab-token-rotation-audit-20261010] /Users/risingtidesdev/worktrees/lab-token-rotation-audit-20261010
type: [bug report]: Content Lab PR #218 token-rotation metadata refusal repair
area: [backend], [testing], [review]

Independent exact-head review found that a terminal job with incomplete clip artifacts could pass rotation readiness while the download and thumbnail readers require missing fields, and a malformed prior audit could be overwritten. The private Mac mini repair validates the router-consumed clip/thumbnail fields and requires a closed, UTC-stamped prior audit before changing any token. Malformed or unknown prior audit fields refuse without changing store bytes. Twenty-four focused synthetic tests passed and independent review found no scoped source blocker. The release remains held for final-head verification and the required full production Docker image build. No production store or token was read or rotated; merge, deployment and downstream signed-URL consumer reconciliation remain separate. Rollback before any rotation is code-only; after a real rotation, never restore the old token and rotate forward if needed.
_________________________________________________________________________________

_________________________________________________________________________________
time: [06:07am] [10-10-26] EDT; actual UTC: 2026-10-10T10:07:44Z
agent: [Codex desktop with Mac mini builder] [gpt-6.1-sol] [focused builder]
worktree: [codex/recreate-path-confinement-20261010] /Users/risingtidesdev/worktrees/content-lab-recreate-path-20261010
type: [bug report]: Recreate REST/WebSocket job path traversal repair
area: [backend], [testing], [review]

Disposable API reproduction showed encoded parent job IDs could remove files outside the recreate directory. Recreate now validates one safe real child before pipeline writes or DELETE and skips unsafe listing entries and symlinked frame assets. Direct inner-pipeline, encoded/double-encoded REST and WebSocket, symlink, and valid UUID regressions pass. No provider request, production job deletion, push, merge or deployment occurred. Rollback is the previous code revision; do not restore it while untrusted recreate endpoints are reachable.
_________________________________________________________________________________
_________________________________________________________________________________
time: [06:08am] [10-10-26] EDT; actual UTC: 2026-10-10T10:08:13Z
agent: [Codex desktop with Mac mini builder] [gpt-6.1-sol] [focused builder]
worktree: [codex/recreate-ambiguous-20261010] /Users/risingtidesdev/worktrees/content-lab-recreate-ambiguous-20261010
type: [bug report]: LaMa recreate original-attempt reconciliation
area: [backend], [testing], [review]

The recreate frame cleaner previously retried every Replicate failure by creating another charged prediction. This private candidate records paid intent, prediction ID and output URL per frame, resumes known IDs without a new debit, and holds unknown submission outcomes for reconciliation. Cross-process job locking fences concurrent starts and DELETE, and the CDN result is verified before atomic publication. No provider or production request, push, PR, merge or deployment occurred; this candidate requires independent exact-head review after integration with the separate recreate path-confinement repair. Forty-eight focused tests passed before the devlog pass. Rollback is a code revision only if durable receipts are preserved; do not delete ambiguous original-attempt receipts.
_________________________________________________________________________________

_________________________________________________________________________________
time: [08:05am] [10-10-26] EDT; actual UTC: 2026-10-10T12:05:52Z
agent: [Codex desktop with Mac mini builder] [gpt-6.1-sol] [focused builder]
worktree: [codex/recreate-ambiguous-20261010] /Users/risingtidesdev/worktrees/content-lab-recreate-ambiguous-20261010
type: [bug report]: Recreate LaMa receipt deletion and budget boundary repair
area: [backend], [testing], [review]

Independent review of the private rebased candidate found DELETE could erase an unresolved paid attempt, and the pre-debit intent made a budget refusal look like an ambiguous provider submission. The private follow-up keeps budget-pending separate from the post-debit submission fence, retries only the same debit before that fence, rejects DELETE while any paid receipt/output remains unresolved, and reuses original video/frame bytes on known-attempt replay. Synthetic POST-timeout, known-ID poll, DELETE, budget-refusal/reset, and source-drift tests pass without provider calls. This remains an unpushed candidate requiring fresh independent review, merge, intended deployment and live verification; unresolved provider-create replies still require original-attempt reconciliation. Rollback must preserve receipt files and the generation-budget ledger.
_________________________________________________________________________________

_________________________________________________________________________________
time: [08:16am] [10-10-26] EDT; actual UTC: 2026-10-10T12:16:34Z
agent: [Codex desktop with Mac mini builder] [gpt-6.1-sol] [focused builder]
worktree: [codex/recreate-ambiguous-20261010] /Users/risingtidesdev/worktrees/content-lab-recreate-ambiguous-20261010
type: [bug report]: Recreate emergency-stop and completed-deletion replay fence
area: [backend], [frontend], [testing], [review]

Fresh independent review found that a committed original debit could bypass the explicit zero emergency stop before a first Replicate POST, that completed-job deletion allowed stale same-ID paid replay, and that one clean frame was displayed as a complete saved job. The private candidate checks current emergency-stop policy before the first POST, retains completed paid receipt identities in a private tombstone before asset deletion, refuses stale same-ID start, requires both clean frames for complete, and leaves a refused DELETE visible in the browser. Real-ledger zero-stop/re-enable and completed-deletion replay tests accompany Python and frontend checks. No provider or production operation, push, PR, merge or deployment occurred. Rollback must retain private receipt/tombstone and budget-ledger state; legacy jobs without receipts cannot reconstruct paid identities.
_________________________________________________________________________________

_________________________________________________________________________________
time: [08:35am] [10-10-26] EDT; actual UTC: 2026-10-10T12:35:00Z
agent: [Codex desktop with Mac mini builder] [gpt-6.1-sol] [focused builder]
worktree: [codex/recreate-ambiguous-20261010] /Users/risingtidesdev/worktrees/content-lab-recreate-ambiguous-20261010
type: [bug report]: Recreate receipt corruption and source-independent recovery
area: [backend], [testing], [review]

Independent review found that a falsy JSON receipt could be treated as absent and start a new paid prediction. The private candidate now rejects existing malformed receipt content without changing its bytes or debiting, refuses a symlinked completed-job tombstone directory, and repolls known prediction IDs from preserved original frames even if the source video is unavailable. Synthetic corrupt-receipt, symlink, and expired-source regressions passed without a provider call. No push, PR, merge or deployment occurred. Rollback must preserve private receipts, tombstones and the generation-budget ledger; unknown provider-create outcomes still require original-attempt reconciliation.
_________________________________________________________________________________

_________________________________________________________________________________
time: [08:56am] [10-10-26] EDT; actual UTC: 2026-10-10T12:56:04Z
agent: [Codex desktop with Mac mini execution] [gpt-6.1-sol] [release owner]
worktree: [codex/recreate-ambiguous-20261010] /Users/risingtidesdev/worktrees/content-lab-recreate-ambiguous-20261010
type: [bug report]: Preserve paid-generation import boundary while locking recreate jobs
area: [backend], [testing], [review]

Exact-head full-suite verification of PR #220 exposed a new failure in the existing paid-generation router import contract: the recreate router imported the budget module solely to choose its kernel-lock path. The lock is now anchored to the stable recreate-project directory without importing or invoking the budget gate from the router. The existing import-boundary test and 49 recreate recovery tests pass. This changes no provider submission, receipt, or budget behavior. Root AGENTS.md remains current because the stable cross-process claim contract is unchanged; no child AGENTS.md governs the router. The branch head needs fresh independent review and checks before merge.
_________________________________________________________________________________

_________________________________________________________________________________
time: [04:46am] [10-13-26] EDT; actual UTC: 2026-10-13T08:46:00Z
agent: [Codex desktop with Mac mini builder] [gpt-6.1-sol] [focused builder]
worktree: [codex/capabilities-auth-20261013] /private/tmp/content-lab-capabilities-auth
type: [bug report]: Require service Bearer before capability disclosure
area: [backend], [testing], [review]

The public capability GET accepted a guessable page ID and returned recipe capacity and canonical source identities without the configured Control Plane token. This private candidate applies the existing fail-closed CONTROL_PLANE_TOKEN Bearer check before page intent or job reads, preserves the authorized Worker response, and updates route tests to use the Worker credential. Missing, invalid, browser-key, and unconfigured credentials are covered. No production request, push, merge, or deployment occurred; independent exact-head review and release verification remain required. Rollback is the prior code revision if authorized Worker reads regress.
_________________________________________________________________________________

_________________________________________________________________________________
time: [10:17am] [10-13-26] EDT; actual UTC: 2026-10-13T14:17:05Z
agent: [Codex desktop with Mac mini builder] [gpt-6.1-sol] [focused builder]
worktree: [codex/health-tool-latency-20261013] /private/tmp/content-lab-health-tool-latency-20261013
type: [bug report]: Bound public health tool probes
area: [backend], [testing], [review]

The public health handler synchronously spawned ffmpeg and yt-dlp with separate five-second timeouts on every probe, stalling the event loop and producing intermittent multi-second health latency. This candidate checks both concurrently off the event loop at startup, then returns the last completed result while a stale request starts a single bounded refresh. Missing tools still yield degraded status after refresh; provider and budget fields are unchanged. Thirteen focused health/lifespan tests pass. The production Docker image builds, imports app and TgCrypto, and contains no gcc. No push, merge or deployment occurred. Rollback is the prior app revision if health status regresses.
_________________________________________________________________________________

_________________________________________________________________________________
time: [10:20am] [10-13-26] EDT; actual UTC: 2026-10-13T14:20:05Z
agent: [Codex desktop with Mac mini builder] [gpt-6.1-sol] [focused builder]
worktree: [codex/health-tool-latency-20261013] /private/tmp/content-lab-health-tool-latency-20261013
type: [bug report]: Fail closed when a health tool cannot execute
area: [backend], [testing], [review]

Independent review found that executable permission errors and unexpected checker failures could leave a stale healthy tool status and immediately reschedule another subprocess refresh on every probe. The command probe now treats all OS execution errors as unavailable; the refresh resolves individual checker failures to false and stamps the completed check, and cancellation is handled without spurious callback errors. Regression tests cover both failure classes and bounded refresh behavior: 15 focused health/lifespan cases pass. The production Docker image rebuilt, imported app and TgCrypto, and contains no gcc. No push, merge or deployment occurred.
_________________________________________________________________________________

_________________________________________________________________________________
time: [9:14PM] [10-16-26] EDT; actual UTC: 2026-10-17T01:14:55Z
agent: [Claude Code] [claude-opus-5-5] [Floyd source import]
worktree: [fix/roster-handle-lowercase-1016] /Users/ecfromthedc/dev/wt/lab-handle-lowercase-1016
type: [bug report]: Page handles cross to the control plane in lowercase
area: [backend], [testing]

acct:oceaneyes7764's Notion title is "Oceaneyes7764". The roster sent that spelling as the Master Pages handle, and ShipStream refused both source imports with `source_registration_invalid` because vault handles must be lowercase. `_snapshot_page` now lowercases the handle, so the roster projection and the current-intent resolver both carry the TikTok spelling. Only this page and one archived page had mixed-case handles in the control plane, so no other page's intent hash moves. New regression test in `tests/test_control_plane_roster.py` fails on the old code and passes now.
_________________________________________________________________________________

_________________________________________________________________________________
time: [2026-10-20T06:49Z]
agent: [DeepSeek remote builder; Codex independent review] [deepseek-v4-pro] [source identity alias]
worktree: [codex/between-source-identity-alias-1020] /Users/seenorising/rt-work/between-source-identity-alias-1020
type: [config]: Retain Between The Lines source under its recreated automation identity
area: [backend], [testing]

Added a new source-DNA manifest for acct:between-the-lines66. Only libraryId and
pageId differ from the retained old-tt manifest; every master record and its
storage/provenance fields remain equal, including the 800-second, 205190968-byte
master SHA 3816ff5c4c79d73eff1694cc21f3644aff18bb68c3a97ca5b8306316feda1314.
The old manifest bytes remain unchanged. Five new regression tests verify the
identity-only delta and current-page ingredient eligibility. Independent remote
verification: 29 source-registry, ingredient and packaged-import tests pass.
No source-media bytes were downloaded, copied, modified or rendered. No deployment.
_________________________________________________________________________________

2026-10-20
type: [feature]: Add a scoped managed timed-lyric backend for Burnt Mill Road
area: [backend], [testing]

Added a separate immutable20s27-window/20-video source program and page-owned
Heavy Foot timing selection. The typed prepared renderer2 creates timed PNG
phrases over silent already-treated source, checks decoded edge-phrase glyphs,
and records a v2 receipt. Durable jobs preserve v1 behavior and reject foreign
sound/timing/source-program identities. Actual background execution emits a
source-bound lyricTiming capsule; artifact reads reject missing/stale producer
proof. Legacy format records/executor bytes and static renderer remain unchanged.
This is draft integration: Worker producer/admission support, full/image gates,
publication/hardware and release remain separate. No paid render or deployment.
_________________________________________________________________________________

11:15 — Independent Burnt v2 review: durable output authority now refuses a self-consistent receipt/decode duration outside the registered 20-second timing set’s existing 34 ms tolerance, including non-integer values. The renderer already enforced 20 seconds; this closes the durable acceptance backstop while leaving v1 unchanged. Five negative queued-row cases failed before the fix; three tolerance controls remained valid. Affected renderer/durable suites pass 117 tests, including real FFmpeg output. Exact-head broader qualification, full suite, image and release gates remain separate. No deployment or paid render.

### 2026-10-20 — Exact managed lyric manifest capsule

Managed lyric completion now retains the registered timing manifest's original UTF-8 bytes as artifact.lyricTiming.manifestJson. The existing immutable timing SHA, closed seven-phrase authority and page/sound/Notion/program scope remain authoritative; artifact readback compares the complete recomputed producer capsule. The ingredient catalog remains scalar metadata and does not duplicate the raw manifest. No operator backfill or v1 renderer change.

Focused producer/readback/authority tests: 29 passed. Isolated source mutations that omit the producer field or reserialize the manifest both fail their behavioral regressions; restored source passes. The normal runner fixture executes managed completion with mocked remote transport/media and synthetic durable authority/store, not a paid render. The preceding 41eb9f4 relevant gate passed 699 tests; this successor requires its own gate. Full-suite, built-image and visual quality qualifications remain separate; no deployment.

### 2026-10-23 — t73 in-app dual-render candidate

Prepared v1 in-app slots now render clean and normal captioned variants up
front under one source/caption/treatment binding. Receipt fallback hashes and
authenticated fallback downloads support downstream admission without a
delivery-only successor. Both variants must validate before a job succeeds.
Disk reservation includes both bounded final and QA artifacts. No deployment,
installation, migration or production write; downstream activation remains
subject to Worker/rail authority gates. Synthetic maj costs and the exact
artifact contract are recorded in docs/post-render-setup.md.


Dual-render jobs now reserve the captioned fallback identity under a SQLite
writer transaction. Distinct captions may share clean video bytes while status,
receipts and retirement retain each job's actual clean hash. Identical captioned
outputs still refuse across dual and ordinary jobs. Paired media requires its
own admission acknowledgement before automatic retirement; another caption's
shared clean object is insufficient proof. Focused jobs tests cover real render
pairs, concurrent duplicate claims, restart, retirement and cross-mode repeats;
local-history reservation costs are recorded in docs/post-render-setup.md.

### 2026-11-17 — Curated variants never repeat used footage

worktree: fix/burnt-no-repeat-footage. Burnt's curated re-chops rotate the same
pinned clips, so a new signature could re-show seconds of a clip already
posted; originality review then refused the paid render (four Burnt bodies on
11-16/17). For Burnt only (`CURATED_FRESH_FOOTAGE_PAGES`), planning now drops a
variant whose window overlaps footage used by the page's reserved plans, and
keeps plans in one job apart. Culture Core is unchanged. Signatures, plan
shapes and the Worker contract are unchanged; the zero reason reuses
`curated_variants_exhausted`. Focused test red-proved against signature-only
filtering. No deployment.
Review follow-up: reserved history with no readable clip seconds (signature
only, string or empty clip keys, NaN/infinite/reversed windows, malformed
archive index) now fails closed with the new typed zero reason
`curated_history_unreadable` instead of counting as no usage. Each case is
tested and red-proved on the previous head.
Second follow-up: the archive index now has one reader for the whole Lab
(`read_archive_index`). Only a missing key means "nothing archived"; a present
null, list, string, number or bool is unreadable everywhere, matching
compaction. Before this, eleven readers cleaned a bad value into an empty
index, so the capability poll could still advertise Burnt supply. Now
capabilities, job creation and photo reservation answer 503 and every
reservation helper refuses. A guard test fails on any new direct read.

### 2026-11-19 — Unavailable Telegram config no longer blocks startup

worktree: claude/telegram-startup-unavailable. Codex P1 on #403, still live on
main: with `TELEGRAM_BOT_TOKEN` unset, the lifespan's token lookup read a
malformed or unreadable Telegram config and raised `JsonStoreUnavailable`
before yielding, so the whole service failed to start (health included)
instead of Telegram routes answering 503. The lifespan now catches that error
at the token lookup, logs it, keeps the file's bytes and skips the bot; the
rest of the app serves and `/api/telegram/*` still answers 503. New
`tests/test_telegram_startup_unavailable.py` (truncated, non-mapping and
undecodable bytes) fails on main and passes with the fix. No deployment.

### 2026-11-21 — Exhausted pages recycle their own source library

worktree: claude/source-library-recycle (pad #407 part 7; symptoms #295 #330
#362 #367 #227). A sourced page bound to one source library stopped at
`source_windows_exhausted` as soon as that batch was cut, even when the Lab
held other footage for the same page (an older registered manifest revision,
or a ShipStream master a later master replaced). Capability and job creation
now widen the bound recipe to the page's whole library before answering zero
(`services/page_source_library.py`), as backups behind the bound primaries,
under the same cut ledger, so a recycled body never overlaps an earlier body
of the page by any amount (a 1.0 s overlap is refused, tested). Unknown span
history counts as used, and so does a master whose original footage is
unknown or shared with another master of different bytes (the ledger is
keyed by bytes and cannot compare their spans; found by the GLM review and
fixed before merge), or one a completed job's clips name without a cut row.
Second review (Opus) found two more fail-open paths, both closed with a
red-first test each: clips posted under another recipe or format were not
read as evidence, and a clip record that no longer parsed tainted nothing.
Evidence now comes from every job of the page with clips, raw descriptor
first. Third review (Opus, on the archive check) found that comparing clip
totals with cut-row totals refused every page with an archived render clip
forever and let one job's rows cover another's lost rows; compaction now
keeps `sourceDnaClips` (per page, each source-job clip with its own job's
cut-row count on that clip's master), the gap is checked clip by clip, and
the capability count reads the page's jobs of every kind. Fourth review
(Opus) found the migration left every page with archived clips unknown for
good; compaction now rebuilds unknown pages from the whole archived records
in the month `.jsonl` files (`read_archived_jobs`, `derive_source_dna_clips`,
one-shot `rebuild_source_dna_clips`), a page staying unknown only while an
archived clip of it has no readable record; cut-row counts are per master;
the capability count reads every page's source jobs for row bounds. Fifth
review (Opus) found the rebuilt index was written only by a pass that
archived something, above the size threshold, so legacy pages could stay
unknown for weeks; that a page that can never be lifted made every pass
re-read every month archive under the jobs writer lock; and that one
cut-off multi-byte character in an old archive (written with non-ASCII
intact, only the current month's tail repaired) failed every pass forever.
Now a small store runs an index-only pass while a rebuild is wanted, a
changed index is written with nothing archived, the archives are read
outside the lock as bytes with bad lines skipped and counted, and an
unlifted page remembers the archive fingerprint it was tried against and
is retried only on a change; a quiet small store is not loaded to ask. Sixth
review (Studio lab-train lane, HIGH): a YouTube-keyed bound master and an
origin-id-keyed history master of the SAME video never met in the key space,
so both were pooled and footage already posted (video 620-627 s) could be cut
again. Every master now resolves to all its identities (YouTube video id also
as an origin key, origin id, sha256, storage key) and any shared identity
between masters of different bytes puts them out of the library, both
directions tested. Seventh review (coordinator, with the lab-train probe):
music.youtube.com and youtube-nocookie.com still got a generic URL key;
the identity parser now knows those hosts (`YOUTUBE_HOSTS`), any other
YouTube-looking address yields no key at all (fail closed), and a Drive
file address meets its bare file id. Main c72caae6 merged in clean. Eighth
review (coordinator probes with positive controls): the round-8 guard also
threw away a posted master's origin id, so a same-video candidate pooled
again under odd addresses (http, trailing slash, /live/, a handle page), and
mirror hosts and other Drive address shapes still missed the bare id. Ids are
now read from the address SHAPE whatever the host (`_video_id_by_shape`,
`_drive_file_id`), the origin id is never dropped, and a posted master whose
only address is unresolvable refuses the library. Ninth review (coordinator
re-check 3, two edge cases): a posted master with only the vault address and no
origin id (what ShipStream writes when the upstream URL is unknown) was not
caught by the unnamed check, so a same-video candidate with other bytes pooled;
now ANY posted master with no footage key refuses the library. And a lone
11-character path on youtube.com (a legacy channel name) was read as a video
id; the lone-id rule now applies on youtu.be only, so that address names
nothing and fails closed. Tenth review (coordinator closing re-check, one
HIGH): once a posted master's job was moved to the archive its footage keys
were gone (the archive row kept only the cut-row count), so a same-video copy
with other bytes pooled again; compaction and the rebuild from the month
archives now keep the master's identities on each archived clip row, the
library pass counts them as owners, a clip with no digest is archived as
unknown history instead of being forgotten, and a row without keys refuses
the library until the rebuild fills them. And a master named only by a plain web
address (a mirror lone-id link, any non-YouTube non-Drive address) with no
origin id now counts as unnamed: footage is named by an id only. Clip
receipts of recycled cuts name the manifest the master came from. The job records the library masters it cuts
(`sourceLibraryMasters`) and execution rebuilds them only from a whole
record. A page with no library is unchanged; a used-up library keeps the 409
code and adds a plain `X-RT-Zero-Reason-Help` header naming new footage and
the fetcher issue #227. `tests/test_page_source_library.py` (59 tests) fails
on the previous head. No deployment; HENRY merges.

## 2026-11-24 — Glass Signal replacement account

worktree: codex/good-boy-glass-replacement-lab

The registered Glass Signal architecture account is now `acct:user2524162424686`.
Its exact pool recipe uses reviewed inventory and an empty caption selection.
The retired account has neither the pool entry nor the captionless exception.
time:      [13:09] [11-30-26]
agent:     [claude] [fable 5.2]
worktree:  artist-carousel-format
type:      [feature-request]
area:      [backend]

Registered `artist-carousel` (niche `Artist Carousel`, engine `sourced_image`) in
both registries so the Worker and the phone poster can post a TikTok photo
carousel for artist pages: two finished slide images on one sound. The slides
are supplied through the page's vault pool with a silent 1080x1920 carrier mp4,
which is why the entry is a truthful `video/mp4` format; the Lab makes nothing
for it. Its executor is `pool-photo-carousel`, the new file
`recipes/executors/pool-photo-carousel.v1.json` whose sha256 is the version; it
says what a pool item is (2 to 3 JPEG or PNG slides, 8 MiB each, 24 MiB in all,
poster capability `photo_carousel_v1`). No loader required the Syzygy executor
id, and `resolve_slideshow_recipe` already refuses any other, so no render can
start. One behaviour change in `routers/control_plane.py`: capabilities answer
`maxQuantity: 0` with `pool_supplied` for this format on every page, listed or
not, before and after registration (`_POOL_ONLY_FORMATS`). Without it an
unlisted page was offered the registry ceiling of 1, and a page taken off the
list answered an empty capabilities list. Job creation answers 409
`recipe_executor_unavailable`; only a listed pool-supplied page can save the
recipe, and its Dossier needs no Lab image library. No page was added to the
pool-supplied list. New `tests/test_artist_carousel_format.py` (18 tests, four
failed before the router change) checks the format-contracts read and both
Dossier catalogs against the vendored Worker validator. Updated the slug sets,
the two legacy hash removal lists, the registry hash in the Scrambler golden
check, the zero-plan sweep row and the bootstrap scaffold. Full suite under
Python 3.13: 8646 passed, 26 skipped, 4 failed; the same 4 fail on main
09681e90 (`test_dossier_ingredients` unused-provider, two
`test_generation_moderation_retry` christmas-pov cases, one
`test_offline_guard` case). Local branch only: not pushed, no PR, no deployment.
_________________________________________________________________________________

## 2026-12-02 — Factory #478 CI retry: synchronize feed reader observation

agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
worktree: factory/478-abn-competitor-intel-is-never-re-2c937d

The new CI failure in `test_concurrent_read_during_replace_never_sees_bad_pair`
checked the reader event immediately after joining the writer, before the reader
necessarily ran after the final rename. Use the existing event's bounded wait
before reader shutdown; retain the full-file and pair-integrity assertions.
No production code, CI gates or known-failure allowances changed.

Verification: `pytest -q tests/test_feed_snapshot_eligibility.py tests/test_scrambler_feed_pull.py tests/test_scrambler_feed_pull_producer.py tests/test_scrambler_feed_sync.py tests/test_abn_factory_competitors.py tests/test_abn_competitors.py`
— 70 passed. The failing test passed 20 consecutive isolated runs.
`pytest -q tests/test_static_path_confinement.py` — 12 passed.
`git diff --check` — passed. Full offline suite not rerun locally.
_________________________________________________________________________________
time:      [19:24] [12-02-26]
agent:     [claude] [opus 5.5]
worktree:  chore/remove-abn
type:      [refactor]
area:      [backend]

Removed the AgenticBuilderNews (ABN) YouTube pipeline from the Lab entirely, at john's request. Gone:
the /api/agenticnews router; services agenticnews, abn_assets, abn_capture, abn_competitors,
abn_experts, abn_factory, abn_memory and abn_youtube; the Editor Bay / OpenShot stack (editor_render,
editor_timeline, openshot_bridge) and its SCHEMA.md; the factory startup gate, the
/agenticnews-assets mount and the /workspace, /factory and /abn-editor pages in app.py; yt-pipeline/;
tools/gh-capture and tools/seekable-html-video; scripts/migrate_abn_assets.py and the post-checkout
hook (plus its installer) that only guarded openshot_bridge.py; the frontend EditorBay page, its
/editor/ route and its CSS; the ABN_TTS env block, the Dockerfile ABN import check, the Flux/WAN raw
pricing only ABN used, and the ABN sections of CLAUDE.md and AGENTS.md. About 30 ABN-only test
files went with it, and the shared tests that stubbed ABN (conftest, startup, fsutil, production
image, outbound-census, raw-submission budget, static mounts, 404 contract) were trimmed. Nothing
outside ABN imported any of it. Kept on purpose: agenticnews_assets stays a reserved volume dir and
the volume-root agenticnews.db / abn_memory.json stay unserved, because that data is still on the
production volume; deleting it is a separate operator call. Verification: python -c "import app"
clean; tsc -b clean; vitest 10/10 files, 38 tests (with NODE_OPTIONS=--no-experimental-webstorage
under local Node 26; CI uses Node 20). tools/ci_gate.py under xdist -n 8: 7386 passed, 14 skipped,
9 failed. Rerun serially, 4 still fail and the same 4 fail on main 61f904ff (offline_guard
teardown, dossier_ingredients unselected model, two generation_moderation_retry christmas-pov
cases); the other 5 are load-timing tests that pass alone.
_________________________________________________________________________________

## 2026-12-02 — Factory #474 conflict resolution after ABN retirement

agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
worktree: factory/474-youtube-publish-always-reports-v-a917f0

Resolved the modify/delete conflicts in `routers/agenticnews.py` and
`tests/test_abn_youtube.py` by retaining main's intentional ABN removal (#519).
The PR's asset-URL-to-disk-path fix has no remaining publisher to apply to;
restoring these files would resurrect an orphan router and tests importing
removed services. Added focused retirement coverage for publish-package GET
and publish POST, with and without a built frontend. No publishing performed.

Verification: `python3 -m pytest -q tests/test_api404_retired_paths.py` —
21 passed. Full suite not run, per factory instructions.

_________________________________________________________________________________

## 2026-12-02 — Factory #473 conflict resolution after ABN retirement

agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
worktree: factory/473-abn-auto-publish-calls-its-own-s-b736a8

Resolved modify/delete conflicts in `routers/agenticnews.py`,
`services/abn_factory.py`, and `tests/test_abn_youtube.py` by preserving
main's intentional ABN retirement (#519). Removed the incoming orphan
`services/abn_publishing.py` helper as well: its direct async publishing
operation has no remaining factory or publisher, and its dependencies were
retired. This supersedes the blocking self-HTTP-call fix without restoring
the deleted pipeline. Added focused regression coverage that the three
publication modules remain absent; existing retired publish-endpoint checks
continue to cover built and unbuilt frontend states. No publishing performed.

Verification: `python3 -m pytest -q tests/test_api404_retired_paths.py` —
24 passed, 1 warning. Full suite not run, per factory instructions.

## 2026-12-03 — Factory #473 / PR #495 CI attempt 3: atomic test handshakes

agent: ocean-codex
worktree: factory/473-abn-auto-publish-calls-its-own-s-b736a8

Fixed the new CI failure in the owned-import parent-death regression. Both
fixture subprocesses now write their PID to a sibling pending file and rename
it into place, so the reader's existence handshake cannot observe an empty or
partial PID. Kept exact-birth process observations and cleanup assertions intact;
no production process behavior, CI configuration, or ABN retirement changed.

Verification:
- `python3 -m pytest -q tests/test_owned_import_process.py tests/test_api404_retired_paths.py` — 50 passed.
- `for run in 1 2 3 4 5; do python3 -m pytest -q tests/test_owned_import_process.py::test_parent_death_closes_private_pipe_and_stops_supervisor_descendants || exit; done` — all five passed.
- `python3 -m pytest -q tests/test_owned_import_process.py tests/test_api404_retired_paths.py tests/test_capability_job_snapshot_perf.py::test_capabilities_p95_p99_under_concurrent_writes tests/test_generation_moderation_retry.py::test_the_people_family_list_covers_the_whole_catalog 'tests/test_generation_moderation_retry.py::test_every_real_catalog_prompt_gets_person_wording_only_if_its_family_depicts_people[christmas_pov.v1.json-christmas-pov]' tests/test_dossier_ingredients.py::test_selected_version_ignores_an_unselected_model_option tests/test_upload_api.py::test_provider_receives_staged_original_bytes_not_retargeted_symlink` — 52 passed, 3 failed. All three failures are already listed in tests/ci-known-failures.txt (Christmas catalog classification/person wording and unused-provider lookup); left unrelated baseline defects unchanged. Performance and upload failures did not reproduce.
- `git diff --check` — passed. Full suite not run, per factory instructions.

## 2026-12-03 — Factory #470 CI legacy render parity stabilization

agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
worktree: factory/470-control-plane-py-keeps-an-unused-0adca9

Pinned the final x264 encoder to one thread only inside the legacy exact-byte
parity test. Threaded VBV encoding can vary across independent encodes under
load; the test still compares complete receipt bytes and artifact hashes across
repair-flag off/on requests without a repair field. Production rendering and
CI baselines are unchanged. Corrected stale comments claiming a committed golden.

Verification:
- `python3 -m pytest -q tests/test_source_duration_repair_lab.py` — 28 passed
  (an earlier invocation hit the tool's 200-second timeout; rerun completed).
- `python3 -m pytest -q tests/test_source_duration_repair_lab.py::test_t2_legacy_parity_flag_off_and_on_no_field tests/test_control_plane_roster.py tests/test_control_plane_dossier_execution.py` — 123 passed.
- `python3 -m pytest -q tests/test_generation_moderation_retry.py::test_the_people_family_list_covers_the_whole_catalog 'tests/test_generation_moderation_retry.py::test_every_real_catalog_prompt_gets_person_wording_only_if_its_family_depicts_people[christmas_pov.v1.json-christmas-pov]' tests/test_dossier_ingredients.py::test_selected_version_ignores_an_unselected_model_option tests/test_upload_api.py::test_provider_receives_staged_original_bytes_not_retargeted_symlink` — 1 passed (upload), 3 existing known failures, all already in tests/ci-known-failures.txt.

No full suite, workflow changes, provider calls, push or PR edits.

## 2026-12-03 — Factory #470 / PR #498 ledger conflict resolution

agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
worktree: factory/470-control-plane-py-keeps-an-unused-0adca9

Resolved the `events.md` conflict by retaining both main's Factory #473 entries
and this PR's Factory #470 legacy render parity entry. Removed conflict markers;
no runtime code or test behavior changed. Verified every line from both Git
conflict stages remains in the resolved ledger.

Verification: `python3 -m pytest -q tests/test_no_production_host_guard.py::test_non_python_files_name_production_urls_only_when_allowlisted`
— 1 passed, 1 warning. Full suite not run, per factory instructions.
time:      [20:04] [02-12-26]
agent:     [codex] [codex]
worktree:  [factory/477-under-floor-abn-episodes-are-set-7a6042]
type:      [bug report]
area:      [testing]

Made the Scrambler feed replacement concurrency test wait for the reader to
observe both the held intermediate pair and the completed replacement. This
removes a reader scheduling race without changing the feed publication contract.
_________________________________________________________________________________
## 2026-12-02 — Factory #472 conflict resolution after ABN retirement

agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
worktree: factory/472-kinetic-inserts-are-rendered-for-63fdfa

Resolved the modify/delete conflicts in `services/abn_factory.py` and
`tests/test_abn_factory.py` by retaining main's intentional ABN removal (#519).
The PR's kinetic-insert propagation fix is superseded: the factory, timeline
builders and their dependencies no longer exist on main. Restoring these two
files would leave orphan code importing deleted services. Added focused
regression coverage that both retired files remain absent, alongside the
existing retired-API tests. No ABN pipeline or external action was run.

Verification: `python3 -m pytest -q tests/test_api404_retired_paths.py` —
23 passed (one dependency deprecation warning). Full suite not run, per factory
instructions.

## 2026-12-03 — Factory #472 CI legacy-parity stabilization

agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
worktree: factory/472-kinetic-inserts-are-rendered-for-63fdfa

The new CI failure compared exact receipt bytes from independent legacy
FFmpeg renders. CI retained the same source hash but produced different final
and QA hashes; the test passed on a serial local rerun. Reuse one synthetic
source and constrain codec/filter threading inside this parity test only.
Retain the real job runner, encode, decode, QA and exact receipt-byte equality;
production delivery settings and the CI known-failure baseline are unchanged.
Also corrected stale comments claiming this test reads committed goldens.
The original kinetic-insert issue remains superseded by ABN retirement.

Verification: `pytest -q tests/test_source_duration_repair_lab.py tests/test_api404_retired_paths.py`
— 51 passed. Reran the four other CI-failing test IDs: the upload symlink case
passed locally; the two Christmas catalog cases and the Dossier unused-provider
case reproduced their existing baseline failures. No full suite run.

## 2026-12-03 — Factory #472 / PR #496 event-log conflict resolution

agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
worktree: factory/472-kinetic-inserts-are-rendered-for-63fdfa

Resolved the append-only `events.md` conflict by retaining both main's #473
entries and this PR's #472 entries. No production or test behavior changed.

Verification: `python3 -m pytest -q tests/test_source_duration_repair_lab.py tests/test_api404_retired_paths.py`
— 54 passed, 1 dependency deprecation warning. The initial run timed out;
the completed rerun passed. Full suite not run, per factory instructions.

## 2026-12-03 — Factory #472 / PR #496 parity-test conflict resolution

agent: ocean-codex (Ocean openai-codex/gpt-6.1-sol)
worktree: factory/472-kinetic-inserts-are-rendered-for-63fdfa

Resolved `tests/test_source_duration_repair_lab.py` by combining main's
final libx264 encoder and two-encode assertions with the PR's shared synthetic
source and test-local deterministic codec/filter threading. Retained exact
receipt-byte parity checks; production rendering remains unchanged.

Verification: `python3 -m pytest -q tests/test_source_duration_repair_lab.py`
— 28 passed, 1 dependency deprecation warning. No full suite run. CI defines
no Python formatter or lint step. No dependencies changed.

_________________________________________________________________________________
time:      [04:00] [03-12-26]
agent:     [codex] [codex]
worktree:  [factory/463-claude-md-and-env-example-docume-e1ad34]
type:      [workflow]: Factory #463 / PR #503 conflict resolution
area:      [writing]

Resolved .env.example by preserving the PR's removal of unsupported Postiz
settings and its provider/integration documentation updates, while retaining
main's new CONTENT_LAB_PUBLIC_ORIGIN and CONTENT_LAB_SOURCE_IMPORT_HOSTS entries.
Verified the resolved file exactly equals the PR version plus those main-only
additions, parses as dotenv without duplicate assignments, and has no conflict
markers. Existing CLAUDE.md changes are untouched. AGENTS.md stays unchanged
because no runtime behavior, ownership, or operating contract changed.

Verification:
- `python3 -m pytest -q tests/test_no_production_host_guard.py::test_non_python_files_name_production_urls_only_when_allowlisted tests/test_setup_sh.py::test_repos_own_docs_match_script_start_command` — 2 passed.
- `git diff --check` and tracked-file conflict-marker scan — passed.
- CI has no formatter/lint for these documentation files. No dependency changes.

The sandbox refused git add because .git/index.lock is not writable; the file
contents are resolved and remain for AgentsWorld to stage and commit. No full
suite, push, PR edits, branch switch, or workflow changes.

_________________________________________________________________________________
time:      [04:54] [03-12-26]
agent:     [codex] [codex]
worktree:  [factory/463-claude-md-and-env-example-docume-e1ad34]
type:      [workflow]: Factory #463 / PR #503 review attempt 3
area:      [writing]

Confirmed the review finding against app.py, the ABN retirement contract and
the retired-path regressions. Removed the nonexistent agenticnews.py router
and its API prefix from CLAUDE.md's architecture and router table; retained
the active debug router. AGENTS.md stays unchanged because it already records
ABN's retirement and this correction changes no runtime or operating contract.

Verification:
- `python3.13 -m pytest -q tests/test_api404_retired_paths.py tests/test_no_production_host_guard.py::test_non_python_files_name_production_urls_only_when_allowlisted` — 25 passed.
- `git diff --check` — passed. No ABN references remain in CLAUDE.md.
- CI defines no formatter or lint check for these Markdown files. No new
  behavior, dependency changes, full suite, push, PR edits or workflow changes.
_________________________________________________________________________________

time: [05:29] [02-12-26]
agent: [codex] [codex]
worktree: [factory/39-strip-staging-group-forwarding-s-ae89bd]
type: [refactor]: Strip Telegram staging and forwarding
area: [backend]: Send-only sound assignments

Removed the staging, inventory, forwarding, page-topic and batch paths and their UI; sound assignments use the main send-only bot. Legacy config keys are retained and ignored, and sound-library refresh runs independently. Focused backend tests passed, as did the frontend build and 56 frontend unit tests. Full-suite and Playwright execution hit sandbox EPERM when binding loopback ports; no Railway configuration or live sends were changed.
_________________________________________________________________________________

## 2026-12-03 — Factory #513 conflict resolution

agent: grok (grok grok-4.7) on studio
worktree: factory/39-strip-staging-group-forwarding-s-ae89bd
run: content-posting-lab-513-713dd4 attempt 3

Resolved the merge of the staging-strip onto current main. Kept the removal of
staging, forwarding, inventory, page topics, batch sends and the sounds bot.
Kept main's API-key fetches (`fetchApiResponse`) and the schedule-timezone
date on sound-assignment messages. A missing zone still falls back to
America/New_York. Left `tests/test_migrate_abn_assets.py` deleted with the
ABN pipeline. No Railway settings, push or live send.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_sound_assignments_send.py tests/test_telegram_api.py tests/test_telegram_auth_and_send_confinement.py tests/test_telegram_bot_safety.py tests/test_telegram_config_locking.py tests/test_telegram_assign_pages.py tests/test_telegram_reset_defaults_locking.py tests/test_telegram_startup_unavailable.py tests/test_router_atomic_writes.py` — 136 passed, 1 warning in 8.60s. `npx tsc -b` in frontend passed. `npx vitest run src/pages/distribution/TelegramTab.test.tsx` — 2 passed. CI has no Python formatter or lint step. Full suite not run.
_________________________________________________________________________________

## 2026-12-03 — Factory #513 CI: retired pipeline forward cleanup

agent: grok (grok grok-4.7) on studio
worktree: factory/39-strip-staging-group-forwarding-s-ae89bd
run: content-posting-lab-513-713dd4 attempt 4

The regression gate's only new failure was
`tests/test_fsutil.py::test_pipeline_forward_uses_safe_helpers`. That check
still required `safe_unlink(tmp_path)` and `safe_rmtree(tmp_dir)` inside
`routers/pipeline.py` after `forward_r2_to_topic` was removed with the
Telegram forwarding subsystem. The test now keeps the ban on bare
`.unlink(missing_ok=True)` and `.rmdir()`, and requires those helpers only if
the handler, its `pipeline_fwd_` temp prefix, or the `/forward-to-topic` route
comes back. The other CI failures stay on the known-failure list (Christmas
catalog classification, the unused-provider lookup, the upload symlink case,
and the flaky capability snapshot prefix). No production code, CI workflow, or
known-failure allowance changed.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_fsutil.py tests/test_telegram_auth_and_send_confinement.py::test_retired_telegram_operations_are_unavailable tests/test_generation_moderation_retry.py::test_the_people_family_list_covers_the_whole_catalog 'tests/test_generation_moderation_retry.py::test_every_real_catalog_prompt_gets_person_wording_only_if_its_family_depicts_people[christmas_pov.v1.json-christmas-pov]' tests/test_dossier_ingredients.py::test_selected_version_ignores_an_unselected_model_option tests/test_upload_api.py::test_provider_receives_staged_original_bytes_not_retargeted_symlink tests/test_capability_job_snapshot_perf.py::test_capabilities_p95_p99_under_concurrent_writes tests/test_capability_job_snapshot_perf.py::test_capabilities_p95_p99_with_external_changes` — 34 passed, 3 failed, 1 warning in 8.86s. The 3 failures are the known Christmas catalog and unused-provider cases already listed in `tests/ci-known-failures.txt`. `tests/test_fsutil.py` passed, including `test_pipeline_forward_uses_safe_helpers`. The upload symlink case and both capability snapshot cases passed in this run. CI defines no Python formatter or lint step. Full suite not run.
_________________________________________________________________________________

## 2026-12-03 — Factory #513 CLAUDE.md conflict resolution

agent: grok (grok grok-4.7) on studio
worktree: factory/39-strip-staging-group-forwarding-s-ae89bd
run: content-posting-lab-513-713dd4 attempt 5

Resolved the three `CLAUDE.md` conflicts left after main moved ahead of the
staging-strip. Kept main's page-roster wording and the current router prefix
map (Control Plane, local worker, pages, pipeline). Kept this PR's removal of
staging, forwarding, schedule and inventory from the Telegram config, router
and distribution-tab descriptions, including sounds and playlists. No conflict
markers remain. No production code, dependency, or workflow change.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_no_production_host_guard.py::test_non_python_files_name_production_urls_only_when_allowlisted tests/test_setup_sh.py::test_repos_own_docs_match_script_start_command` — 2 passed, 1 warning in 0.24s. `git diff --check` on `CLAUDE.md` passed. CI defines no formatter or lint step for these Markdown files. Full suite not run.
time:      [12:41 UTC] [03-12-26]
agent:     [grok] [grok-4.7]
worktree:  [factory/522-agent-render-api-queue-a-local-c-1e594c]
type:      [feature]: Agent render API
area:      [backend]

Added an agent-scoped local render API for the HQ agent on the Studio.
`POST /api/agent/renders` queues a shot through the existing `generate_one`
path and only accepts catalog engines with `billing: local`. Status and list
routes report queued, running, done or failed, and `output_path` is the
absolute file on this machine. `X-Agent-Token` is checked with
`hmac.compare_digest` against `AGENT_RENDER_TOKENS` (503 when unset). The
browser `APP_API_KEY` neither grants nor blocks the routes. Each requester is
capped at `AGENT_RENDER_MAX_ACTIVE` (default 2) queued or running jobs and
`AGENT_RENDER_DAILY` (default 20) accepted jobs per UTC day. Every call
appends one line to `logs/agent_renders.jsonl` with no token or image bytes.
`scripts/agent_render.py` calls the routes on 127.0.0.1:8000.
`scripts/ocean_gate.sh` is the ssh forced command: it allows only
`agent_render.py submit|status|list` and the ComfyUI `launchctl kickstart`,
and refuses everything else. AGENTS.md documents the routes, env vars, caps
and the authorized_keys line.

Verification:
- `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_agent_renders.py` — 17 passed.
- `git diff --check` — passed. CI has no Python formatter or lint step. No dependency changes. Full suite not run.
_________________________________________________________________________________
time:      [13:16 UTC] [03-12-26]
agent:     [grok] [grok-4.7]
worktree:  [factory/522-agent-render-api-queue-a-local-c-1e594c]
type:      [fix]: Agent render paid fallback
area:      [backend]

Agent renders stay on local engines when `CONTENT_LAB_BACKEND_ORDER` is on.
`generate_one(..., local_only=True)` tells `providers/backend_order.py` to drop
every hosted backend for that request, including a saved hosted prediction, so
a down or failed ComfyUI render fails the job and never reserves or calls the
hosted twin. Other jobs still follow the order file's paid fallback.

Verification:
- `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_agent_renders.py tests/test_backend_order.py` — 77 passed.
- `git diff --check` — passed. CI has no Python formatter or lint step. No dependency changes. Full suite not run.
_________________________________________________________________________________

## 2026-12-03 — Factory #522 app.py conflict resolution

agent: grok (grok grok-4.7) on studio
worktree: factory/522-agent-render-api-queue-a-local-c-1e594c
run: content-posting-lab-522-1e594c attempt 3

Resolved the `app.py` API-key skip conflict left after main moved ahead of the
agent render API. Kept main's Telegram comment: the router can configure the
bot and send sound assignments, and `/api/telegram/*` stays behind the browser
key. Kept this PR's `/api/agent/` entry on `_AUTH_SKIP`, so `X-Agent-Token`
still admits agent renders when `APP_API_KEY` is set and the browser key
still does not. `/api/health`, `/api/miniapp/` and `/api/local-worker/` stay
exempt. No conflict markers remain. No dependency or workflow change.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_agent_renders.py tests/test_telegram_auth_and_send_confinement.py tests/test_local_worker_api_key.py` — 101 passed, 1 warning in 2.48s at 2026-12-03T13:23:28Z (HEAD aae08468277aeba8e9fc498620847e0e245f1bbc). CI defines no Python formatter or lint step. Full suite not run.
_________________________________________________________________________________

## 2026-12-03 — Factory #522 agent render body limit

agent: grok (grok grok-4.7) on studio
worktree: factory/522-agent-render-api-queue-a-local-c-1e594c
run: content-posting-lab-522-1e594c attempt 4

`POST /api/agent/renders` was buffering the whole upload with `request.body()`
before the 40,000,000-byte check, so an authenticated caller could exhaust
memory before the route returned 413. The same full read happened when the
requester was already over a cap, because those checks run after the body is
in memory. The route now counts `request.stream()` and stops as soon as the
next chunk would pass the limit. A Content-Length that already declares a
larger body is refused before the stream is opened. A body that fits is still
accepted, and a normal over-cap request is still 429.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_agent_renders.py` — 25 passed, 1 warning in 1.58s at 2026-12-03T13:47:20Z (HEAD c411e7edf81581e7298e42535113fce473825250, dirty). `git diff --check` passed. CI defines no Python formatter or lint step. No dependency changes. Full suite not run.
_________________________________________________________________________________
time: [07:13] [03-12-26]
agent: codex (codex)
worktree: factory/457-disabling-or-changing-the-telegr-5b504d
type: [workflow]: Issue #457 / PR #509 conflict resolution
area: [review]

Resolved both `AGENTS.md` conflicts, preserving main's slideshow verification
and intentional ABN/Editor Bay retirement alongside the PR's Telegram scheduler
contract and verification command. Existing behavior and tests were unchanged.

Verification: `python3.13 -m pytest -q tests/test_slideshow_upload_cleanup.py tests/test_slideshow_upload_limits.py tests/test_telegram_schedule.py tests/test_telegram_api.py`
— 47 passed in 89.32s. Conflict-marker and whitespace checks passed. CI defines
no Python/Markdown formatter or lint step; no dependencies changed. Full suite
not run. Sandbox read-only `.git` prevented staging the resolved file.

_________________________________________________________________________________
time: [07:41] [03-12-26]
agent: codex (codex)
worktree: factory/457-disabling-or-changing-the-telegr-5b504d
type: [workflow]: Issue #457 / PR #509 review attempt 3
area: [review]

Confirmed the scheduler finding. Changed schedules now calculate their target
from the previous poll's instant in the new timezone, retaining a run that
became due during sleep. Disabled schedules still stop dispatch; times already
past at the previous poll remain scheduled for tomorrow. Regression cases cover
crossed and exact boundaries, timezone edits, midnight, past targets and no
immediate duplicate dispatch. Updated AGENTS.md's scheduler contract; CLAUDE.md
stays unchanged because its guidance and architecture are unaffected. No root
README.md or child devlog exists for these paths.

Verification:
- Before the fix, `python -m pytest -q tests/test_telegram_schedule.py -k due_between_polls` reproduced four failures; the past-target case passed.
- `python -m pytest -q tests/test_telegram_schedule.py tests/test_telegram_api.py` — 40 passed in 106.54s on Python 3.13.16.
- `python -m py_compile telegram_bot.py tests/test_telegram_schedule.py` and `git diff --check` — passed.
- CI defines no Python formatter or lint check. No dependencies changed. GitHub CI failure details were unavailable because `gh pr checks` returned HTTP 401.

No full suite, branch switch, push, PR edits or workflow changes.

_________________________________________________________________________________
time: [08:18] [03-12-26]
agent: codex (codex)
worktree: factory/457-disabling-or-changing-the-telegr-5b504d
run: content-posting-lab-457-5b504d attempt 4
type: [workflow]: Issue #457 / PR #509 conflict resolution
area: [review], [testing]

Resolved all conflicts in `routers/telegram.py` and `telegram_bot.py`, preserving
main's #513 retirement of staging, forwarding and the daily scheduler. Restoring
the incoming scheduler would violate the send-only contract and existing safety
tests. Adapted #457's regressions to prove that legacy schedule changes cannot
start background work or send messages, including bot replacement, and that
valid and malformed updates to the retired schedule route leave config bytes
unchanged. Explicit sound assignments keep using the main bot.

Removed the superseded scheduler contract from AGENTS.md and updated its focused
verification command. CLAUDE.md stays unchanged because its send-only contract
is current. No root README or child devlog exists for these paths. This ledger
entry stays in the supplied working copy per this factory run's scope.

Verification: `python3.13 -m pytest -q tests/test_telegram_schedule.py tests/test_telegram_api.py tests/test_telegram_bot_safety.py tests/test_telegram_auth_and_send_confinement.py tests/test_sound_assignments_send.py`
— 127 passed in 70.28s on Python 3.13.16.
`python3.13 -m py_compile routers/telegram.py telegram_bot.py tests/test_telegram_api.py tests/test_telegram_schedule.py`
and `git diff --check` passed; no conflict markers remain. CI defines no Python
formatter or lint step. No dependencies changed. Full suite not run. No staging,
commit, branch switch, push, PR edits, merge or workflow changes.

_________________________________________________________________________________

## 2026-12-03 — Factory #527 Control Plane router split

agent: codex (codex) on studio
worktree: factory/527-backend-split-routers-control-pl-6b5c42
run: content-posting-lab-527-6b5c42 attempt 1

Moved jobs, artifacts, roster and format discovery, source intake, and
maintenance into five routers under the existing Control Plane prefix. Shared
job storage, inventory, media helpers, and render runners now have separate
service modules. The original module retains supply discovery, source-cut
planning and execution, the paid submission gate, and a live import surface
for existing callers and tests.

Compared the mounted OpenAPI document with HEAD and verified all 16 operations,
including route order. Compilation and whitespace checks passed. CI defines no
Python formatter or lint step.

Verification commands and results

```sh
/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q --tb=short tests/test_control_plane_capability_auth.py tests/test_control_plane_roster.py tests/test_control_plane_jobs.py tests/test_control_plane_key_lookup.py tests/test_control_plane_source_imports.py tests/test_control_plane_source_execution.py tests/test_control_plane_dossier_execution.py tests/test_control_plane_slideshow_execution.py tests/test_media_retention_remedy.py tests/test_production_image_imports.py tests/test_source_cut_path_census.py tests/test_generation_budget.py tests/test_generation_budget_outbound_census.py tests/test_pool_bootstrap_capabilities.py tests/test_visual_admission.py tests/test_no_silent_zero_plan.py
# 528 passed, 88 subtests passed, 1 warning

/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q --tb=short tests/test_{capability_job_snapshot,capability_job_snapshot_cache_key,job_store_compaction,media_retention_killswitch,generation_restart_recovery,slideshow_runner_ownership,truck_recovery_runner_ownership,source_runtime_startup,source_runtime_overlap,visual_admission_sweep_failures,source_byte_facts,job_token_rotation,control_plane_external_pages}.py
# 293 passed, 1 warning
```
time: [09:31] [03-12-26]
agent: ocean-claude (ocean-claude)
worktree: factory/528-docs-claude-md-is-from-april-and-090b26
run: content-posting-lab-528-090b26 attempt 1
type: [docs]: Issue #528 current agent guide
area: [docs], [testing]

CLAUDE.md is now a short current guide (last updated 2026-12-03) that points to
AGENTS.md and lists the run, test, deploy, routing and hard rules. The April
CLAUDE.md is kept verbatim as docs/claude-md-2026-04-archive.md, allowlisted in
the production-host guard as a dated archive. AGENTS.md opens with a one-page
"Start here" summary covering what the Lab does, its main parts, run, test,
deploy and the logs and alerts. Its ownership, local-contract and verification
sections stay in place because agents load that file as their rules.

Verification: `python3 -m pytest -q tests/test_agent_guide_docs.py tests/test_setup_sh.py tests/test_no_production_host_guard.py`
— 37 passed. `git diff --check` passed. No code, workflow, dependency or lockfile
changes. CI defines no Python formatter or lint step for these files. No commit,
push, PR or label edits.

_________________________________________________________________________________

## 2026-12-03 — Factory #526 local-worker queue status line

agent: grok (grok grok-4.7) on studio
worktree: factory/526-ops-local-comfyui-worker-queue-h-56a51d
run: content-posting-lab-526-56a51d attempt 1

The local ComfyUI hand-off queue now logs one status line on each claim and
each busy check-in: `local-worker live/cap, queued N, oldest pending <age>,
last wake <time>`. Cap is 1. `GET /api/local-worker/status` (worker key)
returns those numbers. When the worker is free and the oldest waiting job is
older than 15 minutes, the line ends with `, STUCK` and one `ALERT local-worker`
is logged for that episode, the same ALERT path the other lab alerts use.
`/api/ready` includes `local_worker` when `LOCAL_WORKER_KEY` is set.
`/api/health` does not. A stuck line does not fail readiness.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_local_worker_status.py tests/test_local_worker.py tests/test_local_render_order.py tests/test_local_worker_api_key.py` — 59 passed, 1 warning in 6.07s at 2026-12-03T15:25:53Z. `git diff --check` passed. CI defines no Python formatter or lint step. No dependency changes. Full suite not run.
time: [10:41] [03-12-26]
agent: codex (codex)
worktree: factory/525-cleanup-move-old-review-reports-f9f518
run: content-posting-lab-525-f9f518 attempt 1
type: [cleanup] Issue #525

Removed the obsolete review report, PenPal/Twin scratch reports, and
unreferenced visual-admission evidence. The checkout app serves the relocated
[font preview](docs/font_preview.html) at `/font-preview`. The render tests and
visual-admission review reference the retained clip and HTTP receipt under
`docs/visual-admission-evidence/`. Both moved evidence files match their
original Git blobs.

```sh
/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q \
  tests/test_font_static_headers.py::test_real_app_serves_font_preview_from_docs \
  tests/test_post_render.py::test_page_frame_letterboxes_the_centred_band_in_plain_black \
  tests/test_post_render.py::test_absent_and_vertical_frame_render_identical_final_bytes
```

Six tests passed. `git diff --check` passed. The CI workflow has no formatter or
lint step for the changed files.

_________________________________________________________________________________

## 2026-12-03 — Factory #488 QA gate real-body evidence

agent: grok (grok grok-4.7) on studio
worktree: factory/488-expose-missing-qa-gate-real-body-01528f
run: content-posting-lab-488-01528f attempt 1

The lead's 11-18 hand-reviewed QA bodies are not in this checkout, so they
stay out of git. `tests/test_qa_gate_real_bodies.py` collects that comparison
under the `qa_gate_real_bodies` marker and the `lead_body_rows` fixture.
Unset, the comparison skips and names the command. Selecting the marker
without `QA_GATE_REAL_BODIES_TSV` fails. A configured TSV that is missing,
empty, unreadable, or names a missing video fails and names the path.
AGENTS.md records the command. Synthetic lavfi clips stay in the other QA
gate tests.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_qa_gate.py tests/test_qa_gate_stutter.py tests/test_qa_gate_wiring.py tests/test_qa_gate_generation_wiring.py tests/test_qa_gate_heal_preset.py tests/test_qa_gate_real_bodies.py` — 113 passed, 1 skipped, 1 warning in 225.41s at 2026-12-03T16:41:03Z (HEAD 4ec1ac4, dirty). The skip is the opt-in comparison. No lead-labeled TSV was on this machine, so that command was not run against a corpus. `git diff --check` passed. CI defines no Python formatter or lint step. No dependency changes. Full suite not run.

_________________________________________________________________________________

## 2026-12-03 — Factory #488 real-body marker is an explicit opt-in

agent: grok (grok grok-4.7) on studio
worktree: factory/488-expose-missing-qa-gate-real-body-01528f
run: content-posting-lab-488-01528f attempt 2

An unset `QA_GATE_REAL_BODIES_TSV` now fails the lead-body comparison only when
the mark expression selects that test because it carries `qa_gate_real_bodies`.
An unrelated exclusion such as `-m 'not slow'` matches the test without asking
for the external corpus, so that run skips and names the opt-in command.
Selecting `-m qa_gate_real_bodies`, or an expression that needs the marker,
still fails when the variable is unset. A configured missing, empty, or
unreadable TSV, or a missing referenced video, still fails and names the path.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_qa_gate_real_bodies.py` — 27 passed, 1 skipped, 1 warning in 11.47s, checked at 2026-12-03T19:34:16Z (HEAD 562b4f9, dirty). The skip is the opt-in comparison on a plain run of the file. `QA_GATE_REAL_BODIES_TSV` was unset, so the documented corpus command was not run. `git diff --check` passed. CI defines no Python formatter or lint step. No dependency changes. Full suite not run.

_________________________________________________________________________________

## 2026-12-03 — Factory #487 portable HDR and SDR probe fixtures

agent: grok (grok grok-4.7) on studio
worktree: factory/487-make-hdr-and-sdr-probe-path-fixt-cef613
run: content-posting-lab-487-cef613 attempt 1

Probe-path SDR and HLG checks now use four committed lavfi clips in
`tests/fixtures/real/` (plain BT.709, BT.2020 primaries with BT.709 transfer,
incomplete metadata, and a complete HLG tuple). Those clips are synthetic
tagged media. The three older partial and mixed clips stay re-tagged SDR
footage. The real PQ master excerpt stays out of git. Its test skips unless
`HDR_FIXTURES_DIR` is set, and a set directory that is missing a required
file fails instead of skipping. `tests/fixtures/real/README.md` records the
tuples, the lavfi commands, and the stream-copy command for the master.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_hdr_color_matrix.py tests/test_ffmpeg_cc.py tests/test_ffmpeg_encode_timeout.py` — 275 passed, 1 skipped, 1 warning in 23.46s at 2026-12-03T20:38:59Z (HEAD 157db60, dirty). The skip is the unset PQ master opt-in. `git diff --check` passed. CI defines no Python formatter or lint step. No dependency changes. Full suite not run.

## 2026-12-03 — Factory #485 captured source-regeneration authority is opt-in

agent: grok (grok grok-4.7) on studio
worktree: factory/485-make-captured-source-regeneratio-e67390
run: content-posting-lab-485-e67390 attempt 1

The captured a323 parent and its registered recipe are not in this checkout
(`/tmp/warner-real-parent-source-authority-1021.json` and the recipe file are
absent, and `CONTENT_LAB_CAPTURED_PARENT_AUTHORITY` was unset), so they stay
out of git. `tests/test_slot_source_regeneration.py` loads that pair through
the `captured_parent_authority` marker and the `real_authority` fixture.
Unset, the retired-master and foreign-page checks skip and name the command.
Selecting the marker without the directory fails. A configured directory that
is missing, not a directory, or missing either `parent-source.json` or
`registered-recipes.json` fails and names the path. A present pair must bind
the parent `cpl-dc0287c3a8d95056`, one matching registered record, and a
resolvable intent. A loader stand-in proves that binding and does not pass
the captured checks. AGENTS.md records the command.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_slot_source_regeneration.py` — 65 passed, 2 skipped, 1 warning in 42.10s, checked at 2026-12-03T20:42:49Z (HEAD 157db60, dirty). The two skips are the captured checks; their skip text names the opt-in command. No capture directory was on this machine, so that command was not run against production records. `tests/test_agent_guide_docs.py` passed in the same check (3 passed). `git diff --check` passed. CI defines no Python formatter or lint step. No dependency changes. Full suite not run.
_________________________________________________________________________________

## 2026-12-03 — Factory #434 scrambler history stops filling with released rows

agent: grok (grok grok-4.7) on studio
worktree: factory/434-the-remix-engine-s-history-file-ff77c3
run: content-posting-lab-434-ff77c3 attempt 1

Scrambler ON enqueue now prunes the shared history ledger. Fully released
jobs the job store no longer holds drop their rows after the job id is
recorded under `releasedJobs`, so replay and render still refuse them. A
released job the store still has keeps its cut-0 tombstone, so
`assert_existing_jobs` still sees a row. Reserved and rendered rows stay,
including a released sibling of a rendered cut. A ledger already over the
row cap is read, pruned, and saved only when the stored ids still have rows
and the remainder fits. A page that keeps falling back to a plain cut logs
`ALERT scrambler-fallback` once per episode, immediately when the reason is
a history capacity error. The per-job `scrambler_fallback_plain` warning is
unchanged.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_scrambler_release_contract_independent.py tests/test_scrambler_fallback_alert.py tests/test_scrambler_executor_behavior.py::test_on_enqueue_without_originality_feed_plans_plain_and_reserves_nothing tests/test_scrambler_executor_behavior.py::test_on_enqueue_with_missing_page_handle_plans_plain tests/test_scrambler_preflight_origins.py::test_unmapped_master_plans_plain_and_logs_why` — 29 passed, 1 warning in 0.99s at 2026-12-03T21:35:10Z (HEAD c4b2f57, dirty). `git diff --check` passed. CI defines no Python formatter or lint step. No dependency changes. Full suite not run.


## 2026-12-03 — Factory #486 portable finished-clip probe

agent: grok (grok grok-4.7) on studio
worktree: factory/486-make-finished-clip-probe-and-int-557394
run: content-posting-lab-486-557394 attempt 1

Real ffprobe, ordinal intake, authenticated download and readback now use the
committed silent clip `tests/fixtures/finished-clips/silent-h264-1080x1920-6s.mp4`
(sha256 `700bc7eae8a141540699e90c79e3910e7f2e585a0d38e5f48d2cef6939309115`,
1080x1920 H.264, six seconds, no audio). That file is synthetic. It is not
booked custody body `3fc6a5414216274fc6bc0d8eb78757516782f453e4120356379fbb0344779a43`,
and a passing probe of it does not prove those bytes. The custody check remains
`test_booked_custody_clip_matches_its_sha` under the `finished_clip_custody`
marker. Unset, it skips and names the command. When `FINISHED_CLIP_CUSTODY_DIR`
is set, a missing directory, a missing clip, an unreadable clip, or any other
bytes fail. Selecting the marker without the variable fails. An unrelated
exclusion such as `-m 'not slow'` still skips. AGENTS.md records the command.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_finished_clips.py` — 41 passed, 1 skipped, 1 warning in 12.13s, checked at 2026-12-03T20:35:34Z (HEAD 157db600d005050de80d7105e205f30c60e3a474, dirty). The skip is the opt-in custody check. `FINISHED_CLIP_CUSTODY_DIR` was unset, so the documented custody command was not run against a custody clip. `git diff --check` passed. CI defines no Python formatter or lint step. No dependency changes. Full suite not run.

## 2026-12-03 — Factory #486 / PR #540 conflict resolution

agent: grok (grok grok-4.7) on studio
worktree: factory/486-make-finished-clip-probe-and-int-557394
run: content-posting-lab-486-557394 attempt 2

Resolved the merge of the portable finished-clip probe onto current main.
Kept main's `captured_parent_authority` marker and its AGENTS.md command.
Kept this PR's `finished_clip_custody` marker and its AGENTS.md command for
the committed silent fixture. No conflict markers remain. No production
behavior, dependency, or workflow change.

Verification: `/Users/rt-studio-mac/dev/content-posting-lab/.venv/bin/python -m pytest -q tests/test_agent_guide_docs.py tests/test_finished_clips.py::test_the_opt_in_marker_is_registered tests/test_finished_clips.py::test_the_custody_command_is_documented tests/test_slot_source_regeneration.py::test_the_opt_in_marker_is_registered tests/test_slot_source_regeneration.py::test_the_captured_parent_command_is_documented tests/test_qa_gate_real_bodies.py::test_the_opt_in_marker_is_registered tests/test_qa_gate_real_bodies.py::test_the_real_body_command_is_documented tests/test_hdr_color_matrix.py::test_the_pq_master_command_is_documented tests/test_no_production_host_guard.py::test_non_python_files_name_production_urls_only_when_allowlisted` — 11 passed, 1 warning in 0.24s at 2026-12-03T21:49:48Z (HEAD 5e090b16baea7e624f4acf48ac9e9d882d9b0629, dirty). `git diff --check` on AGENTS.md and pytest.ini passed. CI defines no formatter or lint step for these files. Full suite not run.
time: [17:55 EST] [03-12-26]
agent: claude (opus-5.5)
worktree: fix/lab-main-red-tests
type: [bug-fix] the six red tests on main; people-free catalog families named in code
run: content-posting-lab-538 (replaces this PR's earlier entries, which described word rules it no longer has)

Two code bugs and four test bugs made six tests red on main. Code: the
moderation people check read "shot from an adult's eye level" and "no ...,
visible people" in the Christmas POV prompts as a visible person, so that
people-free family got person wording on retries; and dossier ingredients
raised KeyError for an unknown provider. Tests: the upload test asserted one of
two real refusal messages that depends on file identity; the snapshot perf test
ran 64 reader threads on a 2-vCPU runner; the late-retry test released before
the join it checks; the catalog family list missed christmas-pov. Their four
entries leave tests/ci-known-failures.txt.

The first fix taught the text rule two "nobody in frame" exceptions (camera
vantage, exclusion list). Four cold reviews kept finding visible people those
word rules hid ("look from a woman standing in the foreground", "walking past
carolers", "no actors, real people"). So the text rule is back to main's, and
`moderation_retry.PEOPLE_FREE_FAMILIES` (christmas-pov) names the families
whose retries never get person wording; the runner passes the recipe family.
A test checks each listed family against the catalog. A retry already reserved
with person wording keeps that prompt on resume, so its paid prediction is
still polled; a hash matching neither prompt is still
prompt_plan_authority_mismatch.

Verification: `pytest -q tests/test_generation_moderation_retry.py` on the Studio, red before and green after (counts in the PR). Full suite: tools/ci_gate.py on the Studio, see the PR.

## 2026-12-03 — Factory #544 sound sync reads Notion data sources

agent: ocean-claude (Ocean claude-code/claude-sonnet-5-5) on local
worktree: factory/544-sound-sync-read-the-notion-campa-71f68b
run: content-posting-lab-544-71f68b attempt 1

`services/notion.py` `fetch_campaigns_with_sounds()` now lists the campaigns database's data sources (shared `services.notion_pages._data_source_ids`, which takes an optional database id and headers), keeps only sources whose `TikTok Sound Link` property is a url column, and queries each with `POST /data_sources/{id}/query` under Notion-Version 2025-09-03. Filter, pagination and parsing are unchanged. No matching source or any failed read raises; no empty or partial list is returned. Page writes are unchanged.

Verification: `python3 -m pytest -q tests/test_notion_sounds_data_sources.py tests/test_notion_pages_data_sources.py` — 9 passed. No live Notion calls. Full suite not run.
## 2026-12-04 — Factory #430 B9 review fixes: Worker consumer pin, sourced-family source intake

agent: ocean-claude (Ocean claude-code/claude-sonnet-5-5) on local
worktree: studio/b9-one-engine-list
run: content-posting-lab-430-d439f7 attempt 4

`tests/test_artist_carousel_format.py` now checks the unmodified
`/v1/format-contracts` response, engine list included, against a new vendored
Worker closure `tests/fixtures/worker-main-2e76eb28/` (rotational-posting-agent
main 2e76eb28, which has rpa#1562 and accepts `contentEnginesVersion` /
`engines`), and runs that Worker's `loadFormatAuthority` to recompute the
engine-list hash. The older `worker-live-a963a12d` pin stays for the
dossier-ingredients test. Source-link intake admits any engine in the sourced
family instead of only `sourced_video` and keeps the page's engine on the
import job.

Verification: `pytest -q tests/test_artist_carousel_format.py tests/test_control_plane_source_imports.py tests/test_content_engines.py tests/test_agent_guide_docs.py`. No dependency changes. Full suite not run.
_________________________________________________________________________________
