"""
Project management utilities for content-posting-lab.
Handles project CRUD operations, path utilities, and filesystem-safe name validation.
"""

import logging
import os
import re
import threading
import time
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

# Base directory and projects root
BASE_DIR = Path(__file__).parent
PROJECTS_DIR = BASE_DIR / "projects"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv"}
CAPTION_EXTENSIONS = {".csv"}

# The Railway volume is mounted AT projects/, so it also holds service state
# that is never a project: these directories, and any operator-chosen private
# root named with a leading underscore (e.g. CONTENT_LAB_POST_RENDER_ROOT=
# /app/projects/_post_render). A project name must never resolve to one.
# agenticnews_assets is leftover data from the retired AgenticBuilderNews
# pipeline that still sits on the production volume.
RESERVED_VOLUME_DIRS = frozenset(
    {
        "_post_render",
        "control_plane_generated",
        "control_plane_recipes",
        "agenticnews_assets",
        "lost+found",
    }
)


# How long one project listing waits on the folders before it moves on. A
# stalled drive can hold a directory read for minutes (12-03: the drive behind
# three bind-mounted projects stopped answering and startup never finished).
# Each folder is read in a helper thread; one that has not answered by the
# deadline is skipped for this listing and logged, and storage_state() reports
# "slow" until that read finishes.
SCAN_TIMEOUT_S = float(os.getenv("CONTENT_LAB_PROJECT_SCAN_TIMEOUT_S", "2"))


class _FolderRead:
    """One background read of one folder, shared by every caller that needs it."""

    __slots__ = ("thread", "deadline", "result", "error")

    def __init__(self, deadline: float):
        self.deadline = deadline
        self.result = None
        self.error: Exception | None = None
        self.thread: threading.Thread | None = None


_reads: dict[Path, _FolderRead] = {}
_reads_lock = threading.Lock()


def _begin_read(path: Path, read_folder, deadline: float) -> _FolderRead:
    """Share an in-flight read or deliver its result to a later listing."""
    with _reads_lock:
        existing = _reads.get(path)
        if existing is not None:
            return existing
        read = _FolderRead(deadline)

        def run():
            try:
                read.result = read_folder()
            except Exception as error:  # handed back to the caller
                read.error = error

        read.thread = threading.Thread(target=run, name=f"project-scan {path}", daemon=True)
        read.thread.start()
        _reads[path] = read
    return read


def _wait_read(path: Path, read: _FolderRead, deadline: float) -> bool:
    """Take a finished result, or leave the read available to the next listing."""
    read.thread.join(max(0.0, deadline - time.monotonic()))
    if read.thread.is_alive():
        return False
    with _reads_lock:
        if _reads.get(path) is read:
            del _reads[path]
    return True


def storage_state() -> str:
    """``"slow"`` while a folder read is still running past its deadline, else
    ``"ok"``. Reads only memory, never the volume, so health can call it."""
    now = time.monotonic()
    with _reads_lock:
        return "slow" if any(now >= r.deadline and r.thread.is_alive() for r in _reads.values()) else "ok"


def is_reserved_volume_dir(name: str) -> bool:
    """True if ``name`` (one path segment) is service state, not a project."""
    return name in RESERVED_VOLUME_DIRS or name.startswith("_")


