"""Download TikTok videos with yt-dlp and extract frames with ffmpeg."""

import asyncio
import base64
import importlib.util
import os
import shutil
import stat
import tempfile
from pathlib import Path

from services.owned_import_process import create_import_subprocess

# ── Cookies support ──────────────────────────────────────────────────
# Resolution order (first hit wins):
#   1. YTDLP_COOKIES_FILE env var — explicit path to a cookies.txt
#   2. YTDLP_COOKIES env var — base64-encoded cookies.txt (decoded to temp file)
#   3. cookies.txt on the Railway volume (RAILWAY_VOLUME_MOUNT_PATH/cookies.txt)
#   4. cookies.txt in CWD (local dev)
_cookies_path: Path | None = None


def _volume_cookies_path() -> Path:
    """Path where uploaded cookies.txt is persisted on the Railway volume."""
    base = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "")
    if base and Path(base).exists():
        return Path(base) / "cookies.txt"
    return Path(__file__).resolve().parent.parent / "cookies.txt"


def get_cookies_path() -> Path | None:
    global _cookies_path
    if _cookies_path is not None and _cookies_path.exists():
        return _cookies_path
    _cookies_path = None

    explicit = os.getenv("YTDLP_COOKIES_FILE")
    if explicit:
        p = Path(explicit)
        if p.exists():
            _cookies_path = p
            return _cookies_path

    raw = os.getenv("YTDLP_COOKIES")
    if raw:
        try:
            data = base64.b64decode(raw)
            fd, path = tempfile.mkstemp(suffix=".txt", prefix="ytdlp_cookies_")
            os.write(fd, data)
            os.close(fd)
            _cookies_path = Path(path)
            return _cookies_path
        except Exception:
            pass

    for candidate in (_volume_cookies_path(), Path("cookies.txt")):
        if candidate.exists():
            _cookies_path = candidate
            return _cookies_path

    return None


def reset_cookies_cache() -> None:
    """Drop the cached cookies path so the next call re-resolves from disk/env."""
    global _cookies_path
    _cookies_path = None


def _add_cookies(cmd: list[str]) -> list[str]:
    cp = get_cookies_path()
    if cp and cp.exists():
        cmd[1:1] = ["--cookies", str(cp)]
    return cmd


def _check_deps():
    for cmd in ("yt-dlp", "ffmpeg"):
        if not shutil.which(cmd):
            raise RuntimeError(
                f"{cmd} not found on PATH. Install it first:\n"
                f"  brew install {cmd}   (macOS)\n"
                f"  pip install {cmd}    (yt-dlp only)"
            )


class ProfileListingUnavailable(RuntimeError):
    """The Playwright fallback for TikTok profile listing is not installed.

    The production image intentionally omits `playwright`/`playwright-stealth`
    (~500 MB of browser + libs). yt-dlp remains the primary lister; when it
    refuses the listing (the normal case for TikTok profiles now), there is
    no fallback on such a deployment, and the job must fail with a message
    that says so instead of an `ImportError` traceback.
    """


_playwright_available: bool | None = None

# Snapshot of the first observed import failure, kept for repeat reports.
_playwright_missing_error: ModuleNotFoundError | None = None


def _playwright_import_error() -> Exception | None:
    """Return the import failure when Playwright is missing, else None.

    Checked once per process. Only `ModuleNotFoundError` counts: the production
    image never installs the package, so a missing module is the deployment
    signal. Any other exception propagates and is treated as a runtime fault.

    The flag and the error are cached together: a later call must answer the
    same way as the first one, whether it is `profile_listing_available()` in
    `/api/health` or `_require_playwright_for_profile_listing()` raising.
    """
    global _playwright_available, _playwright_missing_error
    if _playwright_available is False:
        if _playwright_missing_error is None:
            try:
                importlib.util.find_spec("playwright")
                importlib.util.find_spec("playwright_stealth")
            except ModuleNotFoundError as e:
                _playwright_missing_error = e
            else:  # pragma: no cover - the package appeared inside this process
                _playwright_available = True
                return None
        return _playwright_missing_error
    try:
        importlib.util.find_spec("playwright")
        importlib.util.find_spec("playwright_stealth")
    except ModuleNotFoundError as e:
        _playwright_available = False
        _playwright_missing_error = e
        return e
    _playwright_available = True
    return None


def profile_listing_available() -> bool:
    """True when the Playwright profile-listing fallback can be imported."""
    return _playwright_import_error() is None


