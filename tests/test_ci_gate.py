"""tools/ci_gate.py: pass/fail decisions from fake pytest output (no real pytest run)."""
import io

import pytest

from tools import ci_gate


class FakePopen:
    output = ""
    rc = 0
    cmds = []

    def __init__(self, cmd, **kwargs):
        FakePopen.cmds.append(cmd)
        self.stdout = io.StringIO(FakePopen.output)
        self._rc = FakePopen.rc

    def wait(self):
        return self._rc


def run_gate(monkeypatch, tmp_path, output, rc, baseline=None, argv=()):
    baseline_path = tmp_path / "ci-known-failures.txt"
    if baseline is not None:
        baseline_path.write_text(baseline, encoding="utf-8")
    monkeypatch.setattr(ci_gate, "BASELINE", str(baseline_path))
    monkeypatch.setattr(ci_gate.os, "chdir", lambda path: None)
    monkeypatch.setattr(ci_gate.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(FakePopen, "output", output)
    monkeypatch.setattr(FakePopen, "rc", rc)
    monkeypatch.setattr(ci_gate.sys, "argv", ["ci_gate.py", *argv])
    return ci_gate.main(), baseline_path


def test_new_failure_fails_gate(monkeypatch, tmp_path, capsys):
    out = "FAILED tests/test_a.py::test_new - AssertionError\n1 failed in 1s\n"
    rc, _ = run_gate(monkeypatch, tmp_path, out, 1, baseline="")
    assert rc == 1
    assert "NEW failures" in capsys.readouterr().out


def test_failure_listed_in_baseline_passes(monkeypatch, tmp_path):
    out = "FAILED tests/test_a.py::test_old\n1 failed in 1s\n"
    rc, _ = run_gate(monkeypatch, tmp_path, out, 1,
                     baseline="# comment\ntests/test_a.py::test_old\n")
    assert rc == 0


def test_flaky_prefix_entry_ignores_matching_failure(monkeypatch, tmp_path):
    out = ("FAILED tests/test_flaky.py::test_x\n"
           "ERROR tests/test_flaky.py::test_y\n"
           "2 failed in 1s\n")
    rc, _ = run_gate(monkeypatch, tmp_path, out, 1,
                     baseline="tests/test_flaky.py::*\n")
    assert rc == 0


def test_flaky_prefix_does_not_hide_other_failures(monkeypatch, tmp_path):
    out = "FAILED tests/test_other.py::test_x\n1 failed in 1s\n"
    rc, _ = run_gate(monkeypatch, tmp_path, out, 1,
                     baseline="tests/test_flaky.py::*\n")
    assert rc == 1


def test_bare_star_baseline_fails_gate(monkeypatch, tmp_path, capsys):
    out = "FAILED tests/test_a.py::test_old\n1 failed in 1s\n"
    rc, _ = run_gate(monkeypatch, tmp_path, out, 1, baseline="*\n")
    assert rc == 1
    text = capsys.readouterr().out
    assert "baseline is unusable" in text
    assert "bare '*'" in text


def test_bare_star_baseline_fails_gate_even_when_all_tests_pass(monkeypatch, tmp_path, capsys):
    out = "5 passed in 1s\n"
    rc, _ = run_gate(monkeypatch, tmp_path, out, 0, baseline="*\n")
    assert rc == 1
    assert "baseline is unusable" in capsys.readouterr().out


def test_bare_star_among_other_entries_fails_gate(monkeypatch, tmp_path, capsys):
    out = "FAILED tests/test_a.py::test_old\n1 failed in 1s\n"
    rc, _ = run_gate(monkeypatch, tmp_path, out, 1,
                     baseline="tests/test_a.py::test_old\n*\n")
    assert rc == 1
    assert "baseline is unusable" in capsys.readouterr().out


def test_missing_baseline_still_passes(monkeypatch, tmp_path):
    out = "1 passed in 1s\n"
    rc, _ = run_gate(monkeypatch, tmp_path, out, 0, baseline=None)
    assert rc == 0


def test_known_failure_that_now_passes_is_reported(monkeypatch, tmp_path, capsys):
    out = "1 passed in 1s\n"
    rc, _ = run_gate(monkeypatch, tmp_path, out, 0,
                     baseline="tests/test_old.py::test_gone\n")
    text = capsys.readouterr().out
    assert rc == 0
    assert "now pass" in text
    assert "tests/test_old.py::test_gone" in text


def test_rc1_without_parsed_failure_fails_gate(monkeypatch, tmp_path, capsys):
    out = "collected 10 items\n...truncated output\n"
    rc, _ = run_gate(monkeypatch, tmp_path, out, 1, baseline="")
    assert rc != 0
    assert "no FAILED/ERROR line was parsed" in capsys.readouterr().out


def test_rc1_without_parsed_failure_refuses_write_baseline(monkeypatch, tmp_path):
    rc, path = run_gate(monkeypatch, tmp_path, "garbled\n", 1, baseline=None,
                        argv=["--write-baseline"])
    assert rc != 0
    assert not path.exists()


@pytest.mark.parametrize("code", [2, 3, 5])
def test_other_exit_codes_returned_as_is(monkeypatch, tmp_path, code):
    rc, _ = run_gate(monkeypatch, tmp_path, "FAILED tests/test_a.py::test_x\n", code,
                     baseline="")
    assert rc == code


def test_write_baseline_writes_sorted_list_and_returns_zero(monkeypatch, tmp_path):
    out = ("FAILED tests/test_b.py::test_two\n"
           "ERROR tests/test_a.py::test_one\n"
           "2 failed in 1s\n")
    rc, path = run_gate(monkeypatch, tmp_path, out, 1, baseline=None,
                        argv=["--write-baseline"])
    assert rc == 0
    lines = [l for l in path.read_text(encoding="utf-8").splitlines()
             if l and not l.startswith("#")]
    assert lines == ["tests/test_a.py::test_one", "tests/test_b.py::test_two"]
