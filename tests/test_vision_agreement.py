"""Unit tests for scripts/vision_agreement.py preflight() and run()."""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx
import pytest

from providers import backend_order
from scripts import vision_agreement as va


def _write_manifest(tmp_path: Path, answers: list[str]) -> Path:
    manifest = tmp_path / "manifest.jsonl"
    rows = [
        {"path": f"frame-{i:03d}.jpg", "answer": answer, "clip": "clip.mp4", "at": float(i)}
        for i, answer in enumerate(answers)
    ]
    manifest.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return manifest


class _FakeResponse:
    def __init__(self, payload=None, *, json_error: Exception | None = None):
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error is not None:
            raise self._json_error
        return self._payload


# --- preflight() ---


@pytest.mark.parametrize("load1", [12.0, 15.7])
def test_preflight_refuses_load_at_or_above_max(monkeypatch, load1):
    monkeypatch.setattr(va.os, "getloadavg", lambda: (load1, 1.0, 1.0))

    def _should_not_run(*args, **kwargs):
        raise AssertionError("should stop before checking model residency or ComfyUI")

    monkeypatch.setattr(va.gate, "_studio_resident", _should_not_run)
    monkeypatch.setattr(va.httpx, "get", _should_not_run)

    reason = va.preflight(va.DEFAULT_URL, va.DEFAULT_MODEL, 12.0, va.DEFAULT_COMFYUI)
    assert reason == f"load1 {load1:.1f} >= 12"


def test_preflight_refuses_when_model_is_not_resident(monkeypatch):
    monkeypatch.setattr(va.os, "getloadavg", lambda: (2.5, 1.0, 1.0))
    seen = {}

    def _not_resident(url, model, deadline):
        seen["url"] = url
        seen["model"] = model
        return False

    monkeypatch.setattr(va.gate, "_studio_resident", _not_resident)
    monkeypatch.setattr(
        va.httpx,
        "get",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not probe ComfyUI")),
    )

    reason = va.preflight("http://studio:11434/v1/chat/completions", "test-vision:9b", 12.0, va.DEFAULT_COMFYUI)
    assert reason == "test-vision:9b is not loaded (this script never loads a model)"
    assert seen == {"url": "http://studio:11434/v1/chat/completions", "model": "test-vision:9b"}


@pytest.mark.parametrize(
    "queue_body",
    [
        {"queue_running": [["job-1"]], "queue_pending": []},
        {"queue_running": [], "queue_pending": [["job-2"]]},
        {"queue_running": [["job-1"]], "queue_pending": [["job-2"]]},
    ],
)
def test_preflight_refuses_running_or_pending_comfyui_queue(monkeypatch, queue_body):
    monkeypatch.setattr(va.os, "getloadavg", lambda: (1.0, 1.0, 1.0))
    monkeypatch.setattr(va.gate, "_studio_resident", lambda url, model, deadline: True)
    requested = {}

    def _fake_get(url, *, timeout):
        requested["url"] = url
        requested["timeout"] = timeout
        return _FakeResponse(queue_body)

    monkeypatch.setattr(va.httpx, "get", _fake_get)

    reason = va.preflight(va.DEFAULT_URL, va.DEFAULT_MODEL, 12.0, "http://127.0.0.1:8188/")
    assert reason == "a ComfyUI render is running"
    assert requested == {"url": "http://127.0.0.1:8188/queue", "timeout": 5}


