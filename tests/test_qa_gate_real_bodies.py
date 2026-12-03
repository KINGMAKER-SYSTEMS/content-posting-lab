"""Real-body controls for the QA gate.

Bodies the Seeno lead PASSed or FAILed by hand on 11-18 must come out of the
gate the same way (ruling L57062: look FAILs are warnings with a score under
100, not blocks). Those labeled files are not in this repo. Synthetic lavfi
clips in ``tests/qa_gate_clips.py`` stay a separate suite and are never
relabeled as this evidence.

The comparison is the ``qa_gate_real_bodies`` marker and the
``lead_body_rows`` fixture. Opt in with:

    QA_GATE_REAL_BODIES_TSV=/path/to/lead-bodies.tsv pytest -q -m qa_gate_real_bodies tests/test_qa_gate_real_bodies.py

``QA_GATE_REAL_BODIES_TSV`` is tab-separated, with ``#`` comments::

    name  path  flags  expect_ok  must_warn  must_block

flags: comma list of still, fade, audio=allowed, fps=<n>, target=<seconds>,
anysize (a provider's native frame), sideways (the 3-frame picture test),
repair (copy to tmp and run the SAR repair); ``-`` for none.
must_warn / must_block: comma list of codes that must be present, or ``-``.
expect_ok: ``1`` pass, anything else fail.

Unset, the comparison is skipped and names that command. ``-m qa_gate_real_bodies``
without the variable fails, and so does any mark expression that selects this
test only because it carries that marker. A filter that matches the test for
another reason, such as ``-m 'not slow'``, keeps the skip: ``-m`` only means
the test matches the expression, which is not a request for this corpus. When
the variable is set, a missing or unreadable TSV, a TSV with no data rows, or
a missing referenced video fails and names the path.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
from _pytest.mark.expression import Expression

from services import qa_gate


ENV = "QA_GATE_REAL_BODIES_TSV"
MARKER = "qa_gate_real_bodies"
REAL_BODY_COMMAND = (
    "QA_GATE_REAL_BODIES_TSV=/path/to/lead-bodies.tsv "
    "pytest -q -m qa_gate_real_bodies tests/test_qa_gate_real_bodies.py"
)
_ROOT = Path(__file__).resolve().parents[1]


class _RealBodiesError(Exception):
    """``QA_GATE_REAL_BODIES_TSV`` is set and the corpus cannot be used."""


@dataclass(frozen=True)
class _RealBodyRow:
    name: str
    path: str
    flags: str
    expect_ok: bool
    must_warn: tuple[str, ...]
    must_block: tuple[str, ...]


@dataclass(frozen=True)
class _Resolution:
    rows: tuple[_RealBodyRow, ...] = ()
    failure: str = ""
    skip: str = ""


def _configured_tsv(environ: Mapping[str, str]) -> Path | None:
    raw = str(environ.get(ENV, "")).strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def _explicit_real_body_opt_in(markexpr: str) -> bool:
    """The expression selects this test only because it carries the marker.

    Pytest ``-m`` keeps every matching test. ``not slow`` matches a test that
    is not marked ``slow``, including this one, without naming the corpus.
    That incidental match stays a skip when the TSV is unset. The run fails
    for a missing corpus only when dropping this marker would drop the test.
    """
    expr = (markexpr or "").strip()
    if not expr:
        return False
    compiled = Expression.compile(expr)
    carried = frozenset({MARKER})

    def matches(marks: frozenset[str]) -> bool:
        return bool(compiled.evaluate(lambda name, **_kwargs: name in marks))

    return matches(carried) and not matches(frozenset())


def _codes(field: str) -> tuple[str, ...]:
    if field == "-":
        return ()
    return tuple(field.split(","))


def _load_rows(tsv: Path) -> list[_RealBodyRow]:
    if not tsv.is_file():
        raise _RealBodiesError(f"{ENV} is not a file: {tsv}")
    try:
        text = tsv.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise _RealBodiesError(f"{ENV} could not be read: {tsv}: {exc}") from exc
    rows: list[_RealBodyRow] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 6:
            raise _RealBodiesError(
                f"{ENV} row {lineno} needs 6 tab-separated fields, got {len(parts)}: {tsv}"
            )
        name, path, flags, expect_ok, must_warn, must_block = parts
        rows.append(_RealBodyRow(
            name=name,
            path=path,
            flags=flags,
            expect_ok=expect_ok == "1",
            must_warn=_codes(must_warn),
            must_block=_codes(must_block),
        ))
    if not rows:
        raise _RealBodiesError(f"{ENV} has no data rows: {tsv}")
    return rows


def _missing_videos(rows: list[_RealBodyRow]) -> list[str]:
    missing = []
    for row in rows:
        body = Path(row.path).expanduser()
        if not body.is_file():
            missing.append(f"{row.name}: {body}")
    return missing


def _resolve_lead_bodies(environ: Mapping[str, str], markexpr: str) -> _Resolution:
    """Decide what the opt-in comparison should do. The test applies skip or fail."""
    tsv = _configured_tsv(environ)
    if tsv is None:
        if _explicit_real_body_opt_in(markexpr):
            return _Resolution(failure=(
                f"{ENV} is not set. Marker {MARKER} compares the lead's "
                "11-18 hand-reviewed bodies. "
                f"Command: {REAL_BODY_COMMAND}"
            ))
        return _Resolution(skip=(
            "The lead's 11-18 hand-reviewed bodies are outside this checkout. "
            f"Synthetic clips are a different suite. Opt in with marker {MARKER}: "
            f"{REAL_BODY_COMMAND}"
        ))
    try:
        rows = _load_rows(tsv)
    except _RealBodiesError as exc:
        return _Resolution(failure=str(exc))
    missing = _missing_videos(rows)
    if missing:
        return _Resolution(failure=f"{ENV} references missing videos:\n" + "\n".join(missing))
    return _Resolution(rows=tuple(rows))


def _policy(flags: str) -> tuple[qa_gate.QaPolicy, bool]:
    fields: dict = {}
    repair = False
    fps = 30.0
    target = None
    for flag in ([] if flags == "-" else flags.split(",")):
        key, _, value = flag.partition("=")
        if key == "still":
            fields["still"] = True
        elif key == "fade":
            fields["fade"] = True
        elif key == "audio":
            fields["audio"] = value
        elif key == "fps":
            fps = float(value)
        elif key == "target":
            target = float(value)
        elif key == "repair":
            repair = True
        elif key == "sound":
            fields["sound_id"] = value
        elif key == "anysize":
            fields["width"] = fields["height"] = None
        elif key == "sideways":
            fields["sideways_check"] = True
    fields["fps"] = fps
    if target is not None:
        fields["expected_frames"] = qa_gate.frames_for(target, fps)
    return qa_gate.QaPolicy(**fields), repair


def _assert_lead_verdict(tmp_path: Path, row: _RealBodyRow) -> None:
    body = Path(row.path).expanduser()
    policy, repair = _policy(row.flags)
    if repair:
        # Never write to the archive: the repair runs on a private copy.
        copy = tmp_path / body.name
        shutil.copyfile(body, copy)
        verdict = qa_gate.validate_and_repair(copy, policy)
        assert verdict.repaired_sar
    else:
        verdict = qa_gate.validate_clip(body, policy)
    warnings = [item.code for item in verdict.warnings]
    blocks = [item.code for item in verdict.blocks]
    assert verdict.ok is row.expect_ok, (blocks, warnings, [item.detail for item in verdict.findings])
    for code in row.must_warn:
        assert code in warnings, (warnings, [item.detail for item in verdict.findings])
    for code in row.must_block:
        assert code in blocks, (blocks, [item.detail for item in verdict.findings])
    if row.expect_ok and not row.must_warn:
        assert verdict.score == 100, warnings
    if row.must_warn:
        assert verdict.score < 100


@pytest.fixture
def lead_body_rows(request):
    return _resolve_lead_bodies(os.environ, request.config.option.markexpr or "")


@pytest.mark.qa_gate_real_bodies
def test_real_body_matches_the_leads_verdict(tmp_path, lead_body_rows):
    if lead_body_rows.skip:
        pytest.skip(lead_body_rows.skip)
    if lead_body_rows.failure:
        pytest.fail(lead_body_rows.failure)
    mismatches = []
    for row in lead_body_rows.rows:
        try:
            _assert_lead_verdict(tmp_path, row)
        except AssertionError as exc:
            mismatches.append(f"{row.name}: {exc}")
    if mismatches:
        pytest.fail("lead verdict mismatches:\n" + "\n".join(mismatches))


def test_the_opt_in_marker_is_registered(pytestconfig):
    names = [line.split(":", 1)[0].strip() for line in pytestconfig.getini("markers")]
    assert MARKER in names


def test_the_real_body_command_is_documented():
    guide = (_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    compact_guide = " ".join(guide.split())
    assert " ".join(REAL_BODY_COMMAND.split()) in compact_guide
    assert MARKER in guide and ENV in guide
    assert "lead_body_rows" in guide
    assert REAL_BODY_COMMAND in __doc__


def test_the_lead_comparison_carries_the_opt_in_marker():
    marks = getattr(test_real_body_matches_the_leads_verdict, "pytestmark", [])
    if not isinstance(marks, list):
        marks = [marks]
    assert any(mark.name == MARKER for mark in marks)


def test_default_run_skips_and_names_the_command():
    resolution = _resolve_lead_bodies({}, "")
    assert resolution.failure == ""
    assert MARKER in resolution.skip
    assert REAL_BODY_COMMAND in resolution.skip


def test_selecting_the_marker_without_a_tsv_fails():
    resolution = _resolve_lead_bodies({}, MARKER)
    assert resolution.skip == ""
    assert f"{ENV} is not set" in resolution.failure
    assert REAL_BODY_COMMAND in resolution.failure


def test_excluding_the_marker_does_not_opt_in():
    resolution = _resolve_lead_bodies({}, f"not {MARKER}")
    assert resolution.failure == ""
    assert resolution.skip


@pytest.mark.parametrize("markexpr", [
    "not slow",
    "not integration",
    "not slow and not integration",
    "slow or not slow",
])
def test_an_unrelated_marker_filter_keeps_the_unconfigured_skip(markexpr):
    resolution = _resolve_lead_bodies({}, markexpr)
    assert resolution.failure == ""
    assert MARKER in resolution.skip
    assert REAL_BODY_COMMAND in resolution.skip
    assert "is not set" not in resolution.skip


@pytest.mark.parametrize("markexpr", [
    f"{MARKER} and not slow",
    f"{MARKER} or slow",
    f"({MARKER})",
])
def test_an_expression_that_needs_the_marker_fails_without_a_tsv(markexpr):
    resolution = _resolve_lead_bodies({}, markexpr)
    assert resolution.skip == ""
    assert f"{ENV} is not set" in resolution.failure
    assert REAL_BODY_COMMAND in resolution.failure


def test_a_blank_variable_is_unset():
    resolution = _resolve_lead_bodies({ENV: "  \n"}, "")
    assert resolution.failure == ""
    assert resolution.skip


def test_a_missing_configured_tsv_fails(tmp_path):
    missing = tmp_path / "lead-bodies.tsv"
    resolution = _resolve_lead_bodies({ENV: str(missing)}, "")
    assert "is not a file" in resolution.failure
    assert str(missing) in resolution.failure
    assert resolution.skip == ""


def test_a_directory_configured_as_the_tsv_fails(tmp_path):
    resolution = _resolve_lead_bodies({ENV: str(tmp_path)}, MARKER)
    assert "is not a file" in resolution.failure
    assert str(tmp_path) in resolution.failure


@pytest.mark.parametrize("body", ["", "\n", "# name\tpath\tflags\texpect_ok\tmust_warn\tmust_block\n\n"])
def test_an_empty_configured_tsv_fails(tmp_path, body):
    tsv = tmp_path / "lead-bodies.tsv"
    tsv.write_text(body, encoding="utf-8")
    resolution = _resolve_lead_bodies({ENV: str(tsv)}, "")
    assert "no data rows" in resolution.failure
    assert str(tsv) in resolution.failure
    assert resolution.rows == ()


def test_a_short_configured_row_fails(tmp_path):
    tsv = tmp_path / "lead-bodies.tsv"
    tsv.write_text("only-a-name\n", encoding="utf-8")
    resolution = _resolve_lead_bodies({ENV: str(tsv)}, "")
    assert "row 1" in resolution.failure
    assert "6 tab-separated fields" in resolution.failure


def test_an_unreadable_configured_tsv_fails(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root reads chmod 000 files")
    tsv = tmp_path / "lead-bodies.tsv"
    tsv.write_text("row\t/tmp/missing.mp4\t-\t1\t-\t-\n", encoding="utf-8")
    tsv.chmod(0)
    try:
        resolution = _resolve_lead_bodies({ENV: str(tsv)}, "")
        assert "could not be read" in resolution.failure
        assert str(tsv) in resolution.failure
    finally:
        tsv.chmod(0o644)


def test_missing_referenced_videos_are_named(tmp_path):
    first = tmp_path / "pass-one.mp4"
    second = tmp_path / "fail-two.mp4"
    tsv = tmp_path / "lead-bodies.tsv"
    tsv.write_text(
        f"pass-one\t{first}\t-\t1\t-\t-\n"
        f"fail-two\t{second}\tstill\t0\t-\tqa_freeze\n",
        encoding="utf-8",
    )
    resolution = _resolve_lead_bodies({ENV: str(tsv)}, "")
    assert "references missing videos" in resolution.failure
    assert f"pass-one: {first}" in resolution.failure
    assert f"fail-two: {second}" in resolution.failure
    assert resolution.skip == ""
    assert resolution.rows == ()


def test_a_present_file_loads_without_running_the_gate(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"synthetic-bytes-are-not-a-lead-verdict")
    tsv = tmp_path / "lead-bodies.tsv"
    tsv.write_text(f"local-file\t{video}\tfade,audio=allowed\t0\tqa_freeze\t-\n", encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise AssertionError("the gate ran while reading the TSV")

    monkeypatch.setattr(qa_gate, "validate_clip", boom)
    monkeypatch.setattr(qa_gate, "validate_and_repair", boom)
    resolution = _resolve_lead_bodies({ENV: str(tsv)}, "")
    assert resolution.failure == "" and resolution.skip == ""
    assert [(row.name, row.expect_ok, row.must_warn, row.flags) for row in resolution.rows] == [
        ("local-file", False, ("qa_freeze",), "fade,audio=allowed"),
    ]


def _run_corpus_test(env: dict[str, str], *extra: str) -> subprocess.CompletedProcess[str]:
    child_env = os.environ.copy()
    child_env.pop(ENV, None)
    child_env.pop("PYTEST_ADDOPTS", None)
    child_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
         "tests/test_qa_gate_real_bodies.py::test_real_body_matches_the_leads_verdict", *extra],
        cwd=_ROOT,
        env=child_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


def test_an_unconfigured_pytest_run_skips_one_test_instead_of_an_empty_parameter_set():
    proc = _run_corpus_test({})
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "empty parameter set" not in combined
    assert "1 skipped" in combined
    assert REAL_BODY_COMMAND in combined
    assert "SKIPPED" in combined


def test_a_marker_only_pytest_run_fails_when_the_tsv_is_unset():
    proc = _run_corpus_test({}, "-m", MARKER)
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, combined
    assert f"{ENV} is not set" in combined
    assert "1 failed" in combined
    assert "1 error" not in combined


def test_an_unrelated_exclusion_pytest_run_skips_when_the_tsv_is_unset():
    proc = _run_corpus_test({}, "-m", "not slow")
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "1 skipped" in combined
    assert REAL_BODY_COMMAND in combined
    assert f"{ENV} is not set" not in combined
    assert "failed" not in combined.lower()


def test_a_configured_pytest_run_fails_for_a_missing_video(tmp_path):
    video = tmp_path / "gone.mp4"
    tsv = tmp_path / "lead-bodies.tsv"
    tsv.write_text(f"gone-body\t{video}\t-\t1\t-\t-\n", encoding="utf-8")
    proc = _run_corpus_test({ENV: str(tsv)})
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, combined
    assert "references missing videos" in combined
    assert "gone-body:" in combined
    assert "skipped" not in combined.lower()
