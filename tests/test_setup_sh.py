"""``setup.sh`` must document the current single-process app, not the retired
three-server layout.

The closing instructions used to tell a fresh contributor to run
``python server.py`` and ``python caption_server.py`` — neither file exists in
the repository — and to give each server its own terminal. Its sanity check
keyed off ``burn_server.py`` (a legacy reference file), and it prompted for
FAL/Luma/Late.dev keys that no code in this repository reads (the app reads
``OPENAI_API_KEY``, ``XAI_API_KEY`` and ``REPLICATE_API_TOKEN``; a grep of the
Python sources finds no reader for ``FAL_KEY``, ``LUMA_API_KEY``,
``LATE_ORG_ID`` or ``LATE_API_KEY``).

These tests pin the fixed script: it must point at ``python app.py``, gate on
``app.py`` instead of ``burn_server.py``, install the frontend with
``npm ci``, and must not reference the retired entrypoints or the dead key
prompts. They also run ``bash -n`` so the script stays syntactically valid.
No subprocess execution of ``setup.sh`` itself: the offline guard in
``tests/conftest.py`` is a per-process audit hook and would not see a child
shell's network traffic.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / "setup.sh"

# Keys no Python source in this repository reads (verified by test below).
DEAD_KEYS = ("FAL_KEY", "LUMA_API_KEY", "LATE_ORG_ID", "LATE_API_KEY")

# Keys the repository actually reads somewhere in Python sources.
READ_KEYS = ("OPENAI_API_KEY", "XAI_API_KEY", "REPLICATE_API_TOKEN")

# Entry points that do not exist in git (the retired three-server layout).
RETIRED_ENTRYPOINTS = ("server.py", "caption_server.py")


def _text() -> str:
    return SETUP.read_text(encoding="utf-8")


def test_setup_sh_exists():
    assert SETUP.is_file()
    assert SETUP.stat().st_mode & 0o111, "setup.sh should stay executable"


def test_setup_sh_is_valid_bash():
    result = subprocess.run(
        ["bash", "-n", str(SETUP)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr


def test_start_instructions_point_at_app_py():
    text = _text()
    assert "python app.py" in text
    # No line may present a retired entrypoint as a start command
    # (``python server.py`` / ``python caption_server.py``).
    for name in RETIRED_ENTRYPOINTS:
        assert not re.search(
            rf"python\s+{re.escape(name)}\b", text
        ), f"setup.sh still tells users to run python {name}"


def test_sanity_check_keys_off_app_py_not_burn_server():
    text = _text()
    assert '[ ! -f "app.py" ]' in text
    assert '[ ! -f "burn_server.py" ]' not in text


def test_front_end_install_step_present():
    text = _text()
    assert "npm ci" in text
    assert "npm run dev" in text


def test_dead_key_prompts_are_gone():
    text = _text()
    for key in DEAD_KEYS:
        assert key not in text, f"setup.sh still references unused key {key}"


def test_live_key_prompts_are_kept():
    text = _text()
    for key in READ_KEYS:
        assert key in text, f"setup.sh lost the prompt for {key}"


def test_dead_keys_have_no_python_reader():
    """The four removed keys really are dead: no Python source reads them.

    This is the evidence side of the change — if someone adds a real reader
    for one of these keys, this test fails and the prompt should come back.
    This test file itself is excluded (it names the keys to assert on them).
    """
    for key in DEAD_KEYS:
        hits = [
            path
            for path in ROOT.glob("**/*.py")
            if "node_modules" not in path.parts
            and "venv" not in path.parts
            and path != Path(__file__).resolve()
            and key in path.read_text(encoding="utf-8", errors="ignore")
        ]
        assert hits == [], f"{key} is now read by: {hits}"


def test_retired_entrypoints_do_not_exist():
    for name in RETIRED_ENTRYPOINTS:
        assert not (ROOT / name).exists(), f"{name} unexpectedly exists in repo root"


def test_repos_own_docs_match_script_start_command():
    """CLAUDE.md's dev workflow and the script must agree on ``python app.py``."""
    claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert "python app.py" in claude
