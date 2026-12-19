# Content Lab Devlog

## Start here (one page)

**What the Lab does.** It produces the short-form video that Rising Tides' posting
fleet distributes: AI generation (paid hosted providers plus an operator-owned local
ComfyUI), source-video cutting, caption banks and burn-in, prepared final renders,
slideshow and recreate workflows, and the Control Plane API that Dossier, recipes
and jobs go through. It runs on Railway with state on a mounted volume.

**Main parts.**

| Where | What |
|---|---|
| `app.py`, `main.py` | FastAPI app, router registration, lifespan. `main.py` is the entrypoint (one worker). |
| `routers/` | HTTP surface. `control_plane*.py` is the Control Plane API; `video.py`, `agent_renders.py`, `local_worker.py` are generation. |
| `services/` | Business logic: job store and budget ledger, source cutting, post rendering, retention, Telegram/roster data. |
| `providers/` | Generation backends and `backend_order.json` (which backend serves a job). |
| `recipes/`, `contracts/` | Recipe and format definitions and vendored contracts. |
| `frontend/` | React + Vite UI, built into `frontend/dist`, served by the same process. |
| `scripts/`, `burn_server.py`, `telegram_bot.py` | Worker and gate scripts; the port-8002 Burn runtime; the send-only bot. |

**Run.** `python app.py` (port 8000). For the UI with hot reload, run
`cd frontend && npm run dev` (port 5173, proxies `/api`). Needs `ffmpeg`, `yt-dlp`
and `tesseract` on PATH. Keys come from `.env`; see `setup.sh` and the Environment
section of `CLAUDE.md`.

**Test.** Run the narrowest file that covers your change, for example
`pytest -q tests/test_<area>.py`. The "Verification" section below lists the
focused commands per area. CI runs the ordinary offline backend suite through
`python tools/ci_gate.py` on every PR and push to main. The capability
performance file runs separately, nightly and on manual dispatch
(`.github/workflows/capabilities-performance.yml`), with `LAB_PERF_LATENCY=1`
in one continue-on-error step, so all of it is advisory (report-only, with a
`::warning::` annotation) on GitHub-hosted runners until #539 moves it onto
our own runners. Run it by hand on a PR that touches the capability snapshot.
The backend check requires only the ordinary backend suite to pass. For a
PR that only changes `.github/`, CI skips ordinary backend pytest. Run suites
through CI on the shared machine. Frontend: `npm run test` in `frontend/`. Add
`npm run build` before `tests/test_no_shipped_default_password.py`.

**Deploy.** Railway builds the `Dockerfile` (`CMD ["python", "main.py"]`, volume at
`/app/projects`). The Dockerfile copies explicit paths: a new backend module or
directory must be added to its `COPY` lines, and the build's `python -c "import app"`
smoke check must pass. Procfile and `railway.toml` also start `python main.py`. Production:
`https://risingtides-content-lab-production.up.railway.app`. After deploy, check `/api/health`.

**Logs and alerts.**

- Python logs go to the service's stdout (Railway service logs). Alert lines start
  with `ALERT`, for example `ALERT-LABJOBSTORE`, `ALERT backend-order`, `ALERT pool-supplied-pages`.
  Search for `ALERT` first.
- `/api/debug/logs`, `/api/debug/errors` and `/api/debug/health` read an in-memory
  ring buffer. It is lost on restart.
- `/api/health` is the anonymous liveness and integrity probe. It never reports
  exact budget or spend.
- Audit files: `logs/agent_renders.jsonl` and `logs/ocean_gate.jsonl` (both gitignored).

**Where the history is.** Dated architecture and the former CLAUDE.md are in
`docs/claude-md-2026-04-archive.md`. Log meaningful work as one new file in
`events/`, named `events/YYYY-MM-DD-HHMM-<branch-slug>.md`, with the same fields
as today (time in 24-hour `HH:MM`, agent, worktree, type, area). The root
`events.md` and existing files in `events/` are history. Never edit, append to
or delete them. Read the log as `events.md` first, then `events/` in filename
order. The sections below are the current contracts and verification commands;
read the relevant one before changing a service.

## Purpose

- Owns the Content Lab generation, source clipping, caption-bank, visual render,
  and asset preparation services used before distribution.

## Ownership

- `providers/comfyui.py` owns local, unpaid generation on an operator-owned
  ComfyUI server named by `COMFYUI_URL` (for example the studio Mac). The
  `local-h3` and `local-h3-vertical` engines build a MiniMax H3 first/last-frame
  graph (picture only) and the `local-wan-t2v` / `local-wan-i2v` engines a Wan
  2.2 14B graph. `local-h3` mirrors Hailuo: it always renders 16:9, belongs to
  `FORCE_LANDSCAPE` (built from each catalog entry's `landscape_master` flag, so
  a new engine opts in without editing a list of ids), and feeds the
  dual/triptych/both multi-crop pipeline;
  `local-h3-vertical` renders native 9:16. Each
  run uploads any start or end image, submits to `/prompt`, polls `/history`
  and hands `generate_one` the server's `/view` URL. A catalog entry is free only
  when it declares `billing: local`; `generation_budget.is_local_provider` is the
  single test, so those engines skip the reservation check and the debit and
  keep working under the zero-budget emergency stop. Every other provider stays
  paid and fail-closed. A prompt that ComfyUI no longer lists as running or
  pending and never reached history (cancelled, or the server restarted) fails
  the job at once. One process sends a server one render at a time
  (`_ServerGate`), so `COMFYUI_TIMEOUT_SECONDS` bounds a render and not its
  time in line, and posts `/free` before a job whose model differs from the
  previous one. ComfyUI otherwise keeps every loaded model: on the 512 GB
  studio Mac H3 holds about 186 GB and each Wan pair about 120 GB, and holding
  all three got the server killed by the OS (jetsam) mid-render. Waiting jobs
  are let in batch order, not first-come-first-served
  (`services/local_render_order.py`, used by both the gate and the worker
  queue's `claim`): the oldest job for the already-loaded model goes next, and
  the server switches only when that model has nothing queued or another job
  has waited `LOCAL_BATCH_MAX_WAIT_SECONDS` (default 30 min; 0 = oldest first).
  Local generations from `/generate` take `_local_gen_semaphore`
  (`LOCAL_GEN_MAX_PENDING`, default 60), never the paid providers' 10 shared
  slots. Local jobs use the entry's `stuck_timeout_secs` instead
  of the 20-minute watchdog. Control Plane can use a local engine when an
  operator explicitly includes it in the pinned prompt catalog with a
  compatible method and zero cost. Bundled recipes keep their existing provider
  selections. Local jobs bypass the paid ledger and Replicate retries.
  On Apple silicon the ComfyUI server must be started with
  `--use-pytorch-cross-attention`: its default sub-quadratic attention and
  `--use-split-cross-attention` both return wrong values past roughly 20k
  tokens with H3's 56 heads, which renders any 768p clip longer than about two
  seconds as noise. PyTorch attention was measured correct to 110k tokens.

- `services/local_worker_queue.py` and `routers/local_worker.py` own the reverse
  path for a deployment that cannot reach the ComfyUI server. With
  `LOCAL_WORKER_KEY` set and no `COMFYUI_URL`, the local engines queue each
  generation in memory; `scripts/local_comfy_worker.py`, run beside ComfyUI,
  long-polls `POST /api/local-worker/claim`, renders with
  `providers.comfyui.run_on_server` and uploads the MP4 to
  `/api/local-worker/jobs/{id}/result`. The worker makes outbound requests
  only. Every route needs `X-Worker-Key` (503 when the key is unset, 401 on a
  mismatch) and every job route the per-claim `X-Claim-Token` (409 otherwise),
  so a stale worker cannot finish a job it no longer holds. The worker receives
  only the whitelisted request fields. Uploads are byte-bounded by
  `CONTENT_LAB_PROVIDER_DOWNLOAD_BYTES`, must be ISO media, and are moved, not
  re-downloaded, by `generate_one`. Unclaimed jobs check pool liveness.
  Claimed jobs expire when their own worker stops heartbeating for
  `WORKER_STALE_SECONDS` or the render outlasts `COMFYUI_TIMEOUT_SECONDS`
  from its claim. Each claim and each busy check-in logs one line,
  `local-worker <live>/<cap>, queued <n>, oldest pending <age>, last wake <time>`.
  Live is a job this worker is rendering and cap is 1. Queued is jobs still
  waiting. Last wake is that check-in. `GET /api/local-worker/status` uses the
  same worker key and returns those numbers. The worker is free when it is
  online, not marked busy, and not rendering. When it is free and the oldest
  waiting job is older than 15 minutes, the line ends with `, STUCK` and one
  `ALERT local-worker` is logged for that episode. That `ALERT` prefix is the
  Slack/Telegram path the other lab alerts already use. A later wake that is
  not stuck arms the alert again. `/api/ready` includes `local_worker` with
  the same numbers when `LOCAL_WORKER_KEY` is set and omits it when the key
  is unset. A stuck line does not by itself fail readiness. `/api/health`
  stays anonymous and does not include the queue. A restart drops queued hand-offs. Explicit local Generate
  requests use a separate one-job permit from paid Generate requests. Concurrent
  result uploads use independent spool files. Only the winning result is handed
  to the waiting job.

- `routers/agent_renders.py` and `services/agent_renders.py` own the agent
  render API used by the HQ agent on the Studio. `POST /api/agent/renders`
  queues one shot (`engine`, `prompt`, optional `params`, `start_image`,
  `end_image`, `name`, and a required `reason`) through the existing
  `generate_one` / ComfyUI path. Only a catalog engine with `billing: local`
  is accepted; paid providers are refused. The accepted job is local-only
  through backend selection: with `CONTENT_LAB_BACKEND_ORDER` on, a down or
  failed ComfyUI render fails the job and never reserves or calls the hosted
  twin, including a saved hosted prediction. `GET /api/agent/renders/{id}`
  reports `state` (`queued`, `running`, `done` or `failed`), `error`,
  `output_path` (the absolute file on this machine), `started_at` and
  `finished_at`. `GET /api/agent/renders?requester=` lists that requester's
  recent jobs and refuses a requester that does not match the token.
  Auth is the `X-Agent-Token` header, checked with `hmac.compare_digest`
  against `AGENT_RENDER_TOKENS` (`requester=token,...`). Unset, blank or
  malformed tokens answer 503. The browser `APP_API_KEY` neither grants nor
  blocks these routes. Each requester may have at most
  `AGENT_RENDER_MAX_ACTIVE` (default 2) queued or running jobs and
  `AGENT_RENDER_DAILY` (default 20) accepted jobs per UTC day; either limit
  answers 429. The POST body is counted as it arrives and refused at
  40,000,000 bytes, before any further byte is buffered, including when the
  requester is already over a cap. The daily count is the day's `accepted` lines in
  `logs/agent_renders.jsonl`, so a restart does not reset it. ComfyUI's
  `_ServerGate` still runs one render at a time per server. Every call
  appends one JSON line to that log (`requester`, `engine`, `reason`, `id`,
  `result`) and never the token or image bytes. Job status itself is in
  memory; a restart drops it, and the rendered file stays where it was.
  `scripts/agent_render.py submit|status|list` calls these routes on
  `http://127.0.0.1:8000` (override with `AGENT_RENDER_URL`) using
  `AGENT_RENDER_TOKEN` and `AGENT_RENDER_REQUESTER`, and `--json` prints the
  response body. `scripts/ocean_gate.sh` is the Studio ssh forced command.
  The authorized_keys line is
  `command="/absolute/path/to/content-posting-lab/scripts/ocean_gate.sh",restrict`
  followed by the agent's public key. The gate allows only
  `python3 <repo>/scripts/agent_render.py submit|status|list ...` (or that
  script path with no interpreter prefix) and
  `launchctl kickstart -k gui/<this ssh user's uid>/com.risingtides.comfyui`.
  Anything else is refused, without a shell, and appended to
  `logs/ocean_gate.jsonl`.

- `providers/backend_order.py` and `providers/backend_order.json` own which
  backend serves a generation. Off by default: with `CONTENT_LAB_BACKEND_ORDER`
  unset every job uses exactly the provider it asked for. Production therefore
  reports `generate_path.default_engine: replicate` until an operator turns ordering on.
  With it `on` (or set to another order file), `generate_one` walks the first
  chain naming the requested provider: a `billing: local` engine is tried only when its ComfyUI
  `/queue` answers within `local.probe_timeout_s` with fewer than
  `local.max_queue` jobs (counting this process's jobs waiting for the render
  lock), or, in worker mode, when a worker checked in within
  `WORKER_STALE_SECONDS`, is not busy, and the hand-off line is short. A worker
  whose ComfyUI is rendering someone else's job (or whose load is over
  `LOCAL_WORKER_MAX_LOAD`) checks in with `claim?busy=true` and takes nothing;
  an unclaimed hand-off gives up after `local.claim_timeout_s`. A down, busy or
  failed local engine falls to the next entry, except that a job which asked
  for a local engine waits in that engine's line when it is only busy
  (`local.overflow: wait`, the default; clips are rendered ahead of need, so a
  full Studio queue never buys paid renders) and gets no claim timeout; only
  `local.overflow: hosted` lets it overflow to paid. With `local.paid_fallback: false`
  (Studio only) a chain naming a local engine never reaches its paid entry: the
  job is served locally, waits in line, or fails when the Studio is down or the
  render fails. An agent render sets that same local-only stop on the one
  request, so it fails the same way even when `paid_fallback` is true.
  Providers with no local twin (Hailuo, FLUX stills, P-Video,
  Grok) are unaffected. A request shape the local engine
  refuses (`ValueError`) skips it quietly. A chain holds at most one paid
  provider, after every local one, and a paid failure ends the job as before, so
  one job makes at most one paid request plus that provider's own retries. A
  paid substitute the caller did not reserve is priced from the same request
  and debited under `<job id>:fallback:<provider>`, so a retry of the job never
  reserves twice and the zero-budget stop holds. A resumed hosted prediction
  (`_prediction_checkpoint` with a record) never detours through a local
  engine. Post-processing (`FORCE_LANDSCAPE`, `strip_audio`, `output_kind`)
  follows the served provider; the entry records `backend_attempts`,
  `served_provider` and `billing`. Every job probes again, so jobs return to
  the local engine on their own once it answers and is idle. Each local
  engine's change of state (down, back) logs one warning line and each job
  served by a later entry one `backend-order fallback` line; an
  `ALERT backend-order` fires only when every backend in a job's chain failed.
  A malformed order file alerts once and turns ordering off. Control Plane recipes still pin hosted engines; ordering only
  changes who serves them. The same file's `vision.studio` section, with
  `CONTENT_LAB_VISION_STUDIO_URL` set, asks the Studio's fast vision model
  (then the hard one, only if already loaded) after the primary vision model
  fails. Its verdict is a `studioHint` beside the hosted fallback's verdict
  unless `authority: verdict` carries a passing `agreement` record from
  `scripts/vision_agreement.py` (rate and frame count at or above
  `min_agreement` / `min_frames`, same model); otherwise it alerts and stays a
  hint.