def test_preflight_allows_idle_comfyui_queue(monkeypatch):
    monkeypatch.setattr(va.os, "getloadavg", lambda: (3.2, 2.0, 1.5))
    monkeypatch.setattr(va.gate, "_studio_resident", lambda url, model, deadline: True)
    monkeypatch.setattr(
        va.httpx,
        "get",
        lambda url, timeout=5: _FakeResponse({"queue_running": [], "queue_pending": []}),
    )

    assert va.preflight(va.DEFAULT_URL, va.DEFAULT_MODEL, 12.0, va.DEFAULT_COMFYUI) is None


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("timed out"),
        ValueError("invalid json"),
    ],
)
def test_preflight_returns_none_when_comfyui_is_unreachable_or_non_json(monkeypatch, error):
    monkeypatch.setattr(va.os, "getloadavg", lambda: (1.0, 1.0, 1.0))
    monkeypatch.setattr(va.gate, "_studio_resident", lambda url, model, deadline: True)

    def _fake_get(url, *, timeout):
        if isinstance(error, httpx.HTTPError):
            raise error
        return _FakeResponse(json_error=error)

    monkeypatch.setattr(va.httpx, "get", _fake_get)

    assert va.preflight(va.DEFAULT_URL, va.DEFAULT_MODEL, 12.0, va.DEFAULT_COMFYUI) is None


# --- run() & main(["run", ...]) ---


def test_run_returns_3_and_prints_refused_when_preflight_fails(tmp_path, monkeypatch, capsys):
    manifest = _write_manifest(tmp_path, ["clean", "text"])
    out = tmp_path / "result.json"

    monkeypatch.setattr(va, "preflight", lambda url, model, max_load, comfyui: "load1 14.0 >= 12")
    monkeypatch.setattr(
        va,
        "_ask",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("_ask should not run when refused")),
    )

    code = va.main(["run", "--manifest", str(manifest), "--out", str(out)])

    assert code == 3
    assert capsys.readouterr().out.strip() == "REFUSED: load1 14.0 >= 12"
    assert not out.exists()


def test_run_cli_wires_max_load_into_preflight(tmp_path, monkeypatch, capsys):
    manifest = _write_manifest(tmp_path, ["clean"])
    out = tmp_path / "result.json"
    monkeypatch.setattr(va.os, "getloadavg", lambda: (4.5, 1.0, 1.0))

    code = va.main(["run", "--manifest", str(manifest), "--out", str(out), "--max-load", "4.0"])

    assert code == 3
    assert "REFUSED: load1 4.5 >= 4" in capsys.readouterr().out
    assert not out.exists()


def test_run_counts_errors_as_wrong_in_rate_and_builds_confusion_matrix(tmp_path, monkeypatch, capsys):
    answers = ["clean", "clean", "text", "text", "text"]
    verdicts = ["clean", "text", "text", "clean", "error:ReadTimeout"]
    manifest = _write_manifest(tmp_path, answers)
    out = tmp_path / "result.json"

    monkeypatch.setattr(va, "preflight", lambda *a: None)
    calls = []

    def _fake_ask(image_path, *, url, model, provider, key=""):
        calls.append((image_path, url, model, provider, key))
        return verdicts[len(calls) - 1]

    monkeypatch.setattr(va, "_ask", _fake_ask)

    code = va.main([
        "run",
        "--manifest", str(manifest),
        "--out", str(out),
        "--url", "http://studio.local:11434/v1/chat/completions",
        "--model", "mimo-fast:9b",
    ])

    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    summary = payload["agreement"]

    # 2 correct out of 5 total frames (0.4), even though only 4 were answered (2/4 = 0.5).
    assert summary["model"] == "mimo-fast:9b"
    assert summary["frames"] == 5
    assert summary["answered"] == 4
    assert summary["rate"] == 0.4
    assert summary["stopped"] is None
    assert "reference" not in summary
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", summary["measuredAt"])
    assert summary["confusion"] == {
        "clean": {"clean": 1, "text": 1},
        "text": {"text": 1, "clean": 1, "error:ReadTimeout": 1},
    }

    assert len(payload["frames"]) == 5
    assert [f["studio"] for f in payload["frames"]] == verdicts
    assert all(f["reference"] is None for f in payload["frames"])
    assert len(calls) == 5
    assert calls[0] == (
        tmp_path / "frame-000.jpg",
        "http://studio.local:11434/v1/chat/completions",
        "mimo-fast:9b",
        "studio",
        "",
    )
    assert json.loads(capsys.readouterr().out.strip()) == summary