def sanitize_project_name(name: str) -> str:
    """
    Sanitize project name for filesystem safety.

    - Converts to lowercase
    - Replaces spaces with hyphens
    - Removes unsafe characters (keeps alphanumeric, hyphens, underscores)
    - Limits to 100 characters
    - Blocks path traversal attempts

    Args:
        name: Raw project name

    Returns:
        Sanitized project name

    Raises:
        ValueError: If name contains path traversal attempts, is empty after
            sanitization, or names a reserved volume dir (is_reserved_volume_dir)
    """
    if not name or not isinstance(name, str):
        raise ValueError("Project name must be a non-empty string")

    # Block path traversal attempts
    if ".." in name or "/" in name or "\\" in name:
        raise ValueError(
            "Project name cannot contain path traversal characters (.., /, \\)"
        )

    # Convert to lowercase and replace spaces with hyphens
    sanitized = name.lower().replace(" ", "-")

    # Remove unsafe characters (keep alphanumeric, hyphens, underscores)
    sanitized = re.sub(r"[^a-z0-9\-_]", "", sanitized)

    # Limit to 100 characters
    sanitized = sanitized[:100]

    # Ensure not empty after sanitization
    if not sanitized:
        raise ValueError(
            "Project name must contain at least one alphanumeric character"
        )

    if is_reserved_volume_dir(sanitized):
        raise ValueError(f"'{sanitized}' is reserved for service state, not a project")

    return sanitized


def create_project(name: str) -> Path:
    """
    Create a new project with subdirectories.

    Creates:
    - projects/{name}/
    - projects/{name}/videos/
    - projects/{name}/captions/
    - projects/{name}/burned/

    Args:
        name: Project name (will be sanitized)

    Returns:
        Path to the created project directory

    Raises:
        ValueError: If name is invalid
        FileExistsError: If project already exists
    """
    sanitized_name = sanitize_project_name(name)
    project_path = PROJECTS_DIR / sanitized_name

    if project_path.exists():
        raise FileExistsError(f"Project '{sanitized_name}' already exists")

    # Create project root and subdirectories
    project_path.mkdir(parents=True, exist_ok=False)
    (project_path / "videos").mkdir(exist_ok=True)
    (project_path / "captions").mkdir(exist_ok=True)
    (project_path / "burned").mkdir(exist_ok=True)
    (project_path / "recreate").mkdir(exist_ok=True)
    (project_path / "clips").mkdir(exist_ok=True)
    (project_path / "slideshow-images").mkdir(exist_ok=True)
    (project_path / "slideshow-audio").mkdir(exist_ok=True)

    return project_path


def _count_files(root: Path, extensions: set[str] | None = None) -> int:
    if not root.exists():
        return 0

    count = 0
    for f in root.rglob("*"):
        if not f.is_file():
            continue
        if extensions is not None and f.suffix.lower() not in extensions:
            continue
        count += 1
    return count


def _latest_mtime(*roots: Path) -> float | None:
    latest = None
    for root in roots:
        if not root.exists():
            continue
        for f in root.rglob("*"):
            if not f.is_file():
                continue
            mtime = f.stat().st_mtime
            if latest is None or mtime > latest:
                latest = mtime
    return latest


def _project_info(project_path: Path) -> dict:
    videos_dir = project_path / "videos"
    captions_dir = project_path / "captions"
    burned_dir = project_path / "burned"
    clips_dir = project_path / "clips"
    latest = _latest_mtime(videos_dir, captions_dir, burned_dir, clips_dir)

    return {
        "name": project_path.name,
        "path": str(project_path),
        "video_count": _count_files(videos_dir, VIDEO_EXTENSIONS),
        "caption_count": _count_files(captions_dir, CAPTION_EXTENSIONS),
        "burned_count": _count_files(burned_dir, VIDEO_EXTENSIONS),
        "last_activity": (
            datetime.fromtimestamp(latest).isoformat() if latest is not None else None
        ),
        "_last_activity_ts": latest or 0,
    }


def _scan_project(project_dir: Path) -> dict | None:
    if not project_dir.is_dir():
        return None
    return _project_info(project_dir)


