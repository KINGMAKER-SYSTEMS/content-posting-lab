"""The build is reproducible: pinned Python deps, test tools out of the image, npm ci.

Issue #465. These are static contract checks on the files the image is built
from; they run in any checkout without network or docker.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PRODUCTION_ONLY_PREFIXES = ("playwright", "pytesseract", "tiktokautouploader")

# The one direct dependency the repository contract keeps floor-only: AGENTS.md
# ("`numpy` is a direct requirement (floor only; imported at the top of
# services/post_render.py)"). numba, librosa's JIT, caps the numpy it supports
# with every release, so an exact numpy pin would also fix the numba generation.
# tests/test_post_render.py holds the floor's exact shape; this test only needs
# to know that the line is an allowed exception, and nothing else may be one.
FLOOR_ONLY_REQUIREMENTS = {"numpy"}


def _requirement_lines(path):
    lines = []
    for raw in (ROOT / path).read_text().splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            lines.append(line)
    return lines


def _names(lines):
    return [re.match(r"^[A-Za-z0-9._-]+", line).group(0).lower() for line in lines]


def _pins(path="requirements.txt"):
    """name -> spec, for the lines that carry a version spec."""
    pins = {}
    for line in _requirement_lines(path):
        name, sep, spec = line.partition("==")
        if sep == "==":
            pins[re.match(r"^[A-Za-z0-9._-]+", name).group(0).lower()] = spec
    return pins


def test_every_production_requirement_is_pinned_to_an_exact_version():
    lines = _requirement_lines("requirements.txt")
    assert lines, "requirements.txt must not be empty"
    for line in lines:
        name = re.match(r"^[A-Za-z0-9._-]+", line).group(0).lower()
        if name in FLOOR_ONLY_REQUIREMENTS:
            # A floor, never a bare name and never an exact pin: an exact pin
            # would fight numba and librosa (see the comment on the constant).
            assert re.fullmatch(re.escape(name) + r">=[0-9][0-9A-Za-z.+-]*", line), (
                f"{line}: numpy is the one documented floor-only requirement "
                "(AGENTS.md); keep it a plain `>=` floor")
            continue
        name, sep, spec = line.partition("==")
        assert sep == "==", f"{line}: production requirements must be exactly pinned (==)"
        assert re.fullmatch(r"[0-9][0-9A-Za-z.+-]*", spec), f"{line}: bad version spec"


def test_dev_requirements_are_pinned_and_excluded_from_production():
    dev = _requirement_lines("requirements-dev.txt")
    assert set(_names(dev)) == {"pytest", "pytest-asyncio"}, (
        "test tools belong in requirements-dev.txt, exactly pinned")
    for line in dev:
        assert "==" in line, f"{line}: dev requirements must be exactly pinned"
    prod_names = set(_names(_requirement_lines("requirements.txt")))
    assert not prod_names & {"pytest", "pytest-asyncio"}, (
        "pytest/pytest-asyncio must not be installed into the production image")


def test_dockerfile_installs_only_production_requirements():
    dockerfile = (ROOT / "Dockerfile").read_text()
    # The prod grep keeps dropping system-tool rows from the image; exact pins
    # must survive that same grep (a pin adds only "==" after the name).
    prod = _requirement_lines("requirements.txt")
    kept = [line for line in prod
            if not line.lower().startswith(PRODUCTION_ONLY_PREFIXES)]
    dropped = [line for line in prod
               if line.lower().startswith(PRODUCTION_ONLY_PREFIXES)]
    assert kept and dropped, "the Dockerfile prod grep expects its three excluded rows"
    assert "requirements-prod.txt" in dockerfile
    assert "requirements-dev.txt" not in dockerfile


def test_pins_respect_the_caps_tiktokautouploader_imposes():
    """The pins must resolve together, not only one line at a time.

    tiktokautouploader (the only reason Roboflow `inference` is installed)
    requires setuptools<81, and with that cap the newest `inference` that
    resolves is 1.0.x, which caps openai<2, fastapi<0.116 and Pillow<12.
    Pinning any of those three "to the newest release" instead of to what the
    set resolves to makes requirements.txt unsatisfiable, which is exactly how
    CI failed on the first version of this change (attempt 3): every test was
    blocked at `Install Python deps`. These bounds are read from the same
    published metadata the resolver reads; bump a cap here only together with
    the tiktokautouploader pin that justifies it, and prove the new set with
    the real resolver before committing.
    """
    pins = _pins()
    assert "tiktokautouploader" in pins, "the caps below are derived from this dependency"

    def version(name):
        return tuple(int(part) for part in pins[name].split("."))

    assert version("openai") < (2,), "inference 1.0.x (setuptools<81) caps openai<2"
    assert version("fastapi") < (0, 116), "inference 1.0.x (setuptools<81) caps fastapi<0.116"
    assert version("pillow") < (12,), "inference 1.0.x (setuptools<81) caps Pillow<12"


def test_dockerfile_frontend_stage_copies_the_lockfile_and_uses_npm_ci():
    dockerfile = (ROOT / "Dockerfile").read_text()
    copy = "COPY frontend/package.json frontend/package-lock.json ./"
    assert copy in dockerfile, (
        "package-lock.json must be copied unconditionally (no optional glob)")
    assert "package-lock.json*" not in dockerfile
    assert "npm ci" in dockerfile, "npm ci installs the lockfile as written; npm install rewrites it"
    assert "npm install" not in dockerfile


def test_frontend_lockfile_is_committed_next_to_package_json():
    assert (ROOT / "frontend" / "package-lock.json").is_file(), (
        "npm ci requires the committed lockfile")
    assert (ROOT / "frontend" / "package.json").is_file()


def test_setup_refuses_python_314_before_creating_a_venv(tmp_path):
    """Issue #671: requirements.txt does not resolve on Python 3.14.

    setup.sh must stop with a clear message instead of creating a venv and
    failing in pip, and requirements.txt must say why.
    """
    import os
    import subprocess

    (tmp_path / "requirements.txt").write_text("")
    (tmp_path / "app.py").write_text("")
    stub = tmp_path / "python-stub"
    stub.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "Python 3.14.0"; exit 0; fi\n'
        "exit 1\n"
    )
    stub.chmod(0o755)

    result = subprocess.run(
        ["bash", str(ROOT / "setup.sh")],
        cwd=tmp_path,
        env={**os.environ, "PYTHON": str(stub)},
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 1
    assert "3.11 to 3.13" in result.stdout
    assert not (tmp_path / "venv").exists()
    assert "Python 3.14 is not supported" in (ROOT / "requirements.txt").read_text()
