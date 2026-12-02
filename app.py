import asyncio
import hashlib
import logging
import os
import subprocess
import time
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import URL, Headers, QueryParams
from starlette.routing import Match
from starlette.staticfiles import NotModifiedResponse
import uvicorn

import debug_logger
from project_manager import PROJECTS_DIR, ensure_default_project
from providers import PROVIDERS
from providers.base import API_KEYS
from routers.control_plane import router as control_plane_router
from routers.finished_clips import router as finished_clips_router
from routers.control_plane import generation_budget_status
from routers.post_renders import router as post_renders_router, start_workers as start_post_render_workers, readiness as post_render_readiness
from routers.control_plane_dossier import router as control_plane_dossier_router
from routers.control_plane_recipes import router as control_plane_recipes_router
from routers.control_plane_external_pages import router as control_plane_external_pages_router
from routers.control_plane_source_libraries import (
    router as control_plane_source_libraries_router,
)
from routers.pages import router as pages_router
from routers.burn import router as burn_router
from routers.captions import router as captions_router
from routers.clipper import router as clipper_router
from routers.debug import router as debug_router
from routers.projects import list_all_projects, router as projects_router
from routers.recreate import router as recreate_router
from routers.roster import router as roster_router
from routers.slideshow import router as slideshow_router
from routers.telegram import router as telegram_router
from routers.miniapp import router as miniapp_router
from routers.email_routing import router as email_router
from routers.pipeline import router as pipeline_router
from routers.upload import router as upload_router
from routers.video import router as video_router
from routers.local_worker import router as local_worker_router
from routers.agenticnews import router as agenticnews_router
import services.agenticnews as agenticnews_db
from services.post_render import source_duration_repair_enabled
from scraper.frame_extractor import profile_listing_available
from services.json_store import JsonStoreUnavailable

load_dotenv()

log = logging.getLogger("app")

FRONTEND_DIR = Path("frontend/dist")
_DEFAULT_CORS = [
    "http://localhost:5173",
    "http://localhost:8000",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:8000",
]
_EXTRA_CORS = os.getenv("CORS_ORIGINS")
CORS_ORIGINS = _DEFAULT_CORS + (
    [o.strip() for o in _EXTRA_CORS.split(",") if o.strip()] if _EXTRA_CORS else []
)


def _check_command(command: list[str]) -> bool:
    try:
        subprocess.run(
            command,
            capture_output=True,
            timeout=5,
            check=True,
        )
        return True
    except (
        subprocess.CalledProcessError,
        OSError,
        subprocess.TimeoutExpired,
    ):
        return False


def _check_ffmpeg() -> bool:
    return _check_command(["ffmpeg", "-version"])


def _check_ytdlp() -> bool:
    return _check_command(["yt-dlp", "--version"])


# Health reports the last completed tool check. A stale result starts one
# bounded refresh without making every public probe launch subprocesses.
_TOOL_CHECK_INTERVAL = 60.0
_tool_status = (False, False)
_tool_checked_at = 0.0
_tool_refresh_task: asyncio.Task | None = None


async def _refresh_tool_status() -> None:
    global _tool_status, _tool_checked_at
    results = await asyncio.gather(
        asyncio.to_thread(_check_ffmpeg),
        asyncio.to_thread(_check_ytdlp),
        return_exceptions=True,
    )
    for name, result in zip(("ffmpeg", "yt-dlp"), results):
        if isinstance(result, BaseException):
            log.warning("%s health check failed: %s", name, result)
    _tool_status = tuple(result is True for result in results)
    _tool_checked_at = time.monotonic()


def _schedule_tool_refresh() -> None:
    global _tool_refresh_task
    if time.monotonic() - _tool_checked_at < _TOOL_CHECK_INTERVAL:
        return
    if _tool_refresh_task is not None and not _tool_refresh_task.done():
        return
    _tool_refresh_task = asyncio.create_task(_refresh_tool_status())

    def report_failure(task: asyncio.Task) -> None:
        try:
            task.result()
        except asyncio.CancelledError:
            return
        except Exception:
            log.exception("health tool refresh failed")

    _tool_refresh_task.add_done_callback(report_failure)