- `routers/recreate.py` confines REST and WebSocket job IDs to one real
  recreate-directory child before any job write or deletion. Reject encoded
  parent traversal and symlinked job directories; listing skips unsafe jobs and
  symlinked frame assets. The browser's UUID job IDs remain supported.

- `routers/slideshow.py` streams image and audio uploads in bounded chunks.
  Image requests accept at most 20 files of 25 MiB each; audio accepts one
  file of 50 MiB. Oversized requests return 413 and remove staged files before
  publishing images. Image cropping runs off the event loop. `_resolve_broll`
  confines `broll_filename` and `broll_path` to the project's `videos/`
  directory via `services.fsutil.is_within` (resolving symlinks), requires
  `broll_url` (and every `curl` redirect hop) to resolve only to globally
  routable addresses before invoking subprocesses, verifies TLS, and enforces
  `--max-filesize` on both `yt-dlp` and `curl`.

- Recreate LaMa frame cleaning records a private exact-image/mask/version
  budget-pending identity before the debit and a separate submission intent
  after debit and before the paid POST, then the returned Replicate prediction
  ID before polling and the output URL before CDN download. A budget refusal
  may retry the same debit ID, but the explicit zero-budget emergency stop blocks
  every first provider POST even if that debit was already committed. A submission
  intent missing its prediction ID is ambiguous and cannot be resubmitted
  automatically; known IDs are polled again without another debit. A stable
  kernel claim prevents concurrent starts and deletion while a job is active.
  DELETE refuses unresolved receipts after the runner exits. Completed paid-job
  deletion retains original receipts in a private `.paid-receipts/<job-id>.json`
  tombstone outside the deleted media directory so stale same-ID starts refuse.
  Paid replays reuse their saved original frame bytes and can repoll a known
  prediction without the expired source video or ffprobe. Existing receipt
  corruption fails closed without another debit or provider POST. The private
  completed-job tombstone directory must be a real direct project child. Clean frames are
  verified and atomically published after download. Listing reports complete
  only when both clean frames exist, and the browser retains a job after a
  refused DELETE instead of claiming removal.

- `services/source_byte_facts.py` reuses cached audio and visual facts only
  after the current regular artifact matches its bound SHA-256 and byte size;
  otherwise facts remain unknown or follow the existing exact-byte probe path.
- `services/visual_admission.py` owns exact-byte pre-caption OCR/vision-provider decisions;
  the authenticated job visual-admission endpoint queues a bounded background
  whole-job sweep and persists algorithm/byte-bound decisions for endpoint
  consumers. Current Control Plane replenishment does not wait for a separate
  vision-provider scan; inventory admission stays downstream. Every decoded native-resolution
  frame receives Tesseract OCR at the configured `CONTENT_LAB_OCR_LONG_EDGE`
  working edge (default `0`, native); the primary GLM-4.6v-flash provider receives up to
  16 native frames per batch, and a named OpenAI `gpt-4o-mini` or Ollama
  `qwen2.5vl:7b` fallback may receive the same
  batch when the primary is unavailable. If both configured providers are
  unavailable and `REPLICATE_API_TOKEN` exists, the fixed official
  `google/gemini-2.5-flash` Replicate model receives bounded batches of at most
  ten of those same JPEG frames under a short natural-language JSON contract;
  all batches must return a complete valid verdict. A transient pending verdict
  stops the rest of that job's sweep so provider trouble cannot monopolize the
  serialized scanner ahead of other pages.
  `CONTENT_LAB_VISION_FALLBACK_URL` (default
  `https://api.openai.com/v1/chat/completions`) and
  `CONTENT_LAB_VISION_FALLBACK_MODEL` (default `gpt-4o-mini`) configure that fallback; the optional
  `CONTENT_LAB_VISION_FALLBACK_API_KEY` is sent only to the fallback host. The
  optional `CONTENT_LAB_VISION_URL` primary override accepts only the two
  server-owned Z.ai/Zhipu chat-completions URLs and records the answering URL
  host in the decision model block. HTTP 429/provider-1305 primary responses
  are unavailable and trigger the fallback; other hosts fail closed. The
  decision records the answering model, provider, fallback flag and reason. Both
  detectors and complete coverage are required for clean. Production runs on
  Railway at `https://risingtides-content-lab-production.up.railway.app`; the
  scan decision remains unavailable when all applicable vision providers fail
  or return incomplete evidence. Authenticated job sweeps enter one process-wide executor
  so concurrent Control Plane polls queue behind the single scanner instead of
  persisting `scanner_busy_retry`. Each executor turn scans at most one artifact
  and requeues remaining finalizable artifacts at the tail, preventing a large
  batch from blocking a one-output page. A restart safely makes the prior
  runtime's queued sweep eligible for resubmission.
- Source cut lengths run 5-9 seconds in 0.5-second steps; 9 seconds is the
  Worker's admission bound and stays the maximum. A length is used only
  when the delivered clip at the saved playback speed also stays inside that
  range; a speed no length satisfies (about below 0.56x or above 1.8x) keeps
  the earlier 6-11 second delivered vocabulary. Jobs queued under the earlier
  lengths still verify. Preserve the saved speed and video treatment.
  Prefer a different length when an unused window permits it, but use a
  remaining disjoint window at the prior length when no alternative fits;
  this never relaxes the no-overlap repeat check.
  Normalize cut timestamps and extend a fractional missing tail frame to the
  planned output duration; source-window provenance remains unchanged.
- Per-cut brightness jitter quantizes downward to 0.001 from the page look,
  including fractional looks, and remains within the Worker's 0.04 lower
  admission band. Other grade channels retain nearest rounding.
- `GET /api/control-plane/v1/capabilities` requires the existing `CONTROL_PLANE_TOKEN` Bearer credential before reading page intent or job state. A missing server token returns 503; missing, invalid, or browser `APP_API_KEY` credentials return 401. The authorized Worker request and capability response schema stay unchanged.
- Before a recipe is registered, a commissioned slideshow page on the committed
  pool-supplied list keeps its discovery capability at `maxQuantity: 0` because
  its finished clips come from the Worker pool, not Lab inventory. With zero
  reasons enabled it reports `pool_supplied`. Unlisted pages keep the registry
  ceiling, and a registered recipe's version takes precedence over bootstrap.
- `artist-carousel` (`Artist Carousel` + `sourced_image`) is a TikTok photo
  post of finished slide images supplied through the page's vault pool with a
  silent carrier mp4. The Lab makes nothing for it: its executor
  `pool-photo-carousel` is the file `recipes/executors/pool-photo-carousel.v1.json`
  (the sha256 is the version), not a Syzygy renderer. Its capability is
  `maxQuantity: 0` with `pool_supplied` on every page, listed or not, before
  and after registration; job creation answers 409 `recipe_executor_unavailable`.
  Only a listed pool-supplied page can save its recipe.
- Registered slideshow capabilities report `material_profile_missing` when a
  structurally valid typed recipe has no matching commissioned material profile
  for its format, engine, page intent and demand, without reading the live
  Syzygy library. A failed read of a resolved profile reports
  `library_load_failed`. Structurally invalid recipe specs remain
  `recipe_unresolved`, and unavailable runtime remains
  `slideshow_runtime_unavailable`.
- Pool-supplied Dossier pages waive Lab image-library and slideshow-treatment
  requirements, but `lyric-video` without a bound lyric timing set remains
  required and missing. The Worker cannot express a timing-less lyric-video
  selection, so Dossier must show that blocker before Save & apply. The
  committed pool-page list is loaded once per process, including concurrent
  first reads; malformed input fails closed with one alert.
- Source cut planning honors the immutable original 60-second minimum for raw
  source libraries and the Worker-supplied global source-window exclusions
  before rendering. Exact page-bound ShipStream masters are already extracted
  immutable bytes, so they may use their first frame; applying the raw-source
  offset again would make every short imported page master unusable. Sourced
  capabilities expose the current recipe’s canonical source identities so the
  Worker filters reservations before its bounded exclusion limit; the Worker
  binds each exclusion to the exact master SHA when one source URL represents
  a multi-file library. Legacy exclusions without a master SHA remain broad.
  The Worker retains final atomic reservation authority for races. Budgets, missing
  tools/credentials, uncertain replies, and changed bytes fail closed.
  This detector has bounded recall; it does not prove semantic absence of all text.
- OCR candidates require Tesseract word confidence of at least 80 and at least
  two alphanumeric characters. Isolated layout glyphs and low-confidence
  guesses are not positive text evidence. A frame without recognized words is
  checked again at 180 degrees under the same deadline. Every candidate frame
  receives its own single-frame visual check, including brief candidates between
  uniformly sampled frames; only visual corroboration may reject it as text. A
  scenery batch must not dilute a transient text candidate. All remaining batches
  of at most 16 frames must be clean within the existing cumulative byte/time
  budgets, and their provider/frame evidence is retained. The algorithm id
  versions these rules so cached decisions from earlier detector or text-policy
  versions are rescanned against the same original bytes. All vision providers
  refuse added overlays while allowing writing physically in the scene; ambiguous
  origin remains unavailable. OCR candidates remain evidence, not an automatic refusal.
  Confidence is detector evidence,
  not a calibrated probability or a guarantee of text absence.
  Each batch retains its answering provider, including the configured fallback.

- `services/caption_render.py` owns the typed Dossier-to-render caption contract.
  V1 remains the full-screen compatibility request/result shape; render requests
  that need the `fitted_font_size_px` evidence use the closed frame-aware v2
  request/result on both the hosted Burn router and port-8002 server. V2 requires
  `picture_frame` (`9:16`, `16:9`, `4:3`, `1:1`, or `3:4`) and binds it into the
  exact render-plan hash. Rail is the v2 consumer; legacy v1 callers remain
  supported for captions that do not require the new fit behavior. In v2 and
  prepared-post frame-aware rendering, top/bottom anchors are 15/85 percent of
  the visible picture band; the zero-offset middle anchor remains at the canvas
  center to preserve the established placement. `offset_pct` is relative to the
  band. Keep the requested anchor if the ink fits, otherwise shift it by the
  smallest vertical amount needed to fit. When the ink itself is too tall,
  center it for the size search. V1 and v2 `9:16` retain full-canvas placement
  coordinates.
  The local quality-check request carries the same optional `picture_frame`;
  its typed placement and bounds use that picture band and retain full-canvas
  behavior when the field is absent.
- `services/caption_render.py` applies one canonical rule, the same one the
  Worker and the rail use (lane capvisible): NFC, strip Unicode format and
  zero-width characters (category Cf: soft hyphen, U+200B-U+200F, U+2060, U+FEFF;
  they draw nothing), then glyph-check what remains. Saved `line_breaks` lines
  get the same treatment as the caption (plus whitespace collapsed to single
  spaces), and the request check that they spell the caption compares both in
  one fixed order, the same on the Worker, the rail and here: NFC, strip Cf,
  collapse whitespace, lowercase. It refuses, and never drops, any remaining character the chosen font
  has no glyph for (emoji, U+FE0F, U+2800, U+3164, kana and the rest: the font
  would draw its missing-glyph box) with `CAPTION_GLYPH_MISSING`, and a caption
  with no drawable letter or digit with `CAPTION_NO_TEXT`. Coverage is read from
  the font's own cmap table (never from rendered pixels, which depend on Pillow's
  layout engine), the same source as the Worker's drawable-codepoints table.
  `tests/fixtures/caption_admission/` holds the Worker's shared vectors and that
  table, sha-pinned.
