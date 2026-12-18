#!/usr/bin/env python3
"""CI gate: run the offline pytest suite and fail only on regressions.

Some tests need live services, local binaries, or data that never enters git,
so they fail on a clean checkout. Those known failures are listed in
tests/ci-known-failures.txt. The gate fails when a test outside that list
fails or errors. Known failures that now pass are reported so the list can
shrink. Lines ending in "*" are flaky prefixes: never gated either way.

Usage (from the repo root):
  python tools/ci_gate.py                   # gate
  python tools/ci_gate.py --write-baseline  # rewrite the known-failures list
Extra arguments after "--" go to pytest.

A bare "*" line (a flaky prefix of the empty string) would ignore every
failure, so load_baseline refuses it and the gate fails closed.
"""
import argparse
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE = os.path.join(ROOT, "tests", "ci-known-failures.txt")
LINE = re.compile(r"^(FAILED|ERROR) (\S+)")


class BaselineError(Exception):
    """The known-failures baseline contains an unusable entry."""


def load_baseline():
    if not os.path.exists(BASELINE):
        return set()
    with open(BASELINE, encoding="utf-8") as fh:
        entries = {l.strip() for l in fh if l.strip() and not l.startswith("#")}
    if "*" in entries:
        raise BaselineError(
            f"bare '*' in {os.path.relpath(BASELINE, ROOT)} makes the flaky "
            "prefix empty, which matches every test id; write explicit flaky "
            "entries instead (for example tests/test_x.py::test_y*)"
        )
    return entries


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write-baseline", action="store_true")
    ap.add_argument("--failed-out", help="write every failing test id to this file")
    ap.add_argument("pytest_args", nargs="*")
    a = ap.parse_args()

    os.chdir(ROOT)
    env = dict(os.environ)
    env.pop("RAILWAY_VOLUME_MOUNT_PATH", None)
    cmd = [sys.executable, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider",
           "-rfE", "--tb=short", "-W", "ignore", "--durations=15", *a.pytest_args]
    if os.environ.get("CI_GATE_TIMEOUT"):
        cmd += ["--timeout", os.environ["CI_GATE_TIMEOUT"]]
    if os.environ.get("CI_GATE_XDIST"):
        cmd += ["-n", os.environ["CI_GATE_XDIST"]]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, env=env)
    failed = set()
    for line in proc.stdout:
        sys.stdout.write(line)
        m = LINE.match(line)
        if m:
            failed.add(m.group(2))
    rc = proc.wait()
    if rc not in (0, 1):
        print(f"\npytest exited with {rc} (not a plain test failure): gate fails")
        return rc
    if rc == 1 and not failed:
        print("\npytest exited 1 but no FAILED/ERROR line was parsed: gate fails")
        return 1

    if a.failed_out:
        with open(a.failed_out, "w", encoding="utf-8") as fh:
            fh.write("".join(f"{t}\n" for t in sorted(failed)))

    if a.write_baseline:
        with open(BASELINE, "w", encoding="utf-8") as fh:
            fh.write("# Tests that fail on a clean checkout (live services or local data needed).\n")
            fh.write("# Regenerate with: python tools/ci_gate.py --write-baseline\n")
            fh.write("".join(f"{t}\n" for t in sorted(failed)))
        print(f"wrote {len(failed)} known failures to {os.path.relpath(BASELINE)}")
        return 0

    try:
        known = load_baseline()
    except BaselineError as exc:
        print(f"\nknown-failures baseline is unusable: {exc}")
        return 1
    flaky = tuple(k[:-1] for k in known if k.endswith("*"))
    known = {k for k in known if not k.endswith("*")}
    failed = {t for t in failed if not (flaky and t.startswith(flaky))}
    new = sorted(failed - known)
    fixed = sorted(known - failed)
    print(f"\n{len(failed)} failing, {len(known)} known, {len(new)} new, {len(fixed)} now passing")
    if fixed:
        print("\nKnown failures that now pass (remove them from tests/ci-known-failures.txt):")
        for t in fixed:
            print(f"  {t}")
    if new:
        print("\nNEW failures (not in tests/ci-known-failures.txt):")
        for t in new:
            print(f"  {t}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