def _api_key_status() -> dict[str, bool]:
    return {
        "xai": bool(os.getenv("XAI_API_KEY")),
        "replicate": bool(os.getenv("REPLICATE_API_TOKEN")),
        "openai": bool(os.getenv("OPENAI_API_KEY")),
    }


def _provider_status() -> dict[str, bool]:
    return {
        provider_id: bool(API_KEYS.get(provider["key_id"]))
        for provider_id, provider in PROVIDERS.items()
    }


def _log_startup_validation(ffmpeg_ok: bool, ytdlp_ok: bool):
    log.info("Content Posting Lab starting...")
    log.info("ffmpeg: %s", "ok" if ffmpeg_ok else "MISSING")
    log.info("yt-dlp: %s", "ok" if ytdlp_ok else "MISSING")
    log.info("api keys: %s", _api_key_status())
    for name in ("XAI_API_KEY", "REPLICATE_API_TOKEN", "OPENAI_API_KEY"):
        val = os.getenv(name, "")
        if val:
            # SECURITY: do NOT log any key material. /api/debug/logs is unauthenticated and returns
            # the ring buffer — logging the prefix/suffix (starts=<10>/ends=<4>) leaked recoverable
            # key fragments. Presence + length only; never the characters.
            log.debug("%s: present (len=%d)", name, len(val))
        else:
            log.warning("%s: NOT SET", name)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize structured logging before anything else
    debug_logger.setup_logging()

    # main.py runs one process, and imports cannot start before this sweep.
    # Hard-killed imports skip finally; their private scratch copies are stale.
    # Keep this before imports, not in individual workers or request handlers.
    try:
        from scraper.frame_extractor import sweep_private_cookie_jars
        sweep_private_cookie_jars()
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"cookie-jar sweep failed: {e}")

    Path("output").mkdir(parents=True, exist_ok=True)
    Path("caption_output").mkdir(parents=True, exist_ok=True)
    Path("burn_output").mkdir(parents=True, exist_ok=True)
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    ensure_default_project()

    # A Railway volume admits only one mounted deployment at a time. Verify
    # the actual mount/entrypoint before settling stopped legacy source owners;
    # other deployments retain the explicit operator reconciliation path.
    from routers import control_plane as source_runtime
    from services.source_runtime_reconciliation import reconcile_railway_startup
    try:
        reconciliation = await asyncio.to_thread(
            reconcile_railway_startup, source_runtime._jobs_path(),
            source_runtime._generation_root_path(), source_runtime._GENERATION_RUNTIME_ID,
        )
        log.info("source runtime startup reconciliation: %s", reconciliation)
    except Exception:
        # An unavailable proof or repair never adds a global startup gate.
        log.warning("source runtime reconciliation needs operator follow-up")

    # AgenticBuilderNews workspace DB + autonomous factory
    try:
        await agenticnews_db.init_db()
        # GC SAFETY GATE: the autonomous factory runs the asset GC. If any flat un-migrated
        # asset still sits at the store root, the schema isn't the enforced reality yet and a
        # legacy-named file is exposed to the glob-GC hazard that ate original VO in prod
        # (CLAUDE.md "origaudio loss"). Certify the cutover BEFORE the factory (and its GC)
        # starts; if incomplete, log loudly and DO NOT start the factory — the web app keeps
        # serving everything else, but nothing touches the asset store until the operator runs
        # `python scripts/migrate_abn_assets.py --apply`.
        from services.abn_assets import assert_migration_complete
        assert_migration_complete()
        # ...and the flat-file check is necessary but NOT sufficient: a VO file misrouted to
        # scratch/ during migration leaves the legacy back-compat symlink resolving into a
        # GC-reapable path, so once the GC runs `abn_factory._align`'s legacy fallback dangles
        # and in-flight alignment silently returns []. assert_migration_complete() can't see
        # this (it only scans for un-migrated flat files). Run the symlink audit too, so the
        # SAME gate that protects the GC also refuses to start the factory with broken VO links.
        from scripts.migrate_abn_assets import verify_voice_symlinks
        vo_problems = verify_voice_symlinks()
        if vo_problems:
            raise RuntimeError(
                "VO back-compat symlink audit failed for "
                f"{len(vo_problems)} file(s) — _align fallback would silently fail; "
                "run `python scripts/migrate_abn_assets.py --verify` and repair before "
                f"the factory may start: {vo_problems}"
            )
        import services.abn_factory as abn_factory
        await abn_factory.start_factory()
    except Exception as e:
        # The whole factory stays down when this fires, and a warning line
        # scrolls by unnoticed in deploy logs (which is exactly how the image
        # omitting scripts/ shipped ModuleNotFoundError here). Log at ERROR so
        # a never-started factory is visible without digging.
        import logging
        logging.getLogger(__name__).error(f"agenticnews init failed: {e}")

    await _refresh_tool_status()
    ffmpeg_ok, ytdlp_ok = _tool_status
    _log_startup_validation(ffmpeg_ok, ytdlp_ok)

    # Start Telegram bot if token configured
    from services.telegram import get_bot_token as get_tg_token
    from telegram_bot import (
        start_bot as start_tg_bot,
        stop_bot as stop_tg_bot,
        start_sounds_bot,
        stop_sounds_bot,
    )

    try:
        tg_token = get_tg_token()
    except JsonStoreUnavailable as e:
        # Malformed or unreadable Telegram config: keep its bytes and serve
        # everything else; Telegram routes answer 503 until it is repaired.
        log.error("telegram bot: configuration unavailable (%s); bot not started", e)
        tg_token = None
    if tg_token:
        try:
            await start_tg_bot(tg_token)
            log.info("telegram bot: started")
        except Exception as e:
            log.error("telegram bot: failed (%s)", e)
    else:
        log.info("telegram bot: no token configured")

    # Start sounds bot (independent of main bot — send-only)
    try:
        started = await start_sounds_bot()
        if started:
            log.info("sounds bot: started")
        else:
            log.info("sounds bot: not configured (SOUNDS_BOT_TOKEN missing)")
    except Exception as e:
        log.error("sounds bot: failed (%s)", e)

    post_render_jobs = start_post_render_workers()
    from routers.control_plane import start_compaction_scheduler
    start_compaction_scheduler()
    from services.scrambler_feed_pull import start_feed_pull_scheduler
    start_feed_pull_scheduler()
    # Read-only readiness diagnostics may resolve remote masters. Keep their
    # bounded owned process off startup's critical path; enqueue still enforces
    # every existing Scrambler requirement.
    from services.scrambler_preflight import run_startup_preflight, stop_startup_preflight
    preflight_task = asyncio.create_task(run_startup_preflight())
    body_error = None
    try:
        yield
    except BaseException as error:
        body_error = error
        raise
    finally:
        cancellation = await stop_startup_preflight(preflight_task)
        from routers.control_plane import shutdown_dossier_generation, stop_compaction_scheduler
        stop_compaction_scheduler()
        from services.scrambler_feed_pull import stop_feed_pull_scheduler
        stop_feed_pull_scheduler()
        await shutdown_dossier_generation()
        if post_render_jobs is not None:
            post_render_jobs.stop()

        # Stop Telegram bot
        try:
            await stop_tg_bot()
        except Exception:
            pass
        try:
            await stop_sounds_bot()
        except Exception:
            pass
        log.info("Content Posting Lab shutting down...")
        if body_error is None and cancellation is not None:
            raise cancellation