- `services/post_render.py` owns local prepared-final rendering and exact artifact
  receipts; control-plane admission remains downstream authority. After the QA
  frame is cut it compares that frame with a reference: the same source frame at
  the same time, through the same delivery graph, with the caption's box or
  highlight drawn but its words left out (the bare source frame when the style
  has no background; box looks also cut the bare source frame). What is behind the
  words is the box colour where the box differs from the source by more than 24
  levels and the bare source otherwise, so an unchanged source pixel can never
  count as ink (near a box a pixel scores the lower of its judgement against the
  source and against the box). Where the words would change what is behind them by
  more than 48 levels, the burned frame must have moved at least 40% of the way
  toward the words' colour; and a box or highlight must itself be shown: at least
  60% of its counted pixels nearer the box colour than the bare source is (pixels
  within 24 levels of the source are left out of that tally). A box alone never
  proves the words, and white words on a dark box over a white clip are measured
  against the box and pass. A box that is not in the burned frame is judged first
  (`CAPTION_NOT_DRAWN`); then fewer than 64 word pixels that the words would
  change (white text with no outline on a white clip, text in its own box's colour)
  fails `CAPTION_LOW_CONTRAST`, a fact about that clip and look; then contrast
  expected but no change at the words fails `CAPTION_NOT_DRAWN`, a renderer
  fault. The same word rules also hold for every drawn line on its own (rows split
  halfway between the plan's line centres), so one well-drawn line cannot carry an
  invisible one through the mean: a line that should show but did not change the
  frame fails `CAPTION_NOT_DRAWN`, and a line with fewer than 64 measurable pixels
  (or half its own word pixels, for a tiny line) fails `CAPTION_LOW_CONTRAST`.
  One function, `_ink_refusal`, makes the decision. The check runs only when an
  overlay is burned (not for in-app or lyric delivery); a duration repair is
  judged against its trimmed clip, and paired renders use the same fps step. The
  measures are in `decode.json` (`caption_ink_share`, `caption_ink_pixels`,
  `caption_ink_lines`, `caption_box_match`).
  All four new codes are terminal (not in `RETRY_CODES`). `numpy` is a direct
  requirement (floor only; imported at the top of `services/post_render.py`). The
  calibration behind the thresholds, including the codec drift measured on real
  footage, is in `docs/caption-ink-calibration.md` and
  `tests/fixtures/caption_ink_calibration/`.
- `services/post_render_jobs.py` and `routers/post_renders.py` own durable pre-lease
  render jobs, authenticated page-scoped status/artifacts and source acquisition.
- `docs/post-render-setup.md` owns prepared-render storage, authentication and
  separate browser/machine ingress configuration before release.
- `services/source_treatment.py` owns actual applied-video provenance emitted by
  generation/source/recovery outputs through `routers/control_plane.py`.
- `services/generation_recovery.py` owns private provider checkpoints and
  cross-process generation/store locks. Checkpoints are not admission authority.
- New automated Hailuo 2.3 jobs use 768p, six-second provider runs, including
  saved recipes with premium controls. Admission and execution use the same
  private `generationOptions` snapshot; five-way cropping remains unchanged.
  Existing jobs without that snapshot retain their original inputs and paid
  prediction IDs. Keep historical catalog/publication bytes and hashes intact.
- `services/generation_budget.py` owns the shared durable paid-generation ledger.
  The private `_generation_budget/<jobs-file>.sqlite3` beside the durable job
  JSON uses SQLite WAL/FULL transactions: an indexed exact-ID lookup and one
  UTC-day total update commit with each new immutable debit. The implicit UTC
  submission day is sampled after acquiring the writer lock, even at midnight.
  Prior IDs and uncertain paid intents are never pruned, refunded, repriced, or resubmitted.
  Migration retains the original JSON bytes in an immutable audit row, imports
  every legacy ID without inventing its submission day, and preserves the
  declared day's total. It leaves the original jobs JSON unchanged. Missing,
  corrupt or mismatched storage fails closed; it never restores a fresh balance.
  Existing legacy bytes require a `jobs` mapping; unreadable bytes use the
  same `BudgetLedgerCorrupt` contract for admission, debit and summary. Only a
  genuinely missing legacy file may initialize an empty ledger.
  Unset `LAB_GENERATION_DAILY_BUDGET_USD` uses $175/day; explicit zero is the
  emergency stop, and malformed/nonfinite/negative values refuse paid work.
  Pricing follows the unchanged model input builders and current published
  catalog rates, including normalized Hailuo duration/resolution, standard
  P-Video duration/resolution, WAN per-output resolution/interpolation, FLUX's
  run fee and actual output megapixels, and direct xAI's classic Grok
  resolution/duration plus its input-image fee. FLUX forwards no input images.
  Crop count and requested WAN duration/FPS do not change provider-run price.
  Invalid known-model pricing cannot fall back to a stale recipe estimate.
  Operator submission IDs retain the full UUID; persisted prediction/debit IDs
  remain unchanged and replaying a known prediction remains free.
  Initial budget admission decisions and 429 `detail.error`, `detail.resets_at`
  and `Retry-After` use one UTC clock sample. Terminal status uses the existing bounded
  `error`/`errorClass`/`errorDetail` fields with `daily_budget reset=<UTC Z>`;
  retained paid outputs and consumer reset-aware scheduling require their own
  artifact/admission evidence. No top-level status reset field is added.
  LaMa reserves a conservative $0.405 for its pinned T4 public version at
  $0.000225/second and Replicate's documented default 30-minute server maximum. Local polling
  does not cancel server work; the reservation is retained in full, not an
  invoice-exact cost. Reverify hardware/rate/default-timeout assumptions when
  these external contracts change. Provider headers and creative inputs stay
  unchanged.
  Raw recreate LaMa creates reserve a distinct submission id
  before every POST, including identical inputs. Only resuming a known provider
  operation may reuse a debit; prompt text, image bytes and output names are not
  provider identities.
  UI WAN image-to-video requests validate their actual builder inputs before
  admission or job/prompt state; missing images never consume a debit.
  UI admission checks affordability without charging queued work; each index
  reserves after acquiring its execution permit on the current UTC day.
  Replicate's bounded HTTP-create retries reserve each additional POST with
  a distinct debit before requesting it, including 500/503 resubmissions.
  Provider-layer HTTP/PA retry budget refusals use the same named terminal
  budget/reset envelope as an outer planned-call refusal.
- `services/caption_discipline.py` owns Content Lab's closed validation of the
  caption corpus/register selection already made by Dossier and Control Plane.
- `routers/control_plane_external_pages.py` owns
  `PUT|DELETE /api/control-plane/v1/external-pages/{pageId}`: the control
  plane registers a page whose Master Pages intent is owned outside Notion
  (`source: "northstar"`, `notionPageId: null`) as a non-Notion roster row via
  `set_page`, so the existing exact-id intent resolver serves its source
  imports, clip jobs and capabilities. Bearer plus `X-RT-Lane:
  content-bucket-control-plane`; the full canonical intent must round-trip
  through `_snapshot_page` unchanged. `acct:` ids (Notion and pipeline
  namespace) are refused, as are ids or handles another roster row holds;
  DELETE removes only external-source rows. Notion sync and the fleet roster
  projection keep their `source == "notion"` filters, so such a row is never
  overwritten, pruned or published to the fleet. Registration also refuses,
  naming the subject and the page, a Syzygy slideshow library subject any
  other roster page already derives. See `docs/external-pages.md`.
- `services/control_plane_slideshows.py` owns the Syzygy/R2 slideshow library
  address `syzygy:<lane>:<subject>` for both the Dossier ingredients read and
  the job path. `library_subject` is the one derivation: a Rising Tides page
  slugs its handle (unchanged, byte for byte); a page whose `source` is in
  `services.master_pages_contract.EXTERNAL_PAGE_SOURCES` (`northstar`) derives
  `external--<sha256(exact pageId UTF-8)>`, never its handle. The double-hyphen
  prefix cannot be produced by the unchanged ordinary handle slugger. The closed external-owner set lives in the
  contract module so the router and the service read one definition.
  Within one page capability request, recipe versions with equal material
  profiles share a successful Syzygy listing. Failures are never cached.
  Every new request reads afresh and each recipe plans independently.
  The subject listing must supply an indexed SHA-256 for every selectable
  object. Ordinary photo slideshow jobs pin key, size, and hash at admission;
  their snapshot identity includes all three. The runner compares the live
  index and streamed source bytes with that pin before render submission.
  Legacy jobs without a hash pin fail as `slideshow_source_pin_missing` before
  render submission. Unindexed objects are not
  selectable; a listing from an older Syzygy without the hash field is
  unavailable rather than empty inventory.
  The shared external-owner constant also governs the exact ShipStream
  null-Notion-id manifest exception.
- `POST /api/control-plane/v1/jobs` checks a validated slideshow request's
  durable idempotency key before reading its live library. An identical retry
  returns the existing job even during a library outage; a changed request
  still conflicts. The same locked replay and runtime-recovery rules run again
  after the library read so concurrent creators cannot reserve twice.
- `coffee-slideshow` is the optional Syzygy replacement for Coffee AI loops.
  It retains the `Coffee` niche, uses `sourced_slideshow` and the page's own
  `coffee/<handle-slug>` library, and composes five photos with `clean-slideshow`.
  Its render has no baked text or source audio; existing captions, Coffee sounds
  and page treatment apply downstream. `coffee-tok` remains available unchanged.
- `ugc-slideshow` is a page-scoped `sourced_slideshow` option for known Master
  Pages niches other than Coffee and meme. Keep that vocabulary aligned with
  Control Plane's `NICHE_CANONICAL.page`; unknown spellings do not become
  executable formats. The Dossier and recipe resolver use the same format-aware
  niche check. `image-video` and `single-image-video` remain
  selectable only for the exact PenPal and Twin page tuples, respectively;
  the XMAS slideshow alias does not widen those photo plans.
- `services/control_plane_source_imports.py` owns bounded public-HTTPS download,
  exact-byte hashing, media probing, and refillable-master normalization for
  page-scoped source-link intake.
- `services/job_token_rotation.py` and `scripts/rotate_job_download_token.py`
  own operator-only rotation of one job's signed download credential.
- `services/source_runtime_reconciliation.py` owns explicit reconciliation of one
  legacy source job after an operator verifies its runtime stopped. Dry-run is
  read-only; apply requires the reviewed job revision and retirement confirmation,
  preserves old media and completed history, and never infers runtime liveness
  from an unlocked legacy job. The app lifespan may settle bounded foreign legacy
  owners only after verifying its Railway volume identity, actual block mount and
  data devices, and the single-process `main.py` entrypoint. Unverified, nested
  foreign-filesystem and alternate-worker deployments perform no automatic repair;
  startup still proceeds and the explicit CLI remains available.
- `routers/burn.py` exposes caption rendering and final video compositing.
- `services/roster_public.py` owns what `/api/roster`, `/api/pipeline` and
  `/api/email` may serialise: an allowlist of roster row fields plus a
  credential-key scrub (`CredentialGuardRoute`) applied to every response of
  those routers. `allow_credential_keys` exemptions are pinned by a test and
  may only echo values the request itself created. The Slack pipeline handoff
  says "see Notion" instead of carrying the password. Signup email, password, forwarding address, email
  alias/rule/destination and notes stay in the roster cache and never cross
  HTTP there. It also owns the roster machine credential (CONTROL_PLANE_TOKEN
  or APP_API_KEY) required on roster routes no unauthenticated UI calls.
- `routers/email_routing.py` routes that can change where a page's mail goes
  (POST /destinations, DELETE /rules/{id}, POST /auto-create) require
  `require_control_plane_auth` (CONTROL_PLANE_TOKEN only, never the
  browser-bundled APP_API_KEY; fails closed when unset), normalise the
  destination once and send that value to Cloudflare, honour the optional EMAIL_DESTINATION_DOMAINS allowlist, and
  auto-create never re-points an alias a roster page records without
  `replace: true`. Pipeline mint-alias calls the CF service directly and is
  not gated by these routes.
  GET /destinations (the team's real inbox addresses) requires the same
  credential; only GET /status stays anonymous.
- `services/slack.py` pipeline handoffs never carry the login email, password
  or free-text notes; those fields point at Notion.
- `routers/pipeline.py` /intake refuses (generic 409) an anonymous intake for
  a handle that already has a roster page (either `acct:` id form) or with a
  `notion_page_id` of a roster page that is not an unfinished step-1
  placeholder (placeholder completion must carry its own alias);
  CONTROL_PLANE_TOKEN may override. `notion_page_id` is canonicalised once
  (`services.notion_pages.canonical_notion_page_id`, 32 lowercase hex; else
  400) and that value is used for the check and every Notion call;
  `_patch_page` refuses non-canonical ids before any request. Alias-collision 409s never echo the alias.
- `burn_server.py` exposes the same typed caption-render route on the posting
  Mac's canonical port-8002 Burn runtime for Rail consumption.
- Log meaningful work as one new file in `events/`, named
  `events/YYYY-MM-DD-HHMM-<branch-slug>.md`, with the same fields as today
  (time in 24-hour `HH:MM`, agent, worktree, type, area). The root `events.md`
  and existing files in `events/` are history. Never edit, append to or delete
  them. Read the log as `events.md` first, then `events/` in filename order.

## Local Contracts

- Control-plane roster refresh requires the shared Bearer credential. Job
  download and thumbnail routes require the per-job token; compare UTF-8 bytes
  so non-ASCII invalid credentials are refused without an exception.
- Scrambler feed writers share one permanent local lock and publish the verified
  manifest before its data files. Readers verify bounded exact bytes against that
  manifest before selecting clips and refuse incomplete refreshes, including
  cached reads. Manual recovery preserves the original data age. Legacy two-file
  feeds remain supported only without a manifest or managed marker.
- The optional private originality summary pull is off by default behind
  `CONTENT_LAB_ORIGINALITY_SUMMARY_FEED_ENABLED=1`, independent of
  `SCRAMBLER_ENABLED`, and writes only the absolute
  `CONTENT_LAB_ORIGINALITY_SUMMARY_PATH`. It verifies the manifest digest,
  `usage_summary_generated_at` binding, reader shape and 26-hour freshness before
  an atomic 0600 replace, never lets an older generation replace a newer file,
  refuses symlinked destinations and keeps the last valid file on any error.
  The upstream publisher of this envelope is not yet qualified; keep it off.
- Generated-media retention shares one finite cooperative deadline across safety
  scans, confirmation, walking and deletion. Incomplete protection scans authorize
  no cleanup; a started clip-and-thumbnail unit may finish after expiry. Hold an
  entire job with a malformed public clip list or artifact descriptor while valid
  peers proceed. Every primary and declared thumbnail must resolve inside its
  artifact directory; present nonregular or unreadable artifacts hold the job.
  Missing artifacts and absent/null optional thumbnails remain supported. Keep
  missing-list legacy behavior, current newest/old probe fairness and backoff,
  job/probe caps, private checkpoints and active recovery masters protected.
  The `CONTENT_LAB_MEDIA_RETENTION=off` kill switch is checked by every entry
  point, not just the scheduler tick: the watcher remedy route
  `POST /api/control-plane/v1/media-retention/remedy` still revives dead
  compaction/retention threads but skips its forced floor pass and answers
  `paused: true` with no `summary`, so the Lab adds no Control Plane D1 reads
  and deletes nothing while the operator holds the switch off.
  `start_compaction_scheduler` holds one lock across the alive check, the
  stop-event clear, and both thread starts, and does not clear that event
  while a thread that was asked to exit is still alive, so overlapping
  startup and remedy calls cannot leave two compaction loops and two
  retention loops running.
- Advertised origin recipes describe the active render lane's actual loop draw:
  Scrambler uses `split_swap`, Layer B uses `loop_swap`. Preserve default-off
  origin advertising, nonloop null metadata and existing treatment receipts.
- `routers/video.py` must persist each queued UI video job before a generation
  task can debit or call a provider. A completed video may become `done` only
  after either `jobs.json` or an atomic per-output completion receipt persists.
  When the final job is deleted, persist an empty mapping if `jobs.json` already
  exists so restart cannot resurrect the deleted job; projects that have never
  had a jobs file remain file-free. Single and bulk deletion persist removed
  jobs before unlinking video files; on save failure they restore in-memory
  state and return 503 with files intact. Both delete routes are project-scoped:
  single delete returns 404 for a foreign-project job, while bulk deletion skips
  foreign-project IDs like missing IDs; neither route can remove foreign jobs
  or media.
  The receipt binds every retained artifact to its exact size and SHA-256;
  its directory must be a real child of the project; restart recovery verifies
  the receipt before restoring a new job's completed entry.
  A partial file without a receipt never becomes `done`. If both writes fail,
  keep the file identity in memory as `processing` and retry persistence on job
  reads and bulk download. Never reissue a paid provider call to recover it.
- `services/source_duration_repair.py` accepts `approved_music_id` only as
  6-20 ASCII digits; Unicode numeric characters are invalid repair commands.
- Provider artifact download deadlines accept only finite positive seconds.
  Infinity and numeric overflow use the existing finite default, so a malformed
  setting cannot remove the whole-download deadline. Positive fractional values
  remain supported. Verify with `tests/test_provider_deadline_finite.py` and
  `tests/test_provider_download_bounds.py` on the suite host.

- Generic clean-video replenishment excludes every media key held by an active
  or archived slideshow reservation before forming the next complete chunk.
  The archive index retains each plan's template and media keys with its
  signature. Signature-only legacy archives cannot prove disjoint media and
  hold generic replenishment until reconciled; do not infer disjointness from
  changed sorted offsets or a new signature alone.
- Generic `ugc-slideshow` plans count only photo objects toward their template
  and refill chunks. Curated UGC video plans still select their pinned clips.
- For pages in `CURATED_FRESH_FOOTAGE_PAGES` (Burnt Mill Road), curated UGC
  variants also drop any plan whose window shows seconds of a clip that an
  active or archived reservation for the same page and library already used,
  and plans in one job never overlap each other. Other curated pages keep
  signature-only reservation. Reserved curated plans
  give exact windows; a plan known only by media keys marks whole clips used.
  When nothing fresh is left the zero reason stays `curated_variants_exhausted`.
  History that cannot be read that way (no finite, ordered windows and no
  non-empty list of clip keys, or a malformed archive index) fails closed:
  nothing is offered and the zero reason is `curated_history_unreadable`.
  Unknown usage is never counted as unused footage.
  The zero-plan explanation uses the same eligible photo set as planning:
  fewer eligible photos than the template requires reports a library shortage;
  enough eligible photos held by reservations reports generic exhaustion.
- `async def` Control Plane job paths (`routers/control_plane*.py`,
  `services/control_plane_job_*.py`) never decode or lock the job
  store on the event loop. `job_status` reads from the shared snapshot
  (`_get_job_snapshot_or_404`, read-only rows) in a worker thread; runners use
  `_get_job_or_404_async`; the `_create_job_impl` locked transaction runs in a
  worker thread, with only the `_start_*` task launches back on the loop.
  The transaction returns the saved slideshow/truck-recovery attempt id and
  the launch passes it to the starter, so the launch never reads the store.
  `_settle_transaction_then_launch` settles that thread even when the request
  is cancelled, launches the persisted job's runner, then re-raises the cancel.
- Job-store mutations initialize only a missing store. Unreadable or invalid
  existing JSON, including a missing `jobs` key, fails closed with 503 and is
  never replaced with an empty history.
- The job store's archive index has one reader,
  `job_store_compaction.read_archive_index`: a missing key means nothing is
  archived yet, a dict is the index, and anything else (null included) raises
  `ArchiveIndexUnreadable`, exactly as compaction refuses the same store.
  Capability views pass the raw value on untouched
  (`carry_archive_index`). An unreadable index answers capabilities, job
  creation and photo reservation with 503; the Burnt curated guard reports
  `curated_history_unreadable`. `tests/test_archive_index_single_reader.py`
  fails if any other code reads the key directly.
- Job-store compaction treats an absent `clips` field as an empty list. A
  completed job with a present non-list `clips` container retains its job and
  idempotency mapping, records the named refusal, and advances the scan cursor
  so later jobs compact.
- `POST /api/control-plane/v1/photo-plan-reservations` reserves one PenPal or
  Twin plan for a direct renderer. It requires the Control Plane bearer,
  page/lane headers, a registered recipe and the exact Master Pages intent.
  The existing job-store lock serializes both routes against live, archived,
  and direct holds. The receipt carries the exact ordered photo plan, library
  snapshot hash, and page and recipe identities. The same request and key
  replay the stored receipt without reading the library again. The hold
  creates no render job or artifact and survives compaction. Holds remain
  reserved indefinitely, including when the remote result is ambiguous.
  Malformed archived slideshow evidence refuses new direct or ordinary photo
  plans and capacity reads instead of treating a possibly used plan as available.
- Managed photo pages (PenPal and Twin image-video formats) pause new photo
  jobs after two consecutive terminal failures, ordered by terminal time.
  Capabilities advertise zero with `photo_jobs_cooldown` and job creation
  returns HTTP 409 `photo_jobs_cooldown`; idempotent replays still return the
  original job. A later completed photo job or thirty minutes after the latest
  failure reopens admission. The pause is inferred from saved job rows only:
  no schema or stored breaker state, and it never cancels running jobs.

- Caption word count is diagnostic only; never reject or rewrite a caption for exceeding a word-count threshold.

- The `/api/` key middleware (`app.py` `_AUTH_SKIP`) exempts only `/api/health`
  and `/api/miniapp/*`, which verifies Telegram `initData` itself.
  Because `/api/health` is anonymous, expose only coarse integrity/availability
  signals there; do not expose exact paid-generation budget, spend, or reset
  details from that endpoint.
  `/api/telegram/*` needs the key like every other `/api/` route: the bot
  is send-only and has no webhook route to exempt. The UI sends the key
  through `frontend/src/lib/api.ts` (`fetchApi` / `withApiKey`).
  Mini App agent queue routes additionally require a nonblank server-owned
  `MINIAPP_AGENT_KEY` and matching `X-Agent-Key`; an unset key returns 503,
  while missing or incorrect caller keys return 401. Caller-supplied `page_id`
  values for video filtering or content requests must resolve inside the
  authenticated poster's pages; unknown or foreign IDs return 404 before
  content is returned or queued.
  Mini App credentials reject malformed hashes and user records as auth errors.
  Freshness-enabled initData requires a positive timestamp, with at most thirty
  seconds of future clock skew. Removing a numeric Telegram binding also removes
  its legacy username alias; other numeric bindings remain valid. Poster-name
  fallback requires compatible name tokens and exactly one matching poster.
  Mini App filesystem/auth/store work runs through synchronous endpoint thread
  dispatch. Media URLs encode filename delimiters without changing filesystem
  identity. Content quantities are omitted or positive integers; fulfillment
  retries preserve the original timestamp and reopening clears current completion.
- `routers/upload.py` passes the legacy cookie-login account to its static
  Python subprocess runner as an argv value. Request values must never be
  interpolated into executable source; the exact account argument is preserved.
  One process-local task owns each account's login from launch through child
  reap; concurrent starts for that account return 409. Child output goes to
  DEVNULL and the exit code is logged. A disconnected request does not cancel
  the owner. This limit does not coordinate separate server processes.
- TikTok upload and cookie-login admission refuse Railway before queue writes
  or login subprocess creation:
  a mounted JSON file alone cannot coordinate worker claims or reconcile an
  ambiguous browser Post after a crash. Enabling hosted uploads requires a
  durable original-attempt receipt/reconciliation and single-writer claim
  contract, plus the provider runtime and volume-backed queue migration.
  Local installs retain the checkout-relative queue and must have an importable
  callable uploader; upload submission also requires a job store whose existing
  records have the queue-readable shape and unique job IDs. New records must
  pass the same shape check before persistence; invalid submissions return 400.
  Corrupt records are preserved and
  never replaced with an empty queue. Missing prerequisites or failed
  writes return 503; the job store itself must be explicitly provisioned as
  an empty `[]` file for first use. If it is missing later, admission, queue
  processing, listing and polling fail closed until the original history is
  restored or an operator rules out prior attempts before provisioning anew.
  Admission never proves a TikTok publication. A queued,
  uploading, held, failed, or unproved completed job for the same captured resolved video path or device/inode and cookie account
  blocks another submission with 409 until the original attempt is reconciled;
  admission captures that identity and a SHA-256 digest in a worker thread,
  outside the queue write lock, with a 1 GiB and 30-second streaming budget.
  Admission and staging accept only regular source files; nonblocking opens
  and post-open file-type checks refuse FIFOs and devices before any read or
  provider call, including if a path changes between stat and open.
  It rechecks the resolved path, inode and change times under the lock before
  committing the job; concurrent submissions may use the queue meanwhile.
  The async submit route shields its worker from request cancellation and
  schedules queue processing when the worker finishes persisting, including
  after a client disconnect. A wake arriving while the single queue runner is
  active stays pending until that runner atomically rechecks idle, so a job
  cannot be stranded between its last empty read and exit. Startup does not
  automatically post preexisting queued jobs; a normal submission owns wake.
  Before a new
  identity-bearing job calls the provider, copy the original inode's bytes to a
  private temporary file, check its identity and change times around the copy,
  and require the staged-byte SHA-256 to match the admission digest,
  and pass only that staged path to the provider. A retargeted request symlink
  cannot redirect the provider to different bytes; a replaced or changing
  source fails closed. A newly admitted row with no file identity also refuses
  the provider call, even if its source appears later. Staging requires enough
  free space and is removed after the provider returns. Legacy rows without
  any captured identity fields retain their original execution behavior and
  require separate reconciliation. A stable local file lock serializes queue writes and the queued-to-uploading
  claim/cancel decision across worker processes. An unresolved uploading or held
  claim also bars another provider call for that account, even for a different
  queued job or process. A quarantined row with a readable account but invalid
  status likewise blocks that account until reconciled. A quarantined prior
  attempt with no readable account blocks any new submission or queued claim
  for its real video path across accounts; if its video path is also unreadable,
  all new upload claims wait for operator reconciliation. Preserve the original
  row and allow unrelated known video paths to proceed. A bare provider
  `Completed` or error return becomes a durable held result with its original
  claim and return retained; it cannot
  establish posting success or authorize a repeat. A completed row permits
  explicit resubmission only with a matching canonical TikTok URL/video ID;
  cancelled history retains its existing resubmission behavior. A conflict
  creates no job or provider action.
  Repeated saved copies of one upload ID, even identical rows, are all held for reconciliation;
  no copy may execute or authorize a retry, even if one claims a terminal state.
  Listing and polling expose the held status without making it executable;
  queue stats count held jobs separately, and listing, polling and stats
  return 503 rather than an empty queue when the job store is unavailable.
  The Uploads tab shows held records in their own section with the reconciliation
  reason and no cancel/retry actions; held records suppress the empty-queue invitation.
  Other valid jobs remain processable while those source rows are retained.
- Telegram uses the main `TELEGRAM_BOT_TOKEN` session only for personalized
  sound-assignment messages and optional creation of a missing Campaign Sounds
  topic. It never polls, forwards, sends media, deletes messages or page topics,
  or runs a forwarding scheduler. Existing config retains its poster, sound and
  playlist data. Obsolete staging and inventory keys are ignored. A legacy
  `schedule.timezone` still dates sound-assignment messages, falling back to
  America/New_York when the key or the zone is missing; other schedule fields
  are ignored, and a new config does not create a schedule.
  `services/sound_sync.py` independently refreshes the sound library from Hub
  and Notion. Telegram routes retain API-key protection.
- `routers/video.py` accepts `project` only as one directory name under the
  projects root and checks containment on real paths.
- Path containment uses `services.fsutil.is_within` (real paths, component-wise),
  never a string prefix: project `p` is a string prefix of
  `projects/page_roster.json`. `/api/burn/overlay` also takes `batchId` as one
  directory name. While APP_API_KEY is unset these server-side checks are the
  only guard on `/api/*`.
- Clipper upload, streaming upload, delete, rename and download-all accept
  single-component job IDs, including legacy and caller-supplied names, only as
  resolved non-symlink direct children of the project's clip directory. Path
  errors return 400; missing jobs on management routes retain 404.
  `trim-batch`, `process-batch` and the `ws/{job_id}` socket confine the same
  way: every caller-supplied source video must resolve inside that clip
  directory (`_confined_clip_source`, so traversal and symlinks aimed outside
  are refused) and the socket job ID goes through `_clip_job_path` before a
  pipeline is scheduled, so no request can clip an arbitrary volume path into
  the publicly served clips tree or write clips outside it.
- `project_manager.is_reserved_volume_dir` names the service-state dirs on the
  projects volume (`_post_render`, `control_plane_generated`,
  `control_plane_recipes`, `agenticnews_assets`, `lost+found`, and any name
  starting with `_`). `sanitize_project_name` refuses them, project listings
  skip them, and `/send` never serves from them. Put new private volume roots
  under a leading-underscore name. `agenticnews_assets` (plus the volume-root
  `agenticnews.db` / `abn_memory.json`) is leftover data from the retired
  AgenticBuilderNews (ABN) pipeline, removed from the code on 2026-12-02; it
  stays reserved and unserved until the volume data is deleted.
- Format-contract HTTP reads use a separate two-permit thread limiter, not the
  shared synchronous endpoint pool. Preserve per-request registry validation,
  authentication, current-file visibility and fail-closed errors; disk reads
  must remain off the event loop.
- Atomic JSON stores use compact one-shot encoding; preserve flush, fsync,
  atomic replacement and failure cleanup so large job histories do not stall API writes.
  Async production runners perform progress writes in worker threads.
  Request, roster and Telegram authority stores refuse existing malformed or
  unreadable state without replacing its bytes; HTTP callers receive 503.
  Only genuinely missing first-use files initialize defaults. Telegram seeding
  shares the configuration transaction lock, including read-triggered first use.
  Startup treats an unavailable Telegram configuration as Telegram off: the
  service still starts and keeps the file's bytes.
- Recipe listing reuses unchanged file bytes after checking every current file's
  inode, size and timestamps; additions, edits and removals apply on the next read.
  Callers receive independent matching rows, not mutable shared cache entries.
- A registered recipe tuple's bytes are immutable: different bytes under the
  same page/recipe/engine/version remain a 409. Byte-identical bytes from a
  later Dossier lock succeed and advance the stored dossier revision and
  idempotency key atomically, keeping the superseded pairs in
  `priorRegistrations`; replaying any known pair returns success without a
  rewrite. Jobs keep the revision they were created under.
- Capability planning and signed clip and thumbnail reads share one read-only
  job-history snapshot per unchanged file identity. Signed reads check the
  current file identity and token on every request. Only a missing row falls
  back to the existing job lookup with its locked recheck. Job creation,
  progress and admission still load fresh mutable data under their existing
  transaction lock. Never mutate the shared snapshot.
- Generated capability planning stops after enough distinct available prompts
  to reach the delivery ceiling; it still searches through reservations and
  duplicate prompts to prove partial capacity or exhaustion. This does not
  change generation quantities, reservation semantics or source recut policy.
- GitHub page capture accepts only HTTPS `github.com` repository URLs, blocks
  browser requests outside the fixed GitHub asset host allowlist, and writes
  new `.mp4` files only under the repository. It creates missing output
  directories one component at a time and rejects symlink components and
  traversal. Capture duration is bounded to 10-45 whole seconds; workflow-
  provided names and output paths are never interpolated into shell instructions.

- Caption rendering accepts the shared `CaptionStyle` wire fields only. A saved
  caption layout may supply exact line breaks and final-frame outline width;
  otherwise the established outline remains 3 px at 1080x1920.
  Explicit `inverted: false` is the existing upright render, byte-identical to
  an absent transform. This compatibility does not enable inversion or rewrite
  the immutable slot/treatment JSON and hashes.
- Dossier recipe v4 is the executable v3 production selection plus the exact
  Control Plane `captionDiscipline` wire object. Content Lab validates and
  preserves that immutable selection; it does not choose a corpus, sentiment,
  caption, or parallel taxonomy.
- For `sourced_video`, the exact Master Pages page and vault may project the
  page-bound `shipstream.source-manifest.v1` into the existing immutable
  `SourceDnaLibrary` contract. A valid page master is preferred; an explicitly
  page-bound historical-posted-cut recovery library is legal when the manifest
  states the original source is unavailable. Handle, Notion page id, niche,
  engine, delivery mode, format, SHA, byte count, duration, and R2 key must all
  match; no niche-wide or cross-page source fallback is allowed.
  Handle identity comparison is case-insensitive; manifest URLs and R2 keys
  retain the exact validated vault URL path segment.
  Source-manifest reads are hard size-bounded; transport failure is reported as
  unavailable rather than falsely reported as missing. The selected Content
  Lab format must match the Master Pages niche before a source is displayed or
  executed. The Master Pages Notion page id itself must be nonblank; a null id
  never matches omitted manifest fields or establishes exact-page authority.
  The one exception is a registered external page (`source` in
  `EXTERNAL_PAGE_SOURCES` from `services/master_pages_contract.py`, today
  `northstar`), whose intent has `notionPageId: null` because it has no Notion
  row. Its manifest is executable only when `sourceAuthority.kind` is
  `content_lab_page_source_import`, `sourceAuthority.pageId` is the
  operational page id, `sourceAuthority.intentSource` repeats the intent's
  `source`, and `notion.pageId` and `sourceAuthority.notionPageId` are both
  present as explicit nulls. A blank string, an omitted key, a missing or
  different `intentSource`, a Notion or null-source page, any other authority
  kind (historical-posted-cut recovery included), or an authority naming
  another page id is refused as before. ShipStream writes `intentSource` only
  on an external page's manifest, so a Notion page's manifest that carries it
  diverges.
- Capability and job execution dispatch only to the resolver named by the
  publication's closed content engine. A sourced-video publication never probes
  the AI-video resolver, and an unknown engine exposes no executor.
- Sourced-video capability quantity is the lesser of the executor's per-job
  ceiling and the unique source windows still reservable from durable job truth.
  Every sourced-video capability also returns the unique immutable source URLs
  used by those masters so Control Plane can exclude already-used cross-page
  windows before it creates paid work.
  Owner update 2026-11-12: preserve each page's existing masters and aesthetic,
  and cut unused moments across their full length. Every candidate interval
  must be disjoint from supplied queued/running/completed/archived cut history,
  regardless of prior duration, offset, age or treatment. A different window
  identifier never makes the same moment fresh. Failed unrendered jobs release
  their reservations; completed cuts retain theirs across recipe/library changes
  sharing those master bytes. Timestamps influence variety only, never eligibility.
  `plan_source_cuts` preserves existing length/treatment variety among eligible
  unused intervals. Finer start boundaries and transformations add no footage
  runway. When no fitting unused interval remains, `maxQuantity` is 0 and job
  creation answers 409 `source_windows_exhausted`; extend unused coverage from
  the SAME original source instead of cycling back or changing the aesthetic.
  Other named 409s remain `source_master_too_short` and
  `source_windows_reserved_by_other_pages`. External exclusions still arrive
  with jobs rather than capability polls. Planning remains all-or-nothing for
  the requested quantity. The planner-path census still covers new cut builders.
  Before legacy video media acquisition, recheck durable same-master intervals
  under the existing jobs lock, excluding the current job's own reservation.
  Refuse only the conflicting candidate (`source_fresh_cut_needed`), or a
  same-master history entry whose bounds are unknown
  (`source_freshness_history_unknown`); keep disjoint siblings and normal
  terminal/no-artifact behavior. No new receipt/wire keys or page holds.
  Scrambler canonical eligibility rejects any supplied prior origin-second show,
  without a seven-day re-show allowance or history-age expiry. Complete historical
  feeds, current origin mapping and canonical legacy alias reservations remain
  required for NETWORK-WIDE proof; this local-master repair alone does not
  certify those external inputs. Preserve the owner's 11-09 photo-sequence rule.
- Per-page source library (owner 2026-11-21, pad #407 part 7). Before a
  sourced page answers `source_windows_exhausted`, capability and job creation
  widen the bound recipe to the page's whole library
  (`services/page_source_library.py`): every registered `recipes/source-dna`
  manifest for the same page and format, plus every master the page's own
  completed source jobs cut from (`clips[].source.master`). Library masters
  plan as backups after the bound primaries, never retired SHAs, each with a
  canonical source identity. The ledger is keyed by bytes, so masters are
  also compared by ORIGINAL footage (`original_source_keys`: the sourceUrl
  identity unless it is only the vault's `/assets/` address, plus
  `origin.originSourceId`): a second encoding or extraction of a bound or
  kept original is not fresh footage, two library masters of one original
  are both out, and an unknown original (bound or library) counts as used.
  Evidence of posted footage comes from EVERY job of the page with clips,
  whatever its recipe, format or status: the raw `source.master` sha and
  original keys count even when the descriptor no longer parses, and a
  master named without a well-formed cut row in its job counts as used. A
  source job whose clips cannot name their master means no library at all,
  and so does an archived source clip whose own job carried no cut row
  (`archive_evidence_gap`): compaction keeps `sourceDnaClips`, per page,
  every source-job clip digest with the count of its own job's cut rows ON
  THAT CLIP'S MASTER, clip by clip (never totals, never another master's
  rows). An index written before that record starts every page with
  archived clips as unknown (`None`), and each compaction pass rebuilds
  unknown pages from the whole archived job records (`read_archived_jobs`
  on the month `.jsonl` files, `derive_source_dna_clips`); a page stays
  unknown while any archived clip of it has no readable record, and
  `rebuild_source_dna_clips(store, page_id, records)` lifts it by hand.
  Unknown is never read as empty. The rebuild does not wait for the store
  to grow or for a pass that archives something: `maybe_compact_jobs` runs
  an index-only pass (`batch_size=0`) below the size threshold while the
  index asks for one (`rebuild_wanted`), and `run_compaction_once` writes
  an existing index it changed even when nothing was archived. The month
  archives are read OUTSIDE the jobs writer lock, as bytes, one line
  decoded at a time (a cut-off multi-byte character is one skipped,
  counted line, `ArchiveScan.bad_lines`), and only when wanted: a page
  that could not be lifted remembers the archive fingerprint it was tried
  against (`sourceDnaClipsTried`, name -> [size, mtime_ns]) and is tried
  again only when an archive file changed or a new one appeared; a quiet
  small store (same jobs file, same archive files as the last "no") is not
  loaded at all (`_REBUILD_QUIET`). Residual: while any page stays unknown,
  every archiving pass changes an archive file and so re-reads the archives
  (outside the lock). Archived clips of other job kinds never
  count toward that gap; a live clip of another kind that names an original
  without a sha spends that original but taints nothing by bytes. The
  capability count reads the page's jobs of every kind for evidence and
  every page's source jobs for cut-row bounds. The job record rows
  carry `libraryId`/`libraryVersion`, and the clip receipt names that
  manifest (`receipt_library`) while the job's own binding does not move.
  Masters are matched on every identity they carry (`master_identities`:
  original footage keys, where the ADDRESS SHAPE yields ("origin", <video
  id>) for any host or scheme (`v=` query, `/shorts|embed|live|v/<id>`,
  a lone id on youtu.be only, since `youtube.com/<name>` is a channel;
  `_video_id_by_shape`) and ("origin",
  <file id>) for `/d/<id>` or `id=` on Google hosts (`_drive_file_id`), so
  an address-keyed master and an id-keyed master of one video meet; the
  recorded `originSourceId` is never dropped; a YouTube-looking address
  with no video id gets no generic key; footage is NAMED only by an id
  key (`footage_named`: origin id, video id or Drive id, all ("origin",
  <id>)), so a master with none (vault-only address, unresolvable address,
  a plain web address, or no address, and no origin id) names nothing
  (candidate out, bound -> no library, posted -> `PageEvidence.unknown`,
  `_footage_unnamed`), and a page with such a posted master gets no
  library until that master carries an origin id; an archived source clip
  row keeps its master's identities (`keys`, written by compaction and by
  the rebuild from the month archives) and `archived_clip_rows` adds them
  to the owners, so footage whose job left the live store stays spoken
  for; a clip with no digest is archived as a row with sha256 None
  (unknown history, never forgotten); a row without keys, or with no id among them, refuses the library
  until the rebuild fills them (a record with no address and no origin id
  never does); plus ("sha", sha256) and ("storage", storageKey)); any shared
  identity between masters of different bytes puts every one of them out.
  Known limits: a page whose posted history is only non-YouTube,
  non-Drive web addresses without an origin id gets no library; two BOUND masters that are one video are not
  compared with each other (main behaviour, untouched); the scrambler branch of job creation does not widen to
  the library while the capability count does; failed/cancelled jobs
  release spans as before; a page whose archived clip has no readable
  archive record (file lost or truncated, or a record the extractor now
  refuses) stays on bound footage until that record is restored and the
  next compaction or a hand rebuild runs; two clips of one job cut from one
  master with one cut row both pass the per-clip check (the row count is
  per master, not per clip; a live weakness that predates this record);
  the Worker's pageSourceLockstep
  compares storageKey, library id
  and version with the bound publication, so a recycled body can fail
  lockstep on the Worker side. The no-repeat rule is unchanged: the same cut
  ledger (`masterSha:startMs:durationMs`, any library, forward or mirrored)
  refuses any overlap, so a recycled body never shares a second with an
  earlier body. A master with any cut row of unknown bounds counts as fully
  used. Archive rows exist only for completed `dossier_source_dna` jobs,
  while live evidence reads every job kind: a render clip naming an original
  is read while live, and the source-repair lane
  (`services/slot_source_regeneration.py:527` builds the command `master`)
  posts no clip to the control-plane job store at all; it lives in the
  render queue (`services/post_render_jobs.py:654`, `jobs.sqlite`), re-cuts
  the master and span of a `sourceCuts` row the parent source job already
  carries (`slot_source_regeneration.py:474-486`) and finishes into that
  queue row (`post_render_jobs.py:973`), so the parent's own clip, live or
  archived, already blocks that footage. MAINTENANCE: the `keys` on an
  archived clip row are frozen at archive time by the `_keys_from` rules of
  that day. Any change to those rules (a new host shape, a new id kind, a
  changed canonical form) that must also apply to history needs a bump of
  `ARCHIVE_INDEX_VERSION` (`services/job_store_compaction.py:53`) with a
  migration that re-keys every row from the whole archived records (the
  `derive_source_dna_clips` rebuild path, same as the keyless-row
  migration), or the old rows keep the old names and a copy named the new
  way would not meet them. Until re-keyed, treat old rows as fail-closed
  by setting the pages back to None, never as current. A job that cuts a library master records the full manifest rows on
  `sourceLibraryMasters`; execution rebuilds masters only from a whole record
  and otherwise fails `source_recipe_cut_invalid`. The bound `sourceLibraryId`
  and hash never move; look recipes, text rules, order size and legal checks
  are untouched. A page with no library behaves exactly as before. When the
  library is used up too, the 409 keeps the code and adds
  `X-RT-Zero-Reason-Help: needs new footage ... (control-plane-pad #227)`.
- Job `constraints` accepts `sourceWindowExclusions` and `priority`
  (`"low_runway"`); unknown keys and values are ignored and kept on the job,
  never an error. The Lab starts every job at creation, so ordering by
  priority is the Worker's job. Capabilities add `supportedConstraints` only
  with `CONTENT_LAB_ADVERTISE_SUPPORTED_CONSTRAINTS` set, because the
  deployed Worker rejects unknown capabilities fields.
  Legacy async jobs without recoverable checkpoints fail closed after runtime
  replacement; generated jobs with durable provider identity retain their
  original prompt reservations while the same job resumes. Source-window
  reservation and source-import restart rules remain independent.
- `POV — Scenic` is commissioned through the same page-scoped source recut
  executor as Night Core and Dirtbike. It may use only the exact source library
  bound to that Master Pages row; it may not borrow another page's footage or
  fall back to AI generation.
- Dossier projects the same ShipStream manifest's approved cuts as a separate
  page-scoped derivative library. Every displayed cut must retain its exact R2
  key, output SHA, parent SHA/type, source window, speed, output duration, media
  facts, and review record. Approved cuts never become source masters, never
  widen across pages, and never change the executable source-library version.
- Source-link intake requires the authenticated control-plane lane, one exact
  current Master Pages intent/hash, and the matching complete, commissioned
  sourced-video format/profile. `CONTENT_LAB_SOURCE_IMPORT_HOSTS` is a required
  comma-separated server-owned host allowlist; exact hosts and their real
  subdomains are accepted, while unconfigured, private, or unlisted hosts fail
  closed. Permanent source URLs may retain necessary platform parameters, but
  tracking parameters are removed and credential-bearing query parameters are
  rejected before durable storage. Intake runs through a two-job global gate
  with one active job per page, bounded TLS-verified yt-dlp/ffmpeg subprocess
  groups, disk/workspace/duration/byte preflights, and complete partial cleanup.
  It returns a durable job artifact only after normalization to muted
  H.264/yuv420p 1080x1920 at 30fps, preserving normalized and original download
  hashes, byte counts, and media facts. An input already matching that exact
  refillable contract is retained byte-for-byte without another encode.
  Source-import artifact URLs use only the
  configured `CONTENT_LAB_PUBLIC_ORIGIN`, which must be a bare HTTPS origin
  before intake can create or restart a job; the separate
  `CONTENT_LAB_CONTROL_PLANE_ORIGIN` remains the authority for reading page-vault
  media from Control Plane. Source imports try public downloads first; only an
  exact YouTube host's authentication refusal may use a private copy of the
  configured cookie jar. They never probe browser stores or modify the original.
  Copies stay in the OS temporary directory's private `ytdlp-private-jars/`
  scratch root and are removed on success, failure or cancellation. Startup
  cleanup runs before imports in the single-process runtime and skips original
  jars, links and non-scratch files;
  it never follows a symlinked scratch root or removes import/publication evidence.
  Content Lab never admits that artifact into
  ShipStream or mutates the page source manifest. A repeat with
  the same request and idempotency key may resurrect only the exact
  `source_import_runtime_restarted` failure; it reuses the job id under the
  current runtime after cleaning its artifact root. A status read retires an
  active import after its six-hour bounded runtime, measured from the latest
  restart, and sends it through that same idempotent restart path. Every other
  terminal failure remains terminal.
- ShipStream `content_lab_page_source_import` manifests are executable only
  when their authority repeats the exact Control Plane page id, page handle,
  Notion page id, and replacement eligibility required by the active Master
  Pages projection. For a registered external page the Notion page id it
  repeats is an explicit null; see the sourced-video exception above.
- Signed job download and thumbnail URLs use one per-job credential. The
  operator rotation CLI (`python -m services.job_token_rotation`, which is
  included in the production image) requires an explicit absolute existing job-store path,
  one job id, a dry-run job revision, and `--apply`; it changes only a terminal
  live job under the existing cross-process store lock and atomic save. Missing
  or archived jobs are no-ops, active jobs refuse, and a changed job revision
  refuses until a new dry-run. Output contains metadata and revisions, never a
  token. A clip must carry the router-consumed artifact root, source mapping,
  and clip/thumbnail path, name, SHA-256 and positive byte size. An existing
  rotation audit must have exactly UTC time, a closed reason and count;
  malformed or unknown audit fields refuse unchanged instead of discarding
  history. Applying a rotation requires the
  job-store's immediate directory to be owned by the operator and inaccessible
  to group and others; the tool never changes directory permissions. A
  pre-existing atomic-save temporary file for that writer also refuses rather
  than being truncated. The stored audit records UTC time, a closed reason and count. A
  rollback must never restore a previous token; rotate forward again if needed.
  Already-issued URLs cease to work after rotation, so the operator must
  coordinate downstream consumers before applying it.
- A publishable caption render requires exact caption text and a complete page
  style: font, size, color, position, alignment, and line balance.
- Caption rendering checks the selected installed font's character table before
  drawing. A missing glyph refuses the entire caption as
  `CAPTION_GLYPH_MISSING`; text without a letter or digit refuses as
  `CAPTION_NO_TEXT`. Never drop unsupported characters or draw a missing-glyph
  box into a publishable overlay.
- Resolve fonts only from Content Lab's installed, advertised TikTokSans files.
  Unsupported, missing, or unreadable font bytes fail closed.
- `/fonts` supplies explicit font MIME types and strong SHA-256 ETags, with a
  one-day public cache or one year immutable for a matching 8+ hex `?v=` hash prefix.
  Digest reuse is bounded to 128 file identities; changed bytes revalidate.
- Explicit caption line breaks must survive rendering. The line-balance control
  may add balanced breaks inside each explicit line but may not remove an
  explicit break or change word order.
- Return deterministic 1080x1920 overlay bytes plus caption, style, font, plan,
  and artifact hashes so downstream Rail receipts can bind the final post bytes.
- Legacy quality-gate calls retain the established centered burned_003 geometry.
  Typed calls validate the overlay against the exact declared position,
  alignment, and offset instead of forcing every page back to that legacy look.
- Do not publish or queue a TikTok post from Content Lab without explicit user
  authorization.
- The Pipeline intake password comes only from the server-side
  `DEFAULT_INTAKE_PASSWORD`, read per request. Unset or blank makes
  `/api/pipeline/mint-alias` and `/intake` return 503
  `intake_password_not_configured` before any alias, Notion or roster write.
  Never add a fallback default or ship an account password in the frontend.
- The machine roster refresh and roster snapshot share one sanitized canonical
  Master Pages projection. Refresh returns that projection's exact count and
  full SHA-256 content hash plus a server-owned completeness flag; consumers may perform
  destructive alias retirement only when a subsequent snapshot matches both.
  Raw Notion row count is diagnostic only and must never stand in for the
  projected page count.

- Prepared-post rendering accepts an immutable slot/source/caption/treatment
  request. The source must already have the requested video grade, speed and
  crop, proven by source-bound applied-video evidence. Caption style belongs to
  final rendering and may change without regenerating an otherwise matching
  source. Unknown or different video provenance requires regeneration. This renderer adds the typed caption,
  the page frame's letterbox and delivery encoding only; it never repeats grade, crop or speed.
  An optional slot-treatment `frame` (16:9, 1:1, 3:4, 4:3; absent or 9:16 is full-bleed) keeps
  the centred band of the 1080x1920 picture on plain black and draws the caption in the middle.
  An explicit saved `frameFit` shapes the cut: the sourced and generation executors cut a framed page's clip
  into its band on the black 1080x1920 canvas. `frameFit` (legal only with a non-9:16 frame)
  is `fill` (the clip crop evaluated against the band) or `fit` (the whole zoomed source window
  contained in the band); the pad comes after the grade, so the
  letterbox is idempotent on such clips. Geometry lives in `services/page_frame.py`, pinned by
  the shared Team 2 fixture table; unframed cuts stay byte-identical. A framed cut runs on
  square display pixels (an anamorphic master is stretched first) and never refuses a source:
  when ffprobe cannot prove a fit cut's display size, or the source is under 2 px, that clip is
  cut fill and the fallback is logged and retained as `frameCut` on the durable clip manifest.
  Recipes without `frameFit` keep the established full-canvas cut until a caller explicitly selects a mode.
  The frame is not source treatment: existing sources stay reusable when a page changes frame
  (they post through the centre band); new cuts carry the page's frame and fit.
- Prepared artifacts require source-byte verification and upright square-pixel
  near-9:16 input at least `CONTENT_LAB_POST_RENDER_MIN_SOURCE_HEIGHT` pixels high
  (default 768, the floor it always had; an operator may lower it, e.g. to 720 for
  the common HD tier). `post_render.source_geometry_refusal` is the single rule, shared
  with source-duration repair. Exact and chroma-aligned frames
  scale directly; native provider frames within three percent of 9:16 are
  center-cropped at the edge and scaled to 1080x1920 before caption composition
  so provider sizing cannot stretch or block otherwise usable vertical media.
  Delivery never changes the grade, speed, font or caption style. Missing/unspecified input pixel
  aspect retains the full coded frame and gets explicit square-pixel metadata
  during encoding; an explicit non-square ratio remains rejected. Artifacts require
  real final H.264/yuv420p probing, complete video decode, and a QA frame extracted
  from the final MP4. Exact receipt bytes bind the final/source/caption/treatment
  and QA hashes to the slot, page, program, account and device. The control-plane
  artifact store owns admission; a renderer receipt alone is not ready authority.
  In-app caption pairs share a 30 fps filter clock before the clean and burned
  paths diverge, so the same fractional source tail yields the same frames.
- Prepared delivery caps final video at 22 MiB and QA JPEG at 2 MiB. One automatic
  bitrate retry, aimed at 85% of the cap, may fit the video budget without changing
  content or treatment.
  Persistent overflow or failed decode yields no artifact result. Subprocesses
  have bounded output and process-group lifetime and cannot use network protocols.

- New generated and sourced outputs emit `content-lab.source-treatment.v1`
  evidence after actual rendering and output hashing: source SHA, normalized
  video treatment, full source recipe context, recipe hash and generation job.
  The artifact serializer also reconstructs that receipt for a completed
  generated, sourced-video, or slideshow job only when the persisted clip
  already carries its applied speed and crop and the exact registered recipe
  still matches the job's recipe hash. This recovers paid outputs created while
  receipt serialization was missing without asserting treatment for older
  receiptless clips.
  Recovery crops inherit proven parent video treatment; they never assert the
  current desired treatment for historical bytes. `sourceRecipeTreatment` is
  recipe context and does not claim a caption overlay already exists.
  A recovery crop binds its new job and exact registered recipe context while
  retaining the unchanged parent video treatment and `derivedFrom` lineage.
  Truck replenishment reuses a preserved master only when its exact producer
  receipt proves the requested video grade, speed and crop. Missing, malformed
  or mismatched treatment skips that master and allows normal fresh generation;
  caption-only changes still permit reuse. This does not grant content approval.
- `services.ffmpeg.run_color_correct` serializes its ffmpeg subprocesses within
  each service process so simultaneous asynchronous refill jobs cannot exhaust
  container memory during 1080x1920 libx264 encoding.
  For PQ (`smpte2084`) or HLG (`arib-std-b67`) inputs, restore only the probed
  colour tags after the RGB round trip, preserving the source matrix. Missing
  or unknown fields stay unknown; never infer BT.2020 primaries or limited
  range from transfer alone. Other/unknown transfers keep the existing encode
  arguments. A complete BT.2020 tuple logs `hdr`; declared PQ/HLG with partial
  or mixed metadata logs `hdr_partial_or_mixed` and still restores each known
  field. This diagnostic does not convert the pixels or strip HDR tags.
  The bounded local colour probe runs off the event loop, and this
  metadata repair does not add tone-mapping or repeat video treatment.
- Durable preparation is exposed at `/api/control-plane/v1/post-renders`.
  Every request requires the existing control-plane bearer and exact
  `X-RT-Page-Id`; enqueue also requires `Idempotency-Key`. Status, retries,
  provenance updates and final/QA/receipt downloads use the same page boundary.
  No endpoint accepts a source URL or local path.
- `CONTENT_LAB_POST_RENDER_ROOT` must name persistent private storage. Two OS
  worker permits bound concurrency; per-job locks are explicitly unlocked before
  close. SQLite WAL holds requests, attempts and idempotency records. Restart
  recovers a completed hash-bound output before rerendering; partial attempts
  remain unservable. Transient retries back off and stop after three attempts.
  Downloaded attempt `source.mp4` files are disposable scratch and are removed
  after successful or failed execution, including partial fetches. Cleanup must
  preserve final artifacts, receipts and the original attempt outcome.
- Prepared source fetch uses only the configured HTTPS
  `CONTENT_LAB_POST_RENDER_SOURCE_ORIGIN` (production machine ingress:
  `https://content-buckets.risingtidesviral.com`)
  and fixed pending-artifact source route, authenticated with server-owned
  `CONTROL_PLANE_SERVICE_ID` / `CONTROL_PLANE_SERVICE_SECRET`. Redirects,
  unexpected MIME/encoding, missing lengths and source-SHA mismatches fail.
  This setting never falls back to `CONTENT_LAB_CONTROL_PLANE_ORIGIN`, which
  remains the browser ingress for existing page-vault media. Source preparation
  does not acquire a phone lease.
- Missing or mismatched source-video evidence becomes a per-job
  `regeneration_needed` state, leaving other jobs available. A zero-attempt job
  may accept an authenticated provenance revision while its immutable slot,
  source, caption and requested treatment stay identical. Original enqueue
  idempotency records remain immutable; replay returns current job status.
  After a repaired source route, a fresh authenticated idempotency key may
  reopen the identical job only when it exhausted all attempts with
  `source_response_rejected`; replaying that recovery key only observes the
  current job.
- The fresh-source-copy render (`services/slot_source_regeneration.py`) waits
  for its dispatched render at most the cut's ffmpeg encode timeout plus
  `RENDER_WAIT_GRACE_S`. A render still running then is cancelled on the loop,
  the process-wide render lock is released, and the attempt fails as the
  retryable `source_regeneration_render_timeout`, so one hung render cannot
  hold its job `running` or block later copies.

- Replicate video generation (`providers/replicate.py`) makes at most four
  create attempts on HTTP 429 (honouring capped `retry_after`), 500/503 or
  ConnectError/ConnectTimeout. A 500/503 response does not prove that creation
  failed: retrying sends another POST and can create a second paid prediction.
  Submission 502/504 and ambiguous read/write failures are not retried.
  Poll transport/429/5xx/unparseable replies retry the same prediction within
  its 600-second deadline and consecutive-fault limit. A failed prediction
  with `(code: PA)` permits one resubmission; other failed/canceled predictions,
  credit (402) and other submission errors are terminal. Deadline or persistent
  poll loss triggers best-effort cancellation. Model, input and recipe-pinned
  provider never change between these attempts.
- A zero-output provider failure keeps the terminal `provider_generation_failed`
  status contract and additionally persists `providerFailure` (closed `class`,
  provider, model, call index, prediction id, bounded detail) in the job store
  only; the Control Plane's strict status schema is unchanged.
- AI generation reserves prompt combinations only for queued or running jobs.
  A confirmed Replicate moderation refusal (class `moderation`, prediction id,
  "Replicate failed:") retains its prediction. Only an exact E005 refusal
  (with no embedded HTTP status) may be retried, at most twice
  for that planned call (`services/moderation_retry.py`), each time with the
  next fixed, deterministic prompt rewording; provider, model, safety settings
  and the immutable prompt plan never change and no alternate engine is used.
  Other moderation-class text (a 429/5xx from the provider's moderation
  dependency, failed-prediction logs that mention "safety") is never retried.
  Any standalone 4xx/5xx number in the message outside a URL (`Error code: 503`,
  `429 Too Many Requests`, `HTTP Error 503`, `{"code": 500}`, `status_code=429`,
  …) blocks the retry even when `(E005)` is present; the real E005 message
  carries no number.
  A rewording never adds a subject the prompt lacks: person wording applies
  only to prompts that depict people, and a person term preceded in its clause
  by a negation ("no people", "without any people", "free of people") does not
  count; "figure(s)" and "body/bodies" are not person terms. Apart from that
  negation, the text rule never treats a person term as nobody. A catalog family whose prompts
  name a person only as the camera ("shot from an adult's eye level") or as a
  thing to leave out ("no ..., visible people") is listed in
  `services/moderation_retry.py` `PEOPLE_FREE_FAMILIES` (today christmas-pov),
  and its retries never get person wording; a test checks every listed family
  against the catalog. An attempt row already reserved keeps the
  reconstruction its `promptHash` records, including person wording from
  before its family was listed, so replacement can poll the paid prediction. The per-attempt cost table is
  pinned equal to the `recipes/generation` catalog by a test.
  Retries draw on a per-page UTC-day budget
  (`CONTENT_LAB_MODERATION_RETRY_DAILY_BUDGET`, default 6, 0 disables),
  counted from every job's durable `generationAttempts` rows; first attempts
  never consume it. Each retry has its own prediction checkpoint key `i:k`.
  A retried clip records the sent `promptHash`, the plan's `basePromptHash`
  and `promptVariant`; recovery accepts a variant hash only from a succeeded
  attempt row of that call. Each attempt records its estimated cost, and the
  job keeps `moderationRetryCostUsd`. When retries or budget are spent (or the
  refusal is not an exact E005), the refusal stays
  terminal with a named `terminal` reason in `providerFailures`, and only the
  other distinct candidates of the original plan continue; the status contract
  is unchanged. Persist every failure in the private job store and count only
  successful calls as completed. Credit (402), provider auth (401/403,
  including "Error code: 401" raised inside the moderation check, whose
  errorDetail is `moderation model HTTP 401`/`403` so it is not read as our
  token; our own token keeps `HTTP 401`/`403`), transport,
  ambiguous submission and other failures are never retried and still stop the
  remaining plan.
  Provider failures preserve already treated, claimed outputs as a
  completed underfilled batch, retaining the provider error and planned/completed
  call counts. Artifact count stays truthful; downstream refill plans the deficit
  with a new job rather than replaying the failed provider call. All-zero-output
  failures, explicit cancellation and changed page strategy retain their failure behavior.
  Final clip admission applies the same active-only prompt rule while retaining
  completed output SHA rejection and within-job prompt exclusion.
  Completed prompts remain approved inputs for fresh rendering; prompt text is
  not consumable media inventory. A new refill uses a new durable job, while
  idempotent replay returns the original job and downstream output-byte checks
  continue to prevent duplicate asset admission. Source-video window reservations
  remain unchanged.
- New Replicate generation jobs durably record submission intent before the
  request and the accepted prediction id before polling. Resumption validates
  the exact model/input hash and polls that same id; an intent with no known id
  is ambiguous and must never be submitted again. The existing one-time PA
  interruption retry remains bounded across restarts. Processing deadlines do
  not reset; an already-completed prediction may still be read after downtime.
- `POST /api/control-plane/v1/job-receipts/by-idempotency-key` is a side-effect-free
  lost-ack read. It requires the app API key and Control Plane bearer, scoped
  page/lane/idempotency headers, and the exact original job-create JSON body.
  It returns only the job ID and status when the durable key and canonical
  request hash match and the saved status is queued, running, completed, or
  failed. Missing, foreign, archived, mismatched, or legacy-unhashed jobs
  require reconciliation; malformed saved statuses fail as unavailable. The
  lookup must not start or resume work. JSON true reconciles only when that
  exact body is already the stored original (jobs saved while true still
  passed the old isinstance check). A true that matches no stored job is a
  400 and creates no row.
- Application shutdown pauses checkpointed generation instead of deleting its
  paid artifacts. Authenticated, exact-page status/idempotency reads resume the
  same active job after replacement. A kernel-held per-job lock prevents two
  runtimes driving it, and the existing JSON transaction lock also serializes
  cross-process writers. Lock-file presence alone is not ownership. Explicit
  cancellation and legacy jobs without checkpoints remain terminal.
- Recovery verifies preserved artifact paths, sizes and hashes and rechecks
  the current page intent, recipe and executor. Completed calls/crop sets are
  retained exactly; unfinished candidates render into a separate directory so
  they cannot overwrite claimed bytes. Incomplete crop sets are never admitted
  as complete calls. Corrupt recovery evidence remains private for inspection;
  it is not served or replaced by fresh paid work. No provider safety, caption,
  sound, treatment, public status schema or downstream QA rule changes.
- `silhouette-truck` is a still-first format. FLUX.2 Pro creates one native 9:16
  photograph of exactly two embracing adult silhouettes beside one complete
  pickup in a field; WAN/I2V, anchor drift, and synthetic motion are not legal
  substitutes. Retain the exact provider image and its hash in the artifact
  manifest, then hold that image without pan, zoom, or interpolation in a
  seven-second 1080x1920 MP4 so the existing caption, sound, QA, and posting
  contracts remain unchanged.
- `recipes/generation/silhouette_stills.v1.json` versions only the silhouette
  replacement. Keep the shared prompt catalog and unrelated format/profile
  versions unchanged so switching silhouettes does not invalidate other pages.

- Boat pages use varied MiniMax/Hailuo text-to-video with the existing five-way
  dual-plus-triptych crop, without a fixed boat-image anchor. The scoped
  `recipes/generation/boat_minimax.v1.json` changes only boat generation;
  preserve unrelated prompt/provider versions and use the existing boat inventory.

- `recipes/generation/truck_scenic.v1.json` adds one provider to truck-scenic
  alone: `local-h3`, the MiniMax H3 model on the studio Mac's ComfyUI (16:9
  1344x768 master, 158 frames at 24 fps for the six-second request, zero
  cost). `load_prompt_catalog("truck-scenic")` applies it on top of the
  bundled catalog; no other format loads it, so no other format is offered
  `local-h3`. It holds no prompts or family settings and does not version
  truck-scenic, which stays pinned to `prompt_modules.v1.json` (truck prompt
  edits still go there). Saved Hailuo truck selections therefore keep their
  versions. A page's `local-h3` selection pins that provider's model,
  `base_input` and controls through its own Dossier selection version, so
  editing `local-h3` asks those pages to re-adopt. Hailuo stays the bound
  default; a page renders locally only when its Dossier selection picks
  `local-h3`, and that selection resolves only while `COMFYUI_URL` (or the
  local worker queue) is configured. `local-h3` is a landscape master, so the
  family's five-way dual-plus-triptych crop runs as it does for Hailuo.

- `XMAS` pages using `ai_video` resolve to `pov-seasonal:master` through the
  format registry. The first seasonal prompt module is `christmas-pov`.
  `recipes/generation/christmas_pov.v1.json` owns the Christmas village walks,
  neighborhood drives, and Alpine overlooks. Replenishment requests one
  eight-second portrait clip per MiniMax H3 Highspeed Replicate call, reserves
  $0.24 against the existing budget, and removes provider audio with a video
  stream copy before delivery. Dossier advertises the fixed settings without
  a source library or reference image. The slideshow source contracts are separate.
  The same catalog also lists `local-h3-vertical` (the same H3 model on the
  studio Mac's ComfyUI, 9:16, eight seconds, zero cost) as an opt-in second
  visual model. H3 Highspeed stays the bound default; a page uses the local
  engine only when its Dossier selection picks it, and that selection resolves
  only while `COMFYUI_URL` (or the local worker queue) is configured. The local
  option lives in this format-scoped file so no other format is offered it and
  no other format's catalog version changes.
  Changing this file's bytes changes the `christmas-pov` executor and format
  contract pins, and the Lab keeps no earlier catalog for recovery. A saved
  `pov-seasonal` job checks its admission pins against the deployed ones
  before checkpoint recovery, so a queued or running job, including one with a
  paid prediction in flight, fails as `recipe_executor_unavailable` after the
  new catalog deploys. The Lab has no switch that stops new `pov-seasonal`
  jobs, so an empty queue alone is not safe: a refill accepted after that
  check is admitted under the old pins and can start a paid prediction that
  the new catalog cannot recover. Before deploying a catalog change:
  1. Pause new `pov-seasonal` submissions at their source: stop the Worker's
     refill (runway) orders for every page on the recipe.
  2. Drain: let each active `pov-seasonal` job finish or fail, and confirm
     that no job for those pages is `queued` or `running`.
  3. Deploy, then re-adopt each page's Dossier selection.
  4. Only then resume the Worker's refill orders for those pages.

- `GET /api/health` reports the most recently completed ffmpeg/yt-dlp
  executable check. Startup checks both off the event loop before serving.
  A request after the 60-second freshness interval starts at most one
  background refresh; concurrent probes return the last completed result
  without launching their own commands. A failed or missing tool, including
  an executable permission error, reports degraded after the refresh and
  records a fresh check time so repeated probes cannot spin new checks.
  The additive `generate_path` object has `default_engine` (`comfyui` or
  `replicate`), `replicate_fallback_enabled` (boolean), and `comfyui_available`
  (boolean). The default is configured, based on `CONTENT_LAB_BACKEND_ORDER`,
  the selected order file
  (`providers/backend_order.json` when `on`), and the ComfyUI target
  (`COMFYUI_URL` or the `LOCAL_WORKER_KEY` worker queue). Read the default and
  availability together as three states: `replicate`/`false` means no configured
  local default; `comfyui`/`false` means configured but unavailable or not yet
  probed; `comfyui`/`true` means last observed available. Availability uses the
  default local engine's last `_state` mark for a URL (unknown is `false`), or
  the worker queue's in-memory `worker_ready(max_queue)` result. This is a coarse
  signal, not a capacity guarantee or per-job evidence. Never add a network
  probe on the event loop or block the 60-second tool-refresh contract in
  `tests/test_health_tool_latency.py`. It describes the DEFAULT Generate
  provider (`POST /api/video/generate` with no `provider` form field,
  `wan-t2v`), not per-job routing; per-job truth stays in the job entry's
  `served_provider`, `billing` and `backend_attempts`. Agent renders and other
  `local_only` requests never fall back to paid providers, regardless of this
  flag. This anonymous object exposes no secret, URL, host or key. See
  `docs/generate-path-status.md` for the HQ collector contract and examples.
  Keep the existing anonymous provider and budget fields unchanged;
  readiness remains a separate endpoint.

## Work Guidance

- The production Docker image uses explicit COPY paths. Include every required
  backend module and import `app` during the image build; checkout-only imports
  are not proof that the packaged service can start.
- When production Python requirements need native compilation, install the
  compiler and headers only in the same Docker layer as pip installation, then
  purge them before that layer ends. Verify the full image imports the native
  extension and contains no compiler.
- Reuse the current TikTokSans fonts and production Burn geometry. Do not add a
  parallel caption-style vocabulary or silently substitute a font.
- Keep browser preview, backend render, and Rail consumption on one versioned
  contract; unknown fields and clipped output are errors, not fallbacks.
- The hosted API and the port-8002 Burn runtime must call the same renderer
  module and return the same versioned schema and hashes.

## Verification
- Run `python -m pytest -q tests/test_slideshow_upload_cleanup.py tests/test_slideshow_upload_limits.py`
  for slideshow upload limits, cleanup and off-thread cropping.
- Run `pytest -q tests/test_telegram_schedule.py tests/test_telegram_api.py tests/test_telegram_bot_safety.py tests/test_telegram_auth_and_send_confinement.py tests/test_sound_assignments_send.py`
  for inert legacy schedules, retired schedule routes, the send-only bot
  lifecycle, API authentication and explicit sound-assignment sends.
- Run `pytest -q tests/test_generated_media_retention.py tests/test_source_import_flat_retention.py tests/test_scrambler_private_retention.py tests/test_slideshow_runner_ownership.py tests/test_truck_recovery_runner_ownership.py`
  for retention deadlines, malformed-job holds, probe fairness and protected media ownership.
- Run `pytest -q tests/test_retention_descriptor_plan_peer_probe.py tests/test_retention_directory_descriptor_peer_probe.py tests/test_retention_resolver_plan_peer_probe.py tests/test_layerb_loop_recipe_runtime.py`
  for read-only whole-job artifact holds and advertised loop metadata against
  synthetic native frame/audio renders without providers.
- Run `pytest -q tests/test_source_recipe_applied_transforms.py`
  for the gated source.recipe projection: actual Scrambler render speed,
  applied reverse/mirror/split and Layer B loop flags, flag-off output and
  per-cut reset, against the real executor with media calls stubbed.
- Run `pytest -q tests/test_feed_snapshot_eligibility.py tests/test_scrambler_feed_pull.py tests/test_scrambler_feed_pull_producer.py tests/test_scrambler_feed_sync.py`
  for exact-byte feed snapshots, publication barriers, recovery age and source eligibility.
- Run `pytest -q tests/test_usagesum_pull_standalone.py tests/test_usagesum_pull_reader_integration.py tests/test_originality_shadow.py`
  for the default-off private summary pull, its independent switch and the current reader seam.
- Run `pytest -q tests/test_health_tool_latency.py tests/test_smoke.py`
  for nonblocking single-flight tool refresh, missing-tool degradation and
  the public health response.
- Run `pytest -q tests/test_local_worker_status.py` for the local-worker
  wake line, the one STUCK alert, `GET /api/local-worker/status`, and the
  `/api/ready` queue report.


- Run `pytest -q tests/test_generation_budget_request_boundaries.py` for queued
  UTC rollover, current-day refusal and each bounded HTTP-create retry debit.

- Run `pytest -q tests/test_generation_budget_pricing.py tests/test_generation_budget_debits.py tests/test_generation_budget_failclosed.py tests/test_generation_budget_refusal_contract.py tests/test_video_api.py`
  for actual payload cap boundaries and operator-ID collisions, indexed accounting, immutable
  migration/audit, corruption/loss refusal, and preserved partial paid outputs
  within the existing status schema.

- Run `pytest -q tests/test_generation_budget_raw_submissions.py tests/test_replicate_text_removal.py`
  for repeated raw creates, actual ledger totals, exhausted caps and the explicit
  zero-budget stop without paid requests.

- Run `pytest -q tests/test_ytdlp_download_diagnostics.py tests/test_control_plane_source_import_service.py tests/test_control_plane_source_imports.py`
  for private cookie-copy ownership, crash leftovers, failed/cancelled attempts,
  original preservation and existing bounded source intake; subprocesses are stubbed.
- Run `pytest -q tests/test_job_token_rotation.py` for dry-run secrecy,
  job-scoped compare-and-set, cross-thread store-lock serialization, archived
  no-op, malformed metadata/audit refusal, private-directory and temporary-file
  guards, and old/new download and thumbnail credentials on synthetic artifacts.
- Run `pytest -q tests/test_source_runtime_reconciliation.py` for read-only plans,
  retired-runtime/revision/claim checks, completed and delivered-history preservation,
  failed-write cleanup, and real same-key import retry after legacy adoption.
- Run `pytest -q tests/test_source_runtime_startup.py` for mount/device and runtime
  identity proof, live/current/unknown owner preservation, alternate worker layouts,
  the actual entrypoint's single-worker setting, and real app lifespan ordering.

- Run `pytest -q tests/test_font_static_headers.py tests/test_static_path_confinement.py`
  for font MIME/cache headers, changed-byte validators and static path containment.
- Run `pytest -q tests/test_hdr_color_matrix.py tests/test_ffmpeg_cc.py tests/test_ffmpeg_encode_timeout.py`
  for PQ/HLG metadata preservation, unchanged SDR arguments, decoded pixel
  parity, probe offloading, and bounded encode cleanup. Committed synthetic
  SDR and HLG fixtures in `tests/fixtures/real/` supply the probe-path tag
  checks. The real PQ master excerpt stays a named opt-in:
  `HDR_FIXTURES_DIR=/path/to/hdr-fixtures pytest -q tests/test_hdr_color_matrix.py::test_hdr_render_restores_matrix_tag_and_keeps_pixels_identical`
  When `HDR_FIXTURES_DIR` is set, a missing required file fails that run.
  See `tests/fixtures/real/README.md`.

- Run `pytest -q tests/test_upload_login_account_data.py tests/test_upload_login_lifecycle.py tests/test_upload_api.py tests/test_upload_locking.py tests/test_upload_cookies.py`
  for literal account transport, login subprocess ownership and existing
  upload/cookie behavior without launching a browser. Spawned-process races
  cover competing claims and cancellation before the winning claim is saved.

- Run `pytest -q tests/test_visual_admission.py` for observed boat-frame OCR
  noise, short readable text, rotated single-frame text, complete coverage,
  unavailable providers, exact-byte binding, and cached-decision behavior.
- Run `pytest -q tests/test_source_byte_facts.py` for exact artifact-byte audio
  and visual inventory, cached evidence integrity and scoped Control Plane
  serialization.

- Run `pytest -q tests/test_control_plane_capability_auth.py` for the capability Bearer boundary and unchanged authorized response.
- Run `pytest -q tests/test_managed_photo_reservations.py tests/test_control_plane_image_video_execution.py tests/test_job_store_compaction.py`
  for authenticated photo holds, exact replay, concurrent legacy planning,
  exhaustion, archived reservations, and the two-failure photo-job cooldown.
- Run `pytest -q tests/test_artist_carousel_format.py tests/test_content_format_contracts.py tests/test_no_silent_zero_plan.py`
  for the pool-only photo carousel format: both registries and the
  format-contracts read against the vendored Worker validator, page admission,
  a zero capability with a named reason on listed and unlisted pages, refused
  job creation with no Syzygy call, and the listed page's library-free Dossier.
- Run `pytest -q tests/test_pool_bootstrap_capabilities.py tests/test_pool_supplied_pages.py`
  for pool slideshow discovery, registered recipe priority, the real HTTP
  registry and job snapshot path, and unlisted page capacity.
- Run `pytest -q tests/test_control_plane_external_pages.py` for external-page
  auth, refusals, real-roster resolution by source imports, clip jobs and
  capabilities, Notion sync survival, fleet projection exclusion and DELETE scope.
- Run `pytest -q tests/test_shipstream_source_manifest.py` for exact page-source
  projection, including the external-page null-Notion-id exception and every
  shape it still refuses.
- Run `pytest -q tests/test_northstar_slideshow_library.py tests/test_control_plane_slideshow_execution.py tests/test_coffee_slideshow.py`
  for page-owned Syzygy library subjects: an external page's ingredients and
  jobs address `syzygy:<lane>:<reserved exact-page subject>` on both commissioned lanes, a
  Rising Tides page keeps its handle subject, and registration refuses a
  subject another roster page derives.
- Run `pytest -q tests/test_production_image_imports.py` for isolated imports from
  the Dockerfile's backend file selection. Build the Docker image for release;
  its app-import smoke check must pass before deployment. Confirm TgCrypto can
  build for the target architecture during dependency installation and that
  `gcc` is absent from the completed image.
- Run `pytest -q tests/test_generation_restart_recovery.py tests/test_replicate_generation_retry.py`
  for paid-request identity, ambiguous submission, shutdown, crop recovery,
  processing deadlines and cross-process checkpoint transaction checks.
- Run `pytest -q tests/test_generation_moderation_retry.py tests/test_generation_moderation_isolation.py`
  for bounded varied moderation retries, the daily retry budget, fail-fast
  credit/auth classes and restart of a retried call.
- Run `pytest -q tests/test_post_render_jobs.py tests/test_source_treatment.py`
  for durable crash/retry/lock/auth/source-grant and applied-video provenance checks.
- Run `pytest -q tests/test_post_render.py` for prepared rendering, actual MP4
  decode, treatment-once preservation, byte-budget retry and bounded failures,
  and the burned-frame caption ink check (`CAPTION_NOT_DRAWN`, `CAPTION_LOW_CONTRAST`, change against
  the box-only reference frame, recorded in `decode.json` as `caption_ink_share`).
- Run `pytest -q tests/test_page_frame_geometry.py tests/test_page_frame_cut.py
  tests/test_page_frame_no_frame_identity.py tests/test_page_frame_gate.py
  tests/test_page_frame_render.py` for page-frame table parity, the band-aware
  cut, unframed byte identity, gate identity and measured real renders
  (`PAGE_FRAME_QA_DIR=<dir>` keeps QA frames and writes `lab-matrix.md`).

- Run `pytest -q tests/test_no_shipped_default_password.py` after `npm run build`
  in `frontend/`; it fails if a retired credential (stored only as a SHA-256
  digest) appears in backend or other repository sources or the built bundle.
  Run `pytest -q tests/test_pipeline_api.py` for the intake-password 503 path.

- Run `pytest -q tests/test_caption_render_contract.py` for the typed caption
  contract, including the glyph gate (`CAPTION_GLYPH_MISSING`,
  `CAPTION_NO_TEXT`) and the shared Worker/rail text vectors,
  `pytest -q tests/test_caption_glyph_admission.py` for exact
  font coverage and ordinary-caption byte parity, and
  `pytest -q tests/test_burn_and_captions_api.py` for Burn API regressions.
  Run `pytest -q tests/test_burn_quality_gate.py` for legacy and
  typed overlay placement gates. Run the control-plane recipe, generation, and
  source-execution test files together when changing a Dossier recipe schema.

- The lead's 11-18 hand-reviewed QA bodies stay outside this repo. Compare
  them with the `qa_gate_real_bodies` marker and the `lead_body_rows` fixture
  in `tests/test_qa_gate_real_bodies.py`:
  `QA_GATE_REAL_BODIES_TSV=/path/to/lead-bodies.tsv pytest -q -m qa_gate_real_bodies tests/test_qa_gate_real_bodies.py`
  When `QA_GATE_REAL_BODIES_TSV` is set, a missing TSV, a TSV with no data
  rows, or a missing referenced video fails that run. Selecting
  `-m qa_gate_real_bodies` without the variable fails too, as does any mark
  expression that selects that test only because it carries the marker. An
  unrelated exclusion such as `-m 'not slow'` still skips. Synthetic lavfi
  clips stay in the other QA gate tests:
  `pytest -q tests/test_qa_gate.py tests/test_qa_gate_stutter.py tests/test_qa_gate_wiring.py tests/test_qa_gate_generation_wiring.py tests/test_qa_gate_heal_preset.py tests/test_qa_gate_real_bodies.py`.

- Captured source-regeneration authority stays outside this repo. The retired
  parent and foreign-page checks use the `captured_parent_authority` marker
  and the `real_authority` fixture in `tests/test_slot_source_regeneration.py`.
  `CONTENT_LAB_CAPTURED_PARENT_AUTHORITY` names a directory with
  `parent-source.json` and `registered-recipes.json` from that trimmed capture:
  `CONTENT_LAB_CAPTURED_PARENT_AUTHORITY=/path/to/capture pytest -q -m captured_parent_authority tests/test_slot_source_regeneration.py`
  When that variable is set, a missing directory or either missing file fails
  the run and names the path. Selecting `-m captured_parent_authority` without
  the variable fails too, as does any mark expression that selects those tests
  only because they carry the marker. An unrelated exclusion such as
  `-m 'not slow'` still skips. A loader stand-in is not that capture.
  `pytest -q tests/test_slot_source_regeneration.py` runs the file; the two
  captured checks skip unless the directory is set.

- Finished-clip probe, ordinal intake, authenticated download and readback use
  the committed silent fixture
  `tests/fixtures/finished-clips/silent-h264-1080x1920-6s.mp4`
  (`tests/test_finished_clips.py`). That clip is synthetic black H.264. It is
  not booked custody body
  `3fc6a5414216274fc6bc0d8eb78757516782f453e4120356379fbb0344779a43`, and a
  passing probe of it does not prove those bytes. The custody check is the
  `finished_clip_custody` marker:
  `FINISHED_CLIP_CUSTODY_DIR=/path/to/custody pytest -q -m finished_clip_custody tests/test_finished_clips.py`
  The directory's expected file is that sha with a `.mp4` suffix. When
  `FINISHED_CLIP_CUSTODY_DIR` is set, a missing directory or missing clip fails
  that run. Selecting `-m finished_clip_custody` without the variable fails
  too, as does any mark expression that selects that test only because it
  carries the marker. An unrelated exclusion such as `-m 'not slow'` still
  skips. Run `pytest -q tests/test_finished_clips.py`.

## Child devlog Index

Source-import rollout compatibility: `services/source_import_layout.py` defines
an internal two-phase producer switch. Keep phase A's default flat producer until
its deployment is qualified; both stored layouts remain readable/retryable.
Retries of existing private attempts must stay private regardless of the switch.
Never restore asyncio child-watcher ownership for these process groups: retain
the owned supervisor until bounded group cleanup and final reap. Run layout,
owned-process, subprocess-cancel and source-import retry regressions for changes.

The additive `/api/control-plane/v1/job-receipts/by-idempotency-key` route
must remain an authenticated read-only exact request lookup; never start or
rewrite a job while reconciling its durable receipt. `/api/burn/import-tos`
requires its machine bearer before network/filesystem effects and uses only
SUPABASE_SERVICE_KEY, never the public-key fallback. The safety-controls
snapshot is default off and observes only bounded effective process settings.

Name-based roster dedup must skip externally owned rows and preserve their
identity and inventory. External slideshow writers must use the advertised
reserved catalog subject/libraryId; production activation requires verified
producer/consumer agreement and must not reuse the old unlanded page-id slug.