def _require_playwright_for_profile_listing() -> None:
    """Raise `ProfileListingUnavailable` when Playwright is missing."""
    err = _playwright_import_error()
    if err is not None:
        raise ProfileListingUnavailable(
            "profile listing is unavailable on this deployment: the "
            "Playwright fallback is not installed and yt-dlp could not list "
            "the profile"
        ) from err


async def _list_profile_videos_with_playwright(
    profile_url: str, max_videos: int, sort: str
) -> list[str]:
    _require_playwright_for_profile_listing()
    from scraper.tiktok_scraper import _create_browser, collect_video_urls

    pw = None
    browser = None
    context = None
    try:
        pw, browser, context, page = await _create_browser(headless=True)
        return await collect_video_urls(page, profile_url, max_videos, sort=sort)
    finally:
        if context is not None:
            await context.close()
        if browser is not None:
            await browser.close()
        if pw is not None:
            await pw.stop()


async def list_profile_videos(
    profile_url: str, max_videos: int = 20, sort: str = "latest"
) -> list[str]:
    _check_deps()

    if sort == "popular":
        # Playwright is the only path that can sort by popularity. When it is
        # not installed on this deployment, say so instead of falling through
        # to a "latest" listing the caller did not ask for.
        if not profile_listing_available():
            raise ProfileListingUnavailable(
                "profile listing by popular is unavailable on this deployment: "
                "the Playwright path is not installed"
            )
        try:
            urls = await _list_profile_videos_with_playwright(
                profile_url, max_videos, sort
            )
            if urls:
                return urls[:max_videos]
        except ProfileListingUnavailable:
            raise
        except Exception as e:
            print(f"[frame_extractor] Playwright fallback failed: {e}", flush=True)

    cmd = [
        "yt-dlp",
        "--flat-playlist",
        "--no-warnings",
        "--no-check-certificates",
        "--playlist-end",
        str(max_videos),
        "--print",
        "webpage_url",
        "--",
        profile_url,
    ]
    cmd = _add_cookies(cmd)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        # yt-dlp can't list TikTok profiles directly anymore — fall back to Playwright.
        # On the production image Playwright is deliberately not installed
        # (~500 MB): report the deployment gap once instead of printing a
        # missing-import traceback that reads as a scraper bug.
        missing = not profile_listing_available()
        if missing:
            print(
                "[frame_extractor] yt-dlp listing failed and Playwright is not "
                "installed on this deployment: profile listing unavailable",
                flush=True,
            )
        else:
            print(
                "[frame_extractor] yt-dlp listing failed, trying Playwright fallback",
                flush=True,
            )
        if not missing:
            try:
                urls = await _list_profile_videos_with_playwright(
                    profile_url, max_videos, sort
                )
                if urls:
                    return urls[:max_videos]
            except ProfileListingUnavailable:  # pragma: no cover - guarded above
                raise
            except Exception as pw_err:
                print(
                    f"[frame_extractor] Playwright fallback also failed: {pw_err}",
                    flush=True,
                )
        err = stderr.decode(errors="replace").strip()
        if missing:
            raise ProfileListingUnavailable(
                "profile listing is unavailable on this deployment: the "
                "Playwright fallback is not installed and yt-dlp could not "
                f"list the profile (yt-dlp said: {err[-300:]})"
            )
        raise RuntimeError(f"yt-dlp listing failed: {err[-300:]}")
    urls = [
        line.strip() for line in stdout.decode().strip().splitlines() if line.strip()
    ]
    return urls[:max_videos]


