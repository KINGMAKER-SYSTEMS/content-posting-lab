"""tools/blockout/send_to_lab.py: a clip the Lab already accepted is never sent twice, even when a
later batch fails. Drives main() end to end with a fake Lab client; no network, Lab or ffprobe."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("send_to_lab_under_test", ROOT / "tools/blockout/send_to_lab.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


class FakeLab:
    """Stands in for httpx.Client. Records every file name uploaded; fails the Nth upload-batch call."""

    def __init__(self, log: dict):
        self.log = log

    def __call__(self, *args, **kwargs):          # used as the httpx.Client constructor
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, path, data=None, files=None, json=None):
        if path == "/api/clipper/upload-batch":
            self.log["batch_calls"] += 1
            if self.log["batch_calls"] == self.log.get("fail_on_batch"):
                raise RuntimeError("Lab went away during batch")
            names = [name for _, (name, _fh, _ct) in files]
            self.log["uploaded"] += names
            return _Resp({"batch_id": f"b{self.log['batch_calls']}",
                          "files": [{"path": f"staging/{n}"} for n in names]})
        if path == "/api/clipper/trim-batch":
            return _Resp({"job_id": f"job-{json['batch_id']}",
                          "clips": [{"ok": True, "url": f"/clips/{t['original_name']}"} for t in json["trims"]]})
        raise AssertionError(f"unexpected route {path}")


@pytest.fixture
def lab_env(tmp_path, monkeypatch):
    mod = _load()
    lib = tmp_path / "library"
    (lib / "pov").mkdir(parents=True)
    manifest = []
    for i in range(25):                       # three batches of 10 / 10 / 5
        rel = f"pov/clip{i:02d}.mp4"
        (lib / rel).write_bytes(f"clip-{i}".encode())
        manifest.append({"format": "pov-seasonal", "scene": "s", "file": rel})
    (lib / "manifest.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(mod, "LIBRARY", lib)
    monkeypatch.setattr(mod, "LEDGER", lib / "lab-sent.jsonl")
    monkeypatch.setattr(mod, "duration", lambda p: 5.0)
    monkeypatch.delenv("LAB_API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["send_to_lab.py", "--format", "pov-seasonal", "--project", "p",
                                      "--lab", "http://lab.test"])
    return mod, lib


def _run(mod, monkeypatch, log):
    monkeypatch.setattr(mod.httpx, "Client", FakeLab(log))
    mod.main()


def test_failed_later_batch_keeps_earlier_batches_recorded(lab_env, monkeypatch):
    mod, lib = lab_env
    first = {"batch_calls": 0, "uploaded": [], "fail_on_batch": 2}
    with pytest.raises(RuntimeError):
        _run(mod, monkeypatch, first)
    assert len(first["uploaded"]) == 10            # batch 1 reached the Lab, batch 2 failed

    second = {"batch_calls": 0, "uploaded": []}
    _run(mod, monkeypatch, second)
    assert not set(first["uploaded"]) & set(second["uploaded"]), "a clip from batch 1 was sent twice"
    assert sorted(first["uploaded"] + second["uploaded"]) == [f"clip{i:02d}.mp4" for i in range(25)]

    third = {"batch_calls": 0, "uploaded": []}
    _run(mod, monkeypatch, third)
    assert third["uploaded"] == []                  # everything is in the ledger now


def test_ledger_format_is_unchanged_jsonl(lab_env, monkeypatch):
    mod, lib = lab_env
    (lib / "lab-sent.jsonl").write_text(json.dumps({"source": "old", "sha256": "x", "lab": "http://lab.test",
                                                    "project": "p", "ok": True}))      # no trailing newline
    _run(mod, monkeypatch, {"batch_calls": 0, "uploaded": []})
    lines = (lib / "lab-sent.jsonl").read_text().splitlines()
    rows = [json.loads(line) for line in lines]
    assert len(rows) == 26 and rows[0]["source"] == "old"
    assert set(rows[1]) == {"source", "sha256", "lab", "project", "job_id", "url", "ok", "error"}
    assert not list(lib.glob(".lab-sent.jsonl.*.tmp"))