@pytest.mark.parametrize(
    ("total_frames", "preflight_returns", "expected_frames", "expected_stopped"),
    [
        (15, [None, "a ComfyUI render is running"], 10, "a ComfyUI render is running"),
        (25, [None, None, "load1 13.5 >= 12"], 20, "load1 13.5 >= 12"),
    ],
)
def test_run_rechecks_every_ten_frames_and_stops_early(
    tmp_path, monkeypatch, total_frames, preflight_returns, expected_frames, expected_stopped
):
    assert va._RECHECK_EVERY == 10
    answers = ["clean" if i % 2 == 0 else "text" for i in range(total_frames)]
    manifest = _write_manifest(tmp_path, answers)
    out = tmp_path / "result.json"

    preflight_calls = []

    def _fake_preflight(url, model, max_load, comfyui):
        preflight_calls.append((url, model, max_load, comfyui))
        return preflight_returns[len(preflight_calls) - 1]

    asked = []

    def _fake_ask(image_path, *, url, model, provider, key=""):
        asked.append(image_path.name)
        idx = int(image_path.stem.split("-")[1])
        return answers[idx]

    monkeypatch.setattr(va, "preflight", _fake_preflight)
    monkeypatch.setattr(va, "_ask", _fake_ask)

    code = va.main(["run", "--manifest", str(manifest), "--out", str(out)])

    assert code == 0
    assert len(preflight_calls) == len(preflight_returns)
    assert len(asked) == expected_frames

    payload = json.loads(out.read_text(encoding="utf-8"))
    summary = payload["agreement"]
    assert summary["frames"] == expected_frames
    assert summary["answered"] == expected_frames
    assert summary["rate"] == 1.0
    assert summary["stopped"] == expected_stopped
    assert len(payload["frames"]) == expected_frames
    assert [f["path"] for f in payload["frames"]] == [f"frame-{i:03d}.jpg" for i in range(expected_frames)]


@pytest.mark.parametrize(
    ("answers", "studio_verdicts", "ref_verdicts", "expected_accuracy", "expected_agree", "expected_rate"),
    [
        # Studio matches all known answers (1.0), but agrees with reference on only 2/4 (0.5) -> min is 0.5.
        (
            ["clean", "text", "clean", "text"],
            ["clean", "text", "clean", "text"],
            ["clean", "text", "text", "clean"],
            0.5,
            0.5,
            0.5,
        ),
        # Studio matches 2/4 known answers (0.5), agrees with reference on 4/4 (1.0) -> min is 0.5.
        (
            ["clean", "text", "clean", "text"],
            ["clean", "text", "text", "clean"],
            ["clean", "text", "text", "clean"],
            0.5,
            1.0,
            0.5,
        ),
    ],
)
def test_run_with_reference_takes_min_of_known_rate_and_agreement_with_studio(
    tmp_path,
    monkeypatch,
    answers,
    studio_verdicts,
    ref_verdicts,
    expected_accuracy,
    expected_agree,
    expected_rate,
):
    manifest = _write_manifest(tmp_path, answers)
    out = tmp_path / "result.json"

    monkeypatch.setenv("CONTENT_LAB_VISION_API_KEY", "secret-vision-key")
    monkeypatch.setattr(va, "preflight", lambda *a: None)

    studio_iter = iter(studio_verdicts)
    ref_iter = iter(ref_verdicts)
    ref_calls = []

    def _fake_ask(image_path, *, url, model, provider, key=""):
        if provider == "studio":
            assert key == ""
            return next(studio_iter)
        ref_calls.append((image_path, url, model, provider, key))
        return next(ref_iter)

    monkeypatch.setattr(va, "_ask", _fake_ask)

    code = va.main(["run", "--manifest", str(manifest), "--out", str(out), "--reference"])

    assert code == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    summary = payload["agreement"]

    assert summary["rate"] == expected_rate
    assert summary["reference"] == {
        "model": va.gate.MODEL,
        "frames": len(answers),
        "accuracy": expected_accuracy,
        "agreementWithStudio": expected_agree,
    }
    assert [f["reference"] for f in payload["frames"]] == ref_verdicts
    assert len(ref_calls) == len(answers)
    assert ref_calls[0] == (
        tmp_path / "frame-000.jpg",
        va.gate.VISION_URL,
        va.gate.MODEL,
        va.gate.VISION_PROVIDER,
        "secret-vision-key",
    )