def _read_projects_root(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(root.iterdir())


def list_projects() -> list[dict]:
    """
    List all projects with metadata.

    A project folder that cannot be read, or does not answer within
    SCAN_TIMEOUT_S, is left out of this listing and logged; the rest are listed.

    Returns:
        List of dicts with keys:
        - name: Project name
        - path: Full path to project
        - video_count: Number of videos in videos/
        - caption_count: Number of captions in captions/
        - burned_count: Number of burned videos in burned/
    """
    deadline = time.monotonic() + SCAN_TIMEOUT_S
    root = PROJECTS_DIR

    read = _begin_read(root, partial(_read_projects_root, root), deadline)
    if not _wait_read(root, read, deadline):
        log.warning(
            "projects root did not answer within %.1fs, listing none (storage slow)",
            SCAN_TIMEOUT_S,
        )
        return []
    if isinstance(read.error, OSError):
        # A wedged disk (EINTR, EIO, a timed-out mount) must not stop the Lab.
        log.warning("projects root unreadable, listing none: %s", read.error)
        return []
    if read.error is not None:
        raise read.error

    entries = [path for path in read.result if not is_reserved_volume_dir(path.name)]
    present = set(entries)
    with _reads_lock:
        # A late result for a deleted project will never be consumed.
        removed = [
            path for path, read in _reads.items()
            if path.parent == root and path not in present and not read.thread.is_alive()
        ]
        for path in removed:
            del _reads[path]
    pending = [
        (project_dir, _begin_read(project_dir, partial(_scan_project, project_dir), deadline))
        for project_dir in entries
    ]

    projects = []
    for project_dir, read in pending:
        if not _wait_read(project_dir, read, deadline):
            # A stalled folder is skipped for now, never waited on or fatal.
            log.warning(
                "project %s did not answer within %.1fs, skipped (storage slow)",
                project_dir.name, SCAN_TIMEOUT_S,
            )
            continue
        if isinstance(read.error, OSError):
            # One unreadable project (a stuck bind mount) is skipped, never fatal.
            log.warning("project %s unreadable, skipped: %s", project_dir.name, read.error)
            continue
        if read.error is not None:
            raise read.error
        if read.result is not None:
            projects.append(read.result)

    projects.sort(key=lambda p: p["name"].lower())
    projects.sort(key=lambda p: p["_last_activity_ts"], reverse=True)
    for project in projects:
        project.pop("_last_activity_ts", None)

    return projects


def get_project(name: str) -> Optional[dict]:
    """
    Get a single project's information.

    Args:
        name: Project name (will be sanitized)

    Returns:
        Project dict or None if not found
    """
    sanitized_name = sanitize_project_name(name)
    project_path = PROJECTS_DIR / sanitized_name

    if not project_path.exists():
        return None

    info = _project_info(project_path)
    info.pop("_last_activity_ts", None)
    return info


def delete_project(name: str) -> bool:
    """
    Delete a project and all its contents.

    Args:
        name: Project name (will be sanitized)

    Returns:
        True if deleted, False if not found
    """
    sanitized_name = sanitize_project_name(name)
    project_path = PROJECTS_DIR / sanitized_name

    if not project_path.exists():
        return False

    # Safety check: ensure we're deleting a project directory
    if (
        not (project_path / "videos").exists()
        or not (project_path / "captions").exists()
    ):
        raise ValueError(
            f"Directory {project_path} does not appear to be a valid project"
        )

    # Remove directory tree
    import shutil

    shutil.rmtree(project_path)

    return True


def get_project_video_dir(name: str) -> Path:
    """Get the videos subdirectory for a project."""
    sanitized_name = sanitize_project_name(name)
    return PROJECTS_DIR / sanitized_name / "videos"


def get_project_caption_dir(name: str) -> Path:
    """Get the captions subdirectory for a project."""
    sanitized_name = sanitize_project_name(name)
    return PROJECTS_DIR / sanitized_name / "captions"


def get_project_burn_dir(name: str) -> Path:
    """Get the burned subdirectory for a project."""
    sanitized_name = sanitize_project_name(name)
    return PROJECTS_DIR / sanitized_name / "burned"


def get_project_recreate_dir(name: str) -> Path:
    """Get the recreate subdirectory for a project."""
    sanitized_name = sanitize_project_name(name)
    return PROJECTS_DIR / sanitized_name / "recreate"


def get_project_clips_dir(name: str) -> Path:
    """Get the clips subdirectory for a project."""
    sanitized_name = sanitize_project_name(name)
    return PROJECTS_DIR / sanitized_name / "clips"


def get_project_slideshow_dir(name: str) -> Path:
    """Get the slideshow subdirectory for a project (rendered videos)."""
    sanitized_name = sanitize_project_name(name)
    path = PROJECTS_DIR / sanitized_name / "videos" / "slideshow"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_project_slideshow_images_dir(name: str) -> Path:
    """Get the slideshow images subdirectory for a project (uploaded/cropped images)."""
    sanitized_name = sanitize_project_name(name)
    path = PROJECTS_DIR / sanitized_name / "slideshow-images"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_project_slideshow_audio_dir(name: str) -> Path:
    """Get the slideshow audio subdirectory for a project (uploaded audio tracks)."""
    sanitized_name = sanitize_project_name(name)
    path = PROJECTS_DIR / sanitized_name / "slideshow-audio"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_project_slideshow_formats_dir(name: str) -> Path:
    """Get the slideshow formats subdirectory for a project (saved format presets)."""
    sanitized_name = sanitize_project_name(name)
    path = PROJECTS_DIR / sanitized_name / "slideshow-formats"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_global_sounds_dir() -> Path:
    """Get the global sounds cache directory (sibling of project dirs).

    Used by the beat-synced slideshow feature to cache MP3 audio and beat
    detection results keyed by TikTok sound_id. Not per-project — sounds
    are reusable across all projects and survive on the Railway volume.
    """
    path = PROJECTS_DIR / "sounds"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_default_project() -> Path:
    """
    Ensure 'quick-test' default project exists.
    Creates it if no projects exist.

    Returns:
        Path to the quick-test project
    """
    projects = list_projects()

    if projects:
        # Projects already exist, return the first one or quick-test if it exists
        for proj in projects:
            if proj["name"] == "quick-test":
                return PROJECTS_DIR / "quick-test"
        return PROJECTS_DIR / projects[0]["name"]

    if storage_state() == "slow":
        # Some folder is still stalled: creating a project now could block on
        # the same drive. The next listing (or the projects page) retries.
        log.warning("project storage slow, default project check deferred")
        return PROJECTS_DIR / "quick-test"

    # No readable project: create quick-test. If quick-test is already there
    # (its siblings could not be read), reuse it instead of failing startup.
    try:
        return create_project("quick-test")
    except FileExistsError:
        return PROJECTS_DIR / "quick-test"


if __name__ == "__main__":
    # Quick test
    print("Testing project_manager.py...")

    # Test sanitization
    assert sanitize_project_name("Drake Release!!!") == "drake-release"
    assert sanitize_project_name("My Project 123") == "my-project-123"
    assert sanitize_project_name("test_project") == "test_project"
    print("✓ Sanitization tests passed")

    # Test path traversal blocking
    try:
        sanitize_project_name("../../etc")
        assert False, "Should have raised ValueError"
    except ValueError:
        print("✓ Path traversal blocking works")

    # Test project creation
    try:
        test_proj = create_project("test-project-xyz")
        assert test_proj.exists()
        assert (test_proj / "videos").exists()
        assert (test_proj / "captions").exists()
        assert (test_proj / "burned").exists()
        print(f"✓ Project creation works: {test_proj}")

        # Test get_project
        proj_info = get_project("test-project-xyz")
        assert proj_info is not None
        assert proj_info["name"] == "test-project-xyz"
        print(f"✓ get_project works: {proj_info}")

        # Test list_projects
        projects = list_projects()
        assert len(projects) > 0
        print(f"✓ list_projects works: {len(projects)} projects found")

        # Test delete_project
        deleted = delete_project("test-project-xyz")
        assert deleted
        assert not test_proj.exists()
        print("✓ delete_project works")

    except Exception as e:
        print(f"✗ Error during testing: {e}")
        raise

    print("\nAll tests passed!")