app = FastAPI(
    title="Content Posting Lab",
    description="TikTok-style video generation, caption scraping, and caption burning",
    version="0.1.0",
    lifespan=lifespan,
)


@app.exception_handler(JsonStoreUnavailable)
async def durable_store_unavailable(request: Request, exc: JsonStoreUnavailable):
    return JSONResponse(status_code=503, content={"detail": "durable state is unavailable"})

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


_APP_API_KEY = os.getenv("APP_API_KEY")
# Only routes with their own authentication may skip the API key:
# /api/miniapp/* verifies Telegram initData (HMAC over the bot token).
# /api/local-worker/* requires X-Worker-Key matching LOCAL_WORKER_KEY (503 unset).
# /api/telegram/* is NOT exempt: the bot long-polls (no webhook route), and the
# router can replace the bot token, repoint the staging group and send files.
_AUTH_SKIP = ("/api/health", "/api/miniapp/", "/api/local-worker/")


@app.middleware("http")
async def check_api_key(request: Request, call_next):
    # This exact write route checks the private machine bearer itself. The
    # browser API key must not block a valid machine request or authorize one.
    if request.method == "POST" and request.url.path == "/api/burn/import-tos":
        return await call_next(request)
    if _APP_API_KEY and request.url.path.startswith("/api/"):
        if not any(request.url.path.startswith(s) for s in _AUTH_SKIP):
            token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            key_header = request.headers.get("x-api-key", "").strip()
            if token != _APP_API_KEY and key_header != _APP_API_KEY:
                return JSONResponse(status_code=401, content={"detail": "Invalid or missing API key"})
    return await call_next(request)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Log every HTTP request with timing. Skip static files and health checks."""
    path = request.url.path
    # Skip noise: static files, favicon, frontend assets
    if path.startswith(("/fonts/", "/projects/", "/output/", "/burn-output/", "/caption-output/", "/assets/")):
        return await call_next(request)
    if path == "/favicon.ico":
        return await call_next(request)

    t0 = time.time()
    response = await call_next(request)
    elapsed_ms = (time.time() - t0) * 1000

    # Only log API routes and slow requests
    if path.startswith("/api/") or elapsed_ms > 1000:
        log.info(
            "%s %s → %d (%.0fms)",
            request.method,
            path,
            response.status_code,
            elapsed_ms,
        )

    return response


app.include_router(control_plane_router, prefix="/api/control-plane", tags=["control-plane"])
app.include_router(finished_clips_router, prefix="/api/control-plane", tags=["control-plane"])
app.include_router(post_renders_router, prefix="/api/control-plane", tags=["post-renders"])
app.include_router(
    control_plane_dossier_router,
    prefix="/api/control-plane",
    tags=["control-plane-dossier"],
)
app.include_router(control_plane_recipes_router, prefix="/api/control-plane", tags=["control-plane-recipes"])
app.include_router(
    control_plane_external_pages_router,
    prefix="/api/control-plane",
    tags=["control-plane-external-pages"],
)
app.include_router(
    control_plane_source_libraries_router,
    prefix="/api/control-plane",
    tags=["control-plane-source-libraries"],
)
app.include_router(debug_router, prefix="/api/debug", tags=["debug"])
app.include_router(video_router, prefix="/api/video", tags=["video"])
app.include_router(local_worker_router, prefix="/api/local-worker", tags=["local-worker"])
app.include_router(captions_router, prefix="/api/captions", tags=["captions"])
app.include_router(burn_router, prefix="/api/burn", tags=["burn"])
app.include_router(projects_router, prefix="/api/projects", tags=["projects"])
app.include_router(recreate_router, prefix="/api/recreate", tags=["recreate"])
app.include_router(clipper_router, prefix="/api/clipper", tags=["clipper"])
app.include_router(roster_router, prefix="/api/roster", tags=["roster"])
app.include_router(pages_router, prefix="/api/pages", tags=["pages"])
app.include_router(slideshow_router, prefix="/api/slideshow", tags=["slideshow"])
app.include_router(telegram_router, prefix="/api/telegram", tags=["telegram"])
app.include_router(miniapp_router, prefix="/api/miniapp", tags=["miniapp"])
app.include_router(email_router, prefix="/api/email", tags=["email"])
app.include_router(pipeline_router, prefix="/api/pipeline", tags=["pipeline"])
app.include_router(upload_router, prefix="/api/upload", tags=["upload"])
app.include_router(agenticnews_router, prefix="/api/agenticnews", tags=["agenticnews"])


@app.get("/api/projects", include_in_schema=False)
async def list_projects_no_trailing_slash():
    return await list_all_projects()


@app.get("/api/health")
async def health_check():
    _schedule_tool_refresh()
    ffmpeg_ok, ytdlp_ok = _tool_status
    providers = _provider_status()
    budget_status = generation_budget_status()
    return {
        "status": "ok" if ffmpeg_ok and ytdlp_ok else "degraded",
        "ffmpeg": ffmpeg_ok,
        "ytdlp": ytdlp_ok,
        "capabilities": {
            "source_duration_repair_v1": source_duration_repair_enabled(),
            # Coarse capability signal (bool) for the UI; no provider or spend
            # detail. False on the production image, which deliberately omits
            # the Playwright profile-listing fallback.
            "profile_listing": profile_listing_available(),
        },
        "providers": providers,
        # This route is deliberately unauthenticated. Keep only the integrity
        # signal public; exact spend and configured limits are omitted from this
        # anonymous response.
        "generation_budget": {
            "corrupt": bool(budget_status.get("corrupt", True))
            if isinstance(budget_status, dict)
            else True
        },
        "notion_pages": bool(
            os.getenv("NOTION_API_KEY") and os.getenv("NOTION_PAGES_DB")
        ),
        "cf_email": bool(
            os.getenv("CF_API_TOKEN")
            and os.getenv("CF_ZONE_ID")
            and os.getenv("CF_EMAIL_DOMAIN")
        ),
        "r2": bool(
            os.getenv("R2_ACCESS_KEY_ID")
            and os.getenv("R2_BUCKET")
            and os.getenv("R2_ENDPOINT")
        ),
        "slack": bool(os.getenv("SLACK_WEBHOOK_URL")),
        "email_send": bool(
            os.getenv("RESEND_API_KEY")
            and os.getenv("EMAIL_FROM")
            and os.getenv("EMAIL_HANDOFF_TO")
        ),
    }


@app.get("/api/ready")
async def ready_check():
    """Readiness is separate from liveness: /api/health always answers 200 when
    the process is up, but /api/ready fails non-2xx when a configured worker
    lane did not start or has no live worker."""
    ready, detail = await post_render_readiness()
    if not ready:
        return JSONResponse(status_code=503, content={"status": "unavailable", **detail})
    return {"status": "ok", **detail}


class SafeStaticFiles(StaticFiles):
    """StaticFiles that answers 404, not 500, for a NUL byte in the path."""

    async def get_response(self, path: str, scope):
        if "\x00" in path:
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)


class FontStaticFiles(SafeStaticFiles):
    """Serve font MIME types and cache validators from the installed file bytes."""

    MEDIA_TYPES = {".ttf": "font/ttf", ".otf": "font/otf", ".woff": "font/woff", ".woff2": "font/woff2"}

    @staticmethod
    @lru_cache(maxsize=128)
    def _digest(full_path: str, file_identity: tuple) -> str:
        sha = hashlib.sha256()
        with open(full_path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 16), b""):
                sha.update(chunk)
        return sha.hexdigest()

    def file_response(self, full_path, stat_result, scope, status_code: int = 200):
        file_identity = (stat_result.st_dev, stat_result.st_ino, stat_result.st_size,
                         stat_result.st_mtime_ns, stat_result.st_ctime_ns)
        digest = self._digest(str(full_path), file_identity)
        pinned = QueryParams(scope.get("query_string", b"")).get("v", "")
        immutable = len(pinned) >= 8 and digest.startswith(pinned.lower())
        media_type = self.MEDIA_TYPES.get(Path(str(full_path)).suffix.lower())
        response = FileResponse(full_path, status_code=status_code, stat_result=stat_result, media_type=media_type)
        response.headers["etag"] = f'"{digest}"'
        response.headers["cache-control"] = (
            "public, max-age=31536000, immutable" if immutable else "public, max-age=86400"
        )
        if self.is_not_modified(response.headers, Headers(scope=scope)):
            return NotModifiedResponse(response.headers)
        return response


app.mount("/fonts", FontStaticFiles(directory="fonts", check_dir=False), name="fonts")
# AgenticBuilderNews: rendered assets + the workspace SPA
app.mount(
    "/agenticnews-assets",
    SafeStaticFiles(directory=str(agenticnews_db.ASSETS_DIR), check_dir=False),
    name="agenticnews-assets",
)


@app.get("/workspace", include_in_schema=False)
async def serve_workspace():
    wp = Path(__file__).resolve().parent / "yt-pipeline" / "workspace.html"
    if wp.exists():
        return FileResponse(wp, media_type="text/html")
    return FileResponse(Path(__file__).resolve().parent / "yt-pipeline" / "dashboard.html", media_type="text/html")


@app.get("/factory", include_in_schema=False)
async def serve_factory():
    return FileResponse(Path(__file__).resolve().parent / "yt-pipeline" / "factory.html", media_type="text/html")


# ABN Editor Bay — STANDALONE review cockpit for YouTube episodes (no content-lab SPA; single HTML
# file like /factory). /abn-editor lists nothing; /abn-editor/<ep_id> opens the bay for that episode.
@app.get("/abn-editor", include_in_schema=False)
@app.get("/abn-editor/{ep_id}", include_in_schema=False)
async def serve_abn_editor(ep_id: str = ""):
    return FileResponse(Path(__file__).resolve().parent / "yt-pipeline" / "editor.html", media_type="text/html")


# The Railway volume is mounted AT /app/projects (railway.toml), so this
# directory's root is also the volume root that holds page_roster.json,
# telegram_config.json, cookies.txt, control_plane_jobs.json, agenticnews.db
# and the bearer-gated control_plane_generated/ tree. A plain StaticFiles mount
# served all of it without auth. Only project media is public.
_PROJECT_MEDIA_KINDS = frozenset(
    {"videos", "clips", "burned", "captions", "recreate", "slideshow-images", "slideshow-audio"}
)
# Media the app writes into those dirs (routers/projects.py _VIDEO_EXTS,
# routers/slideshow.py VALID_EXTENSIONS / VALID_AUDIO_EXTENSIONS, clipper
# thumbnails) plus subtitle sidecars. JSON sidecars (_state.json,
# job_meta.json, jobs.json, prompts.json) are read through the API only.
_PROJECT_MEDIA_SUFFIXES = frozenset(
    {".mp4", ".mov", ".webm", ".mkv", ".m4v",
     ".jpg", ".jpeg", ".png", ".webp", ".gif",
     ".mp3", ".wav", ".m4a", ".aac", ".ogg",
     ".srt", ".vtt"}
)
_NON_PROJECT_VOLUME_DIRS = frozenset(
    {"control_plane_generated", "control_plane_recipes", "agenticnews_assets", "lost+found"}
)


def _is_public_project_path(path: str) -> bool:
    """True only for `<project>/<media kind>/<...>/<media file>` under the projects mount."""
    parts = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." or p.startswith(".") or "\x00" in p for p in parts):
        return False
    return (
        len(parts) >= 3
        and parts[0] not in _NON_PROJECT_VOLUME_DIRS
        and parts[1] in _PROJECT_MEDIA_KINDS
        and os.path.splitext(parts[-1])[1].lower() in _PROJECT_MEDIA_SUFFIXES
    )


class ProjectMediaFiles(SafeStaticFiles):
    """StaticFiles that refuses anything but project media (see above).

    The allowlist is applied to the requested path AND to the resolved real
    path, so a symlink under a media dir that points at volume-root state
    (page_roster.json, cookies.txt, ...) is refused too.
    """

    async def get_response(self, path: str, scope):
        if not _is_public_project_path(path):
            raise HTTPException(status_code=404)
        try:
            root = os.path.realpath(self.directory)
            real = os.path.realpath(os.path.join(root, path))
        except (OSError, ValueError):
            raise HTTPException(status_code=404)
        rel = os.path.relpath(real, root)
        if rel == ".." or rel.startswith(".." + os.sep) or not _is_public_project_path(rel):
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)


app.mount(
    "/projects",
    ProjectMediaFiles(directory="projects", check_dir=False),
    name="projects",
)
app.mount("/output", SafeStaticFiles(directory="output", check_dir=False), name="output")
app.mount(
    "/caption-output",
    SafeStaticFiles(directory="caption_output", check_dir=False),
    name="caption-output",
)
app.mount(
    "/burn-output",
    SafeStaticFiles(directory="burn_output", check_dir=False),
    name="burn-output",
)


_FONT_PREVIEW = Path(__file__).parent / "font_preview.html"


@app.get("/font-preview")
async def serve_font_preview():
    if _FONT_PREVIEW.exists():
        return FileResponse(_FONT_PREVIEW, media_type="text/html")
    raise HTTPException(status_code=404, detail="font_preview.html not found")


def _frontend_file(full_path: str, dist_dir: Path) -> Path | None:
    """Return the regular file inside ``dist_dir`` that ``full_path`` names, else None.

    ``full_path`` is attacker-controlled and this route is not under /api/, so
    APP_API_KEY never guards it. Before any file is opened this refuses:
    absolute paths (``//etc/passwd`` arrives here as ``/etc/passwd``), empty,
    ``.`` and ``..`` segments, backslashes, NUL bytes, any residual ``%``
    (Starlette already percent-decoded once, so ``%`` means double encoding),
    and any path, symlinks included, that resolves outside ``dist_dir``.
    """
    if not full_path or full_path.startswith("/"):
        return None
    if any(ch in full_path for ch in ("\\", "\x00", "%")):
        return None
    if any(seg in ("", ".", "..") for seg in full_path.split("/")):
        return None
    try:
        root = dist_dir.resolve(strict=True)
        candidate = (root / full_path).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None
    if not candidate.is_relative_to(root) or not candidate.is_file():
        return None
    return candidate


async def serve_frontend(full_path: str):
    requested = _frontend_file(full_path, FRONTEND_DIR)
    if requested is not None:
        return FileResponse(requested)

    index_path = FRONTEND_DIR / "index.html"
    if index_path.is_file():
        return FileResponse(index_path)

    raise HTTPException(
        status_code=404,
        detail="Frontend not built. Run 'npm run build' in frontend/ directory.",
    )


def _route_path(scope) -> str:
    """The request path as Starlette's router matches it: without the app's
    ``root_path`` prefix (same rule as ``starlette._utils.get_route_path``)."""
    path, root_path = scope.get("path", ""), scope.get("root_path", "")
    if not root_path or not path.startswith(root_path):
        return path
    if path == root_path:
        return ""
    return path[len(root_path):] if path[len(root_path)] == "/" else path


class _ApiNotFoundRoute(APIRoute):
    """Catch-all for unknown/removed ``/api/*`` paths.

    The built frontend registers ``GET /{full_path:path}``, so a removed API
    path matched it (GET -> SPA HTML, any other verb -> a misleading 405).
    This route is registered unconditionally (independent of frontend/dist)
    and returns 404 for ``/api/...`` paths no real route claims. A real route
    that matches the path with a *different* verb must keep winning, so this
    route defers (PARTIAL) and lets the framework emit that route's own
    405 + Allow instead of swallowing it into a 404. That works only for
    routes registered BEFORE this one, so every ``/api`` router must be
    included above it (pinned by tests/test_api404_retired_paths.py).
    """

    def matches(self, scope):
        if scope.get("type") != "http":
            return Match.NONE, {}
        # Only paths with something after "/api/". Bare "/api" and "/api/" keep
        # their old behavior, and Starlette's slash-redirect probe of "/api" (to
        # "/api/") is not turned into a redirect by this route.
        path = _route_path(scope)
        if not path.startswith("/api/") or path == "/api/":
            return Match.NONE, {}
        for route in app.routes:
            if route is self:
                continue
            # The SPA catch-all would FULL-match any /api path; it must not
            # count as a real route here or unknown /api paths stay SPA/405.
            if getattr(route, "endpoint", None) is serve_frontend:
                continue
            match, _ = route.matches(scope)
            if match is not Match.NONE:
                return Match.PARTIAL, {}
        return super().matches(scope)


def _slash_redirect_target(scope) -> str | None:
    """Redo Starlette's ``redirect_slashes`` for ``/api`` paths.

    The router only tries the other trailing-slash spelling when NO route
    matched, and this catch-all matches every unknown ``/api/...`` path. So,
    like the router would have, redirect when the path with its trailing slash
    toggled is a real route (e.g. ``/api/health/`` -> ``/api/health``).
    """
    path = scope["path"]
    other = dict(scope, path=path.rstrip("/") if _route_path(scope).endswith("/") else path + "/")
    for route in app.routes:
        if isinstance(route, _ApiNotFoundRoute) or getattr(route, "endpoint", None) is serve_frontend:
            continue
        if route.matches(other)[0] is not Match.NONE:
            return str(URL(scope=other))
    return None


async def api_not_found(request: Request, full_path: str):
    target = _slash_redirect_target(request.scope)
    if target is not None:
        return RedirectResponse(target)
    raise HTTPException(status_code=404, detail="Not Found")


app.router.add_api_route(
    "/api/{full_path:path}",
    api_not_found,
    methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE"],
    include_in_schema=False,
    route_class_override=_ApiNotFoundRoute,
)


if FRONTEND_DIR.exists():
    app.get("/{full_path:path}")(serve_frontend)


if __name__ == "__main__":
    uvicorn.run(
        "app:app",
        host="0.0.0.0",
        port=8000,
        reload=False,
        timeout_keep_alive=300,
        h11_max_incomplete_event_size=0,
    )