@pytest.mark.parametrize("env_value", [None, "", "   "])
def test_run_with_reference_skips_reference_when_api_key_missing(tmp_path, monkeypatch, capsys, env_value):
    manifest = _write_manifest(tmp_path, ["clean", "text"])
    out = tmp_path / "result.json"

    if env_value is None:
        monkeypatch.delenv("CONTENT_LAB_VISION_API_KEY", raising=False)
    else:
        monkeypatch.setenv("CONTENT_LAB_VISION_API_KEY", env_value)

    monkeypatch.setattr(va, "preflight", lambda *a: None)
    providers_called = []

    def _fake_ask(image_path, *, url, model, provider, key=""):
        providers_called.append(provider)
        return "clean" if image_path.name == "frame-000.jpg" else "text"

    monkeypatch.setattr(va, "_ask", _fake_ask)

    code = va.main(["run", "--manifest", str(manifest), "--out", str(out), "--reference"])

    assert code == 0
    stdout = capsys.readouterr().out
    assert "note: --reference needs CONTENT_LAB_VISION_API_KEY; comparing with known answers only" in stdout
    assert providers_called == ["studio", "studio"]

    payload = json.loads(out.read_text(encoding="utf-8"))
    summary = payload["agreement"]
    assert "reference" not in summary
    assert summary["rate"] == 1.0
    assert all(f["reference"] is None for f in payload["frames"])


def test_ask_returns_verdict_and_formats_request_errors(tmp_path, monkeypatch):
    img = tmp_path / "sample.jpg"
    img.write_bytes(b"fake-jpeg-bytes")

    monkeypatch.setattr(va.gate, "_vision_request", lambda *a, **kw: {"verdict": "clean"})
    assert va._ask(img, url=va.DEFAULT_URL, model=va.DEFAULT_MODEL, provider="studio") == "clean"

    monkeypatch.setattr(
        va.gate,
        "_vision_request",
        lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectTimeout("timeout")),
    )
    assert va._ask(img, url=va.DEFAULT_URL, model=va.DEFAULT_MODEL, provider="studio") == "error:ConnectTimeout"

    monkeypatch.setattr(
        va.gate,
        "_vision_request",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("bad verdict")),
    )
    assert va._ask(img, url=va.DEFAULT_URL, model=va.DEFAULT_MODEL, provider="studio") == "error:RuntimeError"


def test_run_output_agreement_record_satisfies_backend_order_gate(tmp_path, monkeypatch):
    manifest = _write_manifest(tmp_path, ["clean", "text", "clean", "text"])
    out = tmp_path / "result.json"

    monkeypatch.setattr(va, "preflight", lambda *a: None)
    verdicts = iter(["clean", "text", "clean", "text"])
    monkeypatch.setattr(va, "_ask", lambda *a, **kw: next(verdicts))

    assert va.main(["run", "--manifest", str(manifest), "--out", str(out), "--model", "mimo-v2.6:9b-nvfp4"]) == 0
    agreement = json.loads(out.read_text(encoding="utf-8"))["agreement"]

    cfg = {
        "fast_model": "mimo-v2.6:9b-nvfp4",
        "min_agreement": 0.95,
        "min_frames": 4,
        "agreement": agreement,
    }
    assert backend_order._agreement_passed(cfg) is True

    too_few = dict(cfg, min_frames=200)
    assert backend_order._agreement_passed(too_few) is False
