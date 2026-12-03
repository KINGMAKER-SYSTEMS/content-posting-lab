"""The agent guide points at AGENTS.md and the archived CLAUDE.md snapshot.

Guards the contract that CLAUDE.md is a short current guide, that AGENTS.md opens
with a one-page summary covering run, test, deploy, and logs and alerts, and that
every repo path the guide names exists.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLAUDE = ROOT / "CLAUDE.md"
AGENTS = ROOT / "AGENTS.md"
ARCHIVE = ROOT / "docs" / "claude-md-2026-04-archive.md"

_LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
_PATH = re.compile(r"`((?:docs|events|tests|tools|scripts)/[^`\s]+)`")


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    nxt = re.search(r"^## ", text[start + len(heading):], re.M)
    return text[start: start + len(heading) + (nxt.start() if nxt else len(text))]


def test_claude_md_is_short_and_points_to_agents():
    text = CLAUDE.read_text(encoding="utf-8")
    assert len(text.splitlines()) <= 80
    assert "AGENTS.md" in text
    assert "python app.py" in text
    assert "Last updated:** 2026-12-03" in text


def test_agents_md_opens_with_one_page_summary():
    text = AGENTS.read_text(encoding="utf-8")
    summary = _section(text, "## Start here (one page)")
    assert text.index("## Start here (one page)") < text.index("## Purpose")
    assert len(summary.splitlines()) <= 70
    for heading in ("**Run.**", "**Test.**", "**Deploy.**", "**Logs and alerts.**"):
        assert heading in summary


def test_guide_links_and_paths_exist():
    for doc in (CLAUDE, AGENTS):
        text = doc.read_text(encoding="utf-8")
        for target in _LINK.findall(text):
            if target.startswith(("http://", "https://")):
                continue
            assert (doc.parent / target).exists(), f"{doc.name} links missing {target}"
        for rel in _PATH.findall(text):
            assert (ROOT / rel.rstrip(".,;:")).exists() or "*" in rel or "<" in rel, (
                f"{doc.name} names missing {rel}"
            )
    assert ARCHIVE.exists()