async def get_thumbnail(video_url: str, dest: Path) -> Path:
    """Get the TikTok video's cover/thumbnail image. Much faster than downloading the full video."""
    _check_deps()
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Use yt-dlp's built-in thumbnail download — it handles cookies/headers properly
    # Output template without extension; yt-dlp adds the actual extension
    thumb_base = dest.with_suffix("")
    cmd = [
        "yt-dlp",
        "--no-download",
        "--no-warnings",
        "--no-check-certificates",
        "--write-thumbnail",
        "--convert-thumbnails", "jpg",
        "-o", f"thumbnail:{thumb_base}",
        "--",
        video_url,
    ]
    cmd = _add_cookies(cmd)
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        raise RuntimeError("yt-dlp thumbnail timed out after 30s")
    if proc.returncode != 0:
        raise RuntimeError(
            f"yt-dlp thumbnail failed: {stderr.decode(errors='replace')[-200:]}"
        )

    # yt-dlp may write as dest (without ext) or with .jpg extension
    if dest.exists():
        return dest
    jpg_path = dest.with_suffix(".jpg")
    if jpg_path.exists():
        jpg_path.rename(dest)
        return dest
    # Search for any file yt-dlp wrote with matching stem
    for variant in dest.parent.glob(f"{dest.stem}*"):
        if variant.is_file():
            variant.rename(dest)
            return dest

    # Fallback: try the old urllib approach
    cmd2 = [
        "yt-dlp",
        "--no-download",
        "--no-warnings",
        "--no-check-certificates",
        "--print", "thumbnail",
        "--",
        video_url,
    ]
    cmd2 = _add_cookies(cmd2)
    proc2 = await asyncio.create_subprocess_exec(
        *cmd2, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        stdout2, _ = await asyncio.wait_for(proc2.communicate(), timeout=15)
    except asyncio.TimeoutError:
        proc2.kill()
        await proc2.communicate()
        raise RuntimeError("yt-dlp thumbnail URL lookup timed out")
    thumb_url = stdout2.decode().strip()
    if thumb_url:
        import urllib.request
        import functools
        loop = asyncio.get_running_loop()
        try:
            data = await loop.run_in_executor(
                None, functools.partial(urllib.request.urlopen, thumb_url, timeout=15)
            )
            dest.write_bytes(data.read())
            return dest
        except Exception as e:
            raise RuntimeError(f"Thumbnail download failed: {e}")

    raise RuntimeError("No thumbnail downloaded")


def _in_container() -> bool:
    """True when running on Railway (or any container without a desktop browser).

    Browser-cookie extraction (`--cookies-from-browser`) can never work there: no
    Chrome/Firefox profile exists on disk. Attempting it burns a subprocess per
    browser and — worse — fails with messages containing the word "cookies",
    which used to be misread as "your cookies.txt was rejected".
    """
    return bool(
        os.getenv("RAILWAY_ENVIRONMENT")
        or os.getenv("RAILWAY_SERVICE_ID")
        or Path("/.dockerenv").exists()
    )


# yt-dlp prints an interpreter-deprecation banner to stderr on old Pythons, e.g.
# "Deprecated Feature: Support for Python version 3.10 has been deprecated".
# It is not a download failure, but when it rode along in the surfaced error it
# read to users as "the clipper is deprecated". Strip it from user-facing text.
_NOISE_PREFIXES = (
    "deprecated feature:",
    "warning:",
    "please update to python",
)


def _clean_stderr(raw: str) -> str:
    """Drop yt-dlp banner noise, keep the lines that explain the failure."""
    lines = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if any(line.lower().startswith(pfx) for pfx in _NOISE_PREFIXES):
            continue
        lines.append(line)
    return " ".join(lines) if lines else raw.strip()


def _classify(err: str) -> str:
    """Bucket a yt-dlp stderr message: 'auth', 'env', or 'other'.

    'env' means yt-dlp could not read a *browser* cookie store — a property of
    this machine, not of the user's credentials. Keeping it distinct from 'auth'
    is what stops a container's five failed browser probes from being reported
    as "your cookies.txt is expired".
    """
    low = err.lower()
    if "could not find" in low and "cookies" in low:
        return "env"
    if "unsupported platform" in low or "cookies database" in low:
        return "env"
    if (
        "sign in" in low
        or "authenticat" in low
        or "login required" in low
        or "private video" in low
        or "cookies" in low
    ):
        return "auth"
    return "other"


_YOUTUBE_HOSTS = frozenset({
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be",
})


def _is_youtube_url(url: str) -> bool:
    from urllib.parse import urlsplit

    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in _YOUTUBE_HOSTS


def _private_jar_dir() -> Path:
    """Container-local home for per-attempt cookie-jar copies.

    Kept off the persistent volume on purpose: a hard kill (SIGKILL, OOM,
    Railway replacement) skips the attempt's ``finally``, and a copy left in
    an import workspace would outlive the process. Container temp storage is
    discarded on replacement, and ``sweep_private_cookie_jars`` clears what a
    killed process left behind within the same container at the next boot.
    """
    root = Path(tempfile.gettempdir()) / "ytdlp-private-jars"
    root.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise PermissionError("private cookie directory has a different owner")
        os.fchmod(fd, 0o700)
    finally:
        os.close(fd)
    return root


def sweep_private_cookie_jars() -> int:
    """Delete stale scratch copies only at startup, before imports can run."""
    removed = 0
    sources = [_cookies_path, _volume_cookies_path(), Path("cookies.txt")]
    if explicit := os.getenv("YTDLP_COOKIES_FILE"):
        sources.append(Path(explicit))
    root = _private_jar_dir()
    for leftover in root.glob(".ytdlp-cookies-*"):
        try:
            fd = os.open(leftover, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                continue
            if any(source is not None and source.exists() and leftover.samefile(source)
                   for source in sources):
                continue
            current = leftover.lstat()
            if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
                continue
            leftover.unlink()
            removed += 1
        except FileNotFoundError:
            # The file disappeared during cleanup.
            continue
        finally:
            os.close(fd)
    return removed


async def terminate_import_process_group(proc):
    """Join cleanup only for a process whose unreaped leader we own."""
    await proc.terminate()


async def _communicate_or_kill(proc, source_import_mode: bool):
    try:
        return await proc.communicate()
    except asyncio.CancelledError:
        # Callers may enforce a bounded import timeout. Do not leave yt-dlp
        # running after the awaiting task has been cancelled.
        if source_import_mode:
            await terminate_import_process_group(proc)
        elif proc.returncode is None:
            proc.kill()
            await proc.communicate()
        raise


async def download_video(
    video_url: str,
    dest: Path,
    cookies_file: Path | None = None,
    *,
    max_filesize: int | None = None,
    source_import_mode: bool = False,
) -> Path:
    """Download a video using yt-dlp. Returns path to the mp4.

    Tries strategies in order: explicit cookies file, cookies.txt from the
    volume/env, then (only off-container) browser cookies, then no auth.
    TikTok/YouTube increasingly require cookies to download.

    On failure the raised error reports the *cookie-backed* attempt when there
    was one, not merely whichever strategy ran last — the no-auth attempt is
    always the least informative, and reporting it hid the real reason.
    """
    _check_deps()
    dest.parent.mkdir(parents=True, exist_ok=True)

    if not isinstance(source_import_mode, bool):
        raise ValueError("source_import_mode must be a boolean")
    format_selector = (
        "source/bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo+bestaudio/best[ext=mp4]/best"
        if source_import_mode
        else "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best"
    )
    base_cmd = [
        "yt-dlp",
        "--no-warnings",
        "--no-playlist",
        "-f",
        format_selector,
        "--merge-output-format",
        "mp4",
        "-o",
        str(dest),
    ]
    if not source_import_mode:
        # Preserve the legacy interactive Clipper behavior. Page source imports
        # are a separate public network boundary and must verify TLS.
        base_cmd.append("--no-check-certificates")
    if max_filesize is not None:
        if isinstance(max_filesize, bool) or not isinstance(max_filesize, int) or max_filesize < 1:
            raise ValueError("max_filesize must be a positive integer")
        base_cmd += ["--max-filesize", str(max_filesize)]

    # Page source imports accept only validated public, permanent URLs. They
    # never use browser cookies, and a stale or oversized cookie jar must not
    # delay a public MP4 import: the public attempt always runs first.
    strategies: list[tuple[str, list[str]]] = []
    cookies_source: str | None = None
    if not source_import_mode:
        if cookies_file and cookies_file.exists():
            strategies.append(("cookies-file", ["--cookies", str(cookies_file)]))
            cookies_source = "explicit cookies_file arg"
        env_cookies = get_cookies_path()
        if env_cookies is not None and env_cookies.exists():
            strategies.append(("cookies-from-env", ["--cookies", str(env_cookies)]))
            if cookies_source is None:
                cookies_source = str(env_cookies)
        if not _in_container():
            for browser in ("chrome", "safari", "firefox", "edge", "brave"):
                strategies.append(
                    (f"cookies-from-{browser}", ["--cookies-from-browser", browser])
                )
    strategies.append(("no-auth", []))
    # YouTube refuses anonymous downloads from datacenter IPs ("Sign in to
    # confirm you're not a bot"), so every YouTube page import failed on
    # Railway (15/15 through 2026-09-25). The public attempt still runs first;
    # only its auth refusal falls back to the operator-managed cookies.txt, and
    # only for YouTube, so other hosts never receive the jar.
    # yt-dlp rewrites its --cookies file in place (non-atomically) when it
    # exits, and page imports run concurrently, so this lane only ever reads a
    # private copy: the shared jar the Clipper also uses is never written here.
    private_jar: Path | None = None
    if source_import_mode and _is_youtube_url(video_url):
        env_cookies = get_cookies_path()
        if env_cookies is not None and env_cookies.exists():
            strategies.append(("cookies-from-env", ["--cookies", "<private-jar>"]))
            cookies_source = str(env_cookies)

    # (label, cleaned_error, kind) for every strategy that failed.
    failures: list[tuple[str, str, str]] = []

    for label, extra in strategies:
        try:
            if "<private-jar>" in extra:
                fd, name = tempfile.mkstemp(prefix=".ytdlp-cookies-", suffix=".txt", dir=_private_jar_dir())
                private_jar = Path(name)
                os.close(fd)
                shutil.copyfile(env_cookies, private_jar)
                extra = [str(private_jar) if arg == "<private-jar>" else arg for arg in extra]
            cmd = base_cmd + extra + ["--", video_url]
            process_options = {
                "stdout": asyncio.subprocess.PIPE,
                "stderr": asyncio.subprocess.PIPE,
            }
            if source_import_mode:
                # yt-dlp may spawn ffmpeg. Own the complete subprocess tree.
                process_options["start_new_session"] = True
            spawn = create_import_subprocess if source_import_mode else asyncio.create_subprocess_exec
            proc = await spawn(*cmd, **process_options)
            _, stderr = await _communicate_or_kill(proc, source_import_mode)
        finally:
            if private_jar is not None:
                private_jar.unlink(missing_ok=True)
                private_jar = None

        if proc.returncode == 0:
            if dest.exists():
                return dest
            for variant in dest.parent.glob(f"{dest.stem}*"):
                return variant
            failures.append((label, "completed but output not found", "other"))
            continue

        err = _clean_stderr(stderr.decode(errors="replace"))
        kind = _classify(err)
        failures.append((label, err, kind))
        if kind == "other":
            # A non-auth failure (404, geo-block, 403, unsupported URL). Other
            # auth strategies cannot help, so stop burning subprocesses.
            break

    # Report the most informative attempt: a cookie-backed one if we made any,
    # otherwise the last thing we tried.
    cookie_failures = [f for f in failures if f[0].startswith("cookies-") and f[2] != "env"]
    label, err, _kind = (cookie_failures or failures)[-1] if failures else ("", "", "other")

    saw_real_auth_error = any(f[2] == "auth" for f in failures)
    low = err.lower()

    if "403" in low or "forbidden" in low:
        hint = (
            " A 403 from a datacenter IP usually means the platform blocked the "
            "server itself, not you. Valid, fresh cookies for that platform are "
            "the only reliable fix — re-export cookies.txt while logged in and "
            "upload it via POST /api/clipper/cookies. If cookies are already "
            "fresh, download the file locally and use the upload box instead."
        )
    elif saw_real_auth_error and cookies_source is None:
        hint = (
            " No cookies configured. On Railway, upload a cookies.txt via "
            "POST /api/clipper/cookies (or set YTDLP_COOKIES_FILE / YTDLP_COOKIES). "
            "See yt-dlp FAQ for exporting cookies."
        )
    elif saw_real_auth_error and cookies_source:
        hint = (
            f" Cookies were tried from {cookies_source} but yt-dlp still rejected them — "
            "they may be expired, or be for a different platform than this link. "
            "Re-export a fresh cookies.txt while logged in."
        )
    else:
        hint = ""

    tried = ", ".join(f[0] for f in failures)
    raise RuntimeError(
        f"yt-dlp failed: {label}: {err[-300:]}{hint} (tried: {tried})"
    )


async def extract_frame(
    video_path: Path,
    output_path: Path,
    timestamp: float = 2.0,
) -> Path:
    """Extract a single frame from a video at the given timestamp."""
    _check_deps()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-ss",
        str(timestamp),
        "-i",
        str(video_path),
        "-vframes",
        "1",
        "-q:v",
        "2",
        str(output_path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()

    if proc.returncode != 0:
        err = stderr.decode(errors="replace").strip()
        raise RuntimeError(f"ffmpeg frame extract failed: {err[-300:]}")

    if not output_path.exists():
        raise RuntimeError(f"ffmpeg completed but frame not found at {output_path}")

    return output_path


async def extract_multiple_frames(
    video_path: Path,
    output_dir: Path,
    timestamps: tuple[float, ...] = (1.0, 3.0, 5.0),
) -> list[Path]:
    """Extract frames at multiple timestamps. Returns list of frame paths."""
    output_dir.mkdir(parents=True, exist_ok=True)
    frames = []
    for ts in timestamps:
        out = output_dir / f"frame_{ts:.1f}s.jpg"
        try:
            await extract_frame(video_path, out, timestamp=ts)
            frames.append(out)
        except RuntimeError:
            pass  # Video shorter than this timestamp
    return frames
