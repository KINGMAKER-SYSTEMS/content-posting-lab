"""Reproduce image-only missing imports without fallback to the source checkout."""
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


def stage_backend_files(destination):
    backend = False
    for line in (ROOT / "Dockerfile").read_text().splitlines():
        if not line.startswith(("FROM ", "COPY ")):
            continue
        words = shlex.split(line, comments=True)
        if not words:
            continue
        if words[0] == "FROM":
            backend = words[1].startswith("python:")
        if not backend or words[0] != "COPY" or words[1].startswith("--from="):
            continue
        assert not any(word.startswith("--") for word in words[1:])
        target = destination / words[-1]
        target.mkdir(parents=True, exist_ok=True)
        for source_name in words[1:-1]:
            source = ROOT / source_name
            if source.is_dir():
                shutil.copytree(source, target, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy2(source, target / source.name)
    # The image creates these before importing app. No production volume or
    # credentials enter this isolated, temporary tree.
    for name in ("output", "caption_output", "burn_output", "projects"):
        (destination / name).mkdir()


@pytest.mark.parametrize("omit_quality_gate", [False, True])
def test_packaged_app_imports_and_detects_the_missing_quality_gate(tmp_path, omit_quality_gate):
    image = tmp_path / "image"
    image.mkdir()
    stage_backend_files(image)
    if omit_quality_gate:
        (image / "burn_quality_gate.py").unlink()
    script = """
import json, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
sys.path.extend(json.loads(sys.argv[2]))
def no_network(event, args):
    if event in {'socket.connect', 'socket.getaddrinfo'}:
        raise RuntimeError('network is forbidden in the packaging smoke test')
sys.addaudithook(no_network)
import app
import burn_quality_gate
from services import post_render, source_runtime_reconciliation, owned_import_process, source_import_layout
for module in (app, burn_quality_gate, post_render, source_runtime_reconciliation, owned_import_process, source_import_layout):
    assert pathlib.Path(module.__file__).resolve().is_relative_to(root)
assert '/api/control-plane/v1/post-renders' in app.app.openapi()['paths']
assert '/api/control-plane/v1/jobs/{job_id}/visual-admission/{index}' in app.app.openapi()['paths']
assert '/api/control-plane/v1/jobs/{job_id}/visual-admission/{index}' in app.app.openapi()['paths']
print('packaged backend imports succeeded')
"""
    # Some development interpreters install dependencies in user site-packages.
    # Carry only those dependency directories, never the checkout or PYTHONPATH.
    dependencies = [path for path in sys.path
                    if Path(path).name in {"site-packages", "dist-packages"}]
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(image), json.dumps(dependencies)], cwd=image,
        env={"PATH": os.environ.get("PATH", ""), "PYTHON_DOTENV_DISABLED": "1",
             "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=30,
    )
    if omit_quality_gate:
        assert result.returncode != 0
        assert "ModuleNotFoundError: No module named 'burn_quality_gate'" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert "packaged backend imports succeeded" in result.stdout


# Every module app.py's lifespan() imports lazily, inside the function body,
# where `python -c "import app"` (the Docker build smoke test) cannot reach it.
# Each one must import cleanly in the staged image, or a named directory is
# missing from the Dockerfile's COPY list and part of startup dies silently at
# deploy time behind an except/except-warning (which is exactly how omitting
# scripts/ killed the AgenticBuilderNews factory in production).
_LIFESPAN_LAZY_MODULES = [
    "scraper.frame_extractor",
    "routers.control_plane",
    "services.source_runtime_reconciliation",
    "services.abn_assets",
    "scripts.migrate_abn_assets",       # the ABN factory start gate (issue #452)
    "services.abn_factory",
    "services.telegram",
    "telegram_bot",
    "services.scrambler_feed_pull",
    "services.scrambler_preflight",
]


def test_packaged_image_imports_every_lifespan_lazy_module(tmp_path):
    """Staged-image smoke test: import every module the lifespan imports lazily.

    Before scripts/ was added to the Dockerfile, `import app` succeeded in the
    image while `from scripts.migrate_abn_assets import verify_voice_symlinks`
    inside lifespan raised ModuleNotFoundError and the ABN factory never
    started. This test fails on that image by importing the module directly.
    """
    image = tmp_path / "image"
    image.mkdir()
    stage_backend_files(image)
    script = """
import json, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
sys.path.extend(json.loads(sys.argv[2]))
def no_network(event, args):
    if event in {'socket.connect', 'socket.getaddrinfo'}:
        raise RuntimeError('network is forbidden in the packaging smoke test')
sys.addaudithook(no_network)
import importlib
modules = json.loads(sys.argv[3])
loaded = []
for name in modules:
    module = importlib.import_module(name)
    assert pathlib.Path(module.__file__).resolve().is_relative_to(root), (
        f"lifespan module {name} resolved outside the staged image: {module.__file__}")
    loaded.append(name)
import scripts.migrate_abn_assets as migration
assert hasattr(migration, "verify_voice_symlinks")
print('lifespan lazy imports succeeded:', ', '.join(loaded))
"""
    dependencies = [path for path in sys.path
                    if Path(path).name in {"site-packages", "dist-packages"}]
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(image),
         json.dumps(dependencies), json.dumps(_LIFESPAN_LAZY_MODULES)],
        cwd=image,
        env={"PATH": os.environ.get("PATH", ""), "PYTHON_DOTENV_DISABLED": "1",
             "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "lifespan lazy imports succeeded" in result.stdout


def test_packaged_image_catches_omitted_scripts_directory(tmp_path):
    """The exact regression from issue #452: staging the old Dockerfile (no
    COPY scripts/) must FAIL the lazy-import smoke test, while `import app`
    alone still succeeds — proving the test covers what the build's own
    `python -c "import app"` could not see."""
    image = tmp_path / "image"
    image.mkdir()
    stage_backend_files(image)
    shutil.rmtree(image / "scripts")
    script = """
import json, pathlib, sys
root = pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
sys.path.extend(json.loads(sys.argv[2]))
import importlib
import app
print('plain import app succeeded')
importlib.import_module('scripts.migrate_abn_assets')
"""
    dependencies = [path for path in sys.path
                    if Path(path).name in {"site-packages", "dist-packages"}]
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(image), json.dumps(dependencies)],
        cwd=image,
        env={"PATH": os.environ.get("PATH", ""), "PYTHON_DOTENV_DISABLED": "1",
             "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=60,
    )
    # `import app` alone still works — the bug was invisible to the build smoke test.
    assert "plain import app succeeded" in result.stdout, result.stderr
    # ...but the lazily-imported module is genuinely missing in that image.
    assert result.returncode != 0
    assert "ModuleNotFoundError: No module named 'scripts'" in result.stderr


def test_dockerfile_copies_scripts_directory():
    """Static pin: the Dockerfile must COPY scripts/ into the image. This is
    the one-line production fix for #452; keep it pinned so a refactor of the
    COPY list cannot silently drop it again."""
    copied = []
    backend = False
    for line in (ROOT / "Dockerfile").read_text().splitlines():
        if not line.startswith(("FROM ", "COPY ")):
            continue
        words = shlex.split(line, comments=True)
        if not words:
            continue
        if words[0] == "FROM":
            backend = words[1].startswith("python:")
        if backend and words[0] == "COPY" and not words[1].startswith("--from="):
            copied.extend(words[1:-1])
    assert "scripts/" in copied, (
        "Dockerfile does not COPY scripts/ — the ABN factory start gate "
        "(scripts.migrate_abn_assets) is a lazy lifespan import and would "
        "raise ModuleNotFoundError in production")
