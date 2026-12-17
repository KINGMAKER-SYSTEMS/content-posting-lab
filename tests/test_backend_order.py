"""Local-first generation with a bounded hosted fallback (providers/backend_order.py).

The Studio-down drill points COMFYUI_URL at a loopback port nothing listens on:
the job must land on the hosted twin, log one ALERT for the outage (not one per
job) and one fallback line per job, and never reserve the same job twice.
"""

import asyncio
import json
import logging
import socket
import time

import httpx
import pytest

from providers import PROVIDERS, backend_order, base, comfyui, replicate
from services import generation_budget, local_worker_queue
from services import visual_admission as gate

KEY = "worker-secret"


def _unreachable_url() -> str:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()  # nothing listens here now: connections are refused
    return f"http://127.0.0.1:{port}"


@pytest.fixture(autouse=True)
def clean_state(monkeypatch, tmp_path):
    backend_order.reset()
    local_worker_queue.reset()
    comfyui._server_gates.clear()
    comfyui._server_model.clear()
    comfyui._server_waiting.clear()
    monkeypatch.setattr(comfyui, "_FREE_SETTLE_SECONDS", 0)
    store = tmp_path / "control_plane_jobs.json"
    monkeypatch.setattr(generation_budget, "jobs_store_path", lambda: store)
    monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", "50")
    monkeypatch.delenv("CONTENT_LAB_BACKEND_ORDER", raising=False)
    monkeypatch.delenv("CONTENT_LAB_VISION_STUDIO_URL", raising=False)

    async def fake_download(client, url, dest):
        dest.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64)

    monkeypatch.setattr(base, "download_media", fake_download)
    yield
    backend_order.reset()
    local_worker_queue.reset()


class _Recorder:
    def __init__(self, result="https://hosted.test/out.mp4", errors=()):
        self.calls: list[dict] = []
        self.result = result
        self.errors = list(errors)

    async def __call__(self, prompt, params, client):
        self.calls.append(params)
        if self.errors:
            raise self.errors.pop(0)
        params["entry"]["provider_request_id"] = f"req-{len(self.calls)}"
        return self.result


@pytest.fixture
def hosted(monkeypatch):
    recorder = _Recorder()
    monkeypatch.setattr(replicate, "generate", recorder)
    return recorder


def _spent() -> float:
    return generation_budget.spent_usd_at(generation_budget.jobs_store_path())


async def _job(tmp_path, provider, job_id="job-1", entry_extra=None, **extra):
    entry = {"index": 0, "status": "queued", **(entry_extra or {})}
    jobs = {job_id: {"videos": [entry]}}
    await base.generate_one(job_id, 0, provider, "a calm sea", "9:16", "480p", 5, None,
                            jobs, tmp_path, **extra)
    return jobs[job_id]["videos"][0]


def _messages(caplog, needle):
    return [r.getMessage() for r in caplog.records if needle in r.getMessage()]


# --- the Studio-down drill ---------------------------------------------------

async def test_studio_down_drill_falls_to_hosted_with_one_warning(monkeypatch, tmp_path, hosted, caplog):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())
    caplog.set_level(logging.INFO, logger="content_lab.backend_order")

    first = await _job(tmp_path, "wan-t2v", "job-1")
    second = await _job(tmp_path, "wan-t2v", "job-2")

    for entry in (first, second):
        assert entry["status"] == "done", entry.get("error")
        assert entry["served_provider"] == "wan-t2v"
        assert entry["billing"] == "hosted"
        assert entry["backend_attempts"] == [
            {"provider": "local-wan-t2v", "outcome": "skipped", "reason": "unreachable"},
            {"provider": "wan-t2v", "outcome": "served"},
        ]
    assert len(hosted.calls) == 2
    # The outage is handled, so it is one warning line, not an alert.
    assert _messages(caplog, "unavailable") == [
        "backend-order: local engine local-wan-t2v unavailable (unreachable); serving from the hosted twin"]
    assert _messages(caplog, "ALERT") == []
    assert len(_messages(caplog, "backend-order fallback")) == 2
    # The caller reserved the provider it asked for; the fallback adds nothing.
    assert _spent() == 0


async def test_local_request_falls_to_hosted_twin_and_reserves_once(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())

    entry = await _job(tmp_path, "local-wan-t2v", "job-9")
    assert entry["status"] == "done", entry.get("error")
    assert entry["served_provider"] == "wan-t2v"
    call = hosted.calls[0]
    assert call["model_id"] == PROVIDERS["wan-t2v"]["models"][0]
    assert call["cost_usd"] == pytest.approx(0.05)
    assert _spent() == pytest.approx(0.05)

    # A retry of the same job reuses its reservation: never billed twice.
    again = await _job(tmp_path, "local-wan-t2v", "job-9")
    assert again["status"] == "done"
    assert _spent() == pytest.approx(0.05)


async def test_hosted_fallback_respects_the_zero_budget_stop(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", "0")
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())

    entry = await _job(tmp_path, "local-wan-t2v")
    assert entry["status"] == "error"
    assert entry["error"] == "generation_daily_budget_reached"
    assert hosted.calls == []


async def test_off_by_default_a_job_uses_only_its_own_provider(monkeypatch, tmp_path, hosted):
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())

    entry = await _job(tmp_path, "local-wan-t2v")
    assert entry["status"] == "error"  # same failure as before this change
    assert hosted.calls == []
    assert "backend_attempts" not in entry and "served_provider" not in entry


# --- local first -------------------------------------------------------------

async def _ready(client):
    return True, "ok"


async def test_reachable_studio_serves_the_hosted_request_locally(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", "0")  # free either way
    monkeypatch.setattr(backend_order, "local_ready", _ready)
    local = _Recorder("http://comfy.test/view?filename=wan.mp4")
    monkeypatch.setattr(comfyui, "generate", local)

    entry = await _job(tmp_path, "wan-t2v", model_id="wan-video/wan-2.2-t2v-fast", cost_usd=0.05)
    assert entry["status"] == "done", entry.get("error")
    assert entry["served_provider"] == "local-wan-t2v"
    assert entry["billing"] == "local"
    assert local.calls[0]["model_id"] == comfyui.WAN_T2V  # the caller's hosted model id is replaced
    assert local.calls[0]["cost_usd"] == 0.0
    assert local.calls[0]["local_claim_timeout"] == 600
    assert hosted.calls == []


async def test_failed_local_render_falls_forward_then_recovers(monkeypatch, tmp_path, hosted, caplog):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setattr(backend_order, "local_ready", _ready)
    local = _Recorder("http://comfy.test/view?filename=wan.mp4",
                      errors=[RuntimeError("ComfyUI generation timed out")])
    monkeypatch.setattr(comfyui, "generate", local)
    caplog.set_level(logging.INFO, logger="content_lab.backend_order")

    first = await _job(tmp_path, "wan-t2v", "job-1")
    assert first["served_provider"] == "wan-t2v"
    assert first["backend_attempts"][0]["outcome"] == "failed"
    assert first["backend_attempts"][0]["reason"] == "timeout"
    second = await _job(tmp_path, "wan-t2v", "job-2")
    assert second["served_provider"] == "local-wan-t2v"
    assert len(_messages(caplog, "unavailable (timeout)")) == 1
    assert _messages(caplog, "ALERT") == []
    assert _messages(caplog, "is back") == ["backend-order: local engine local-wan-t2v is back"]



# --- a stopped job stays stopped: never revived as a paid fallback (#426) ----

async def _stopped_while_waiting(tmp_path, provider, job_id, until_waiting):
    entry = {"index": 0, "status": "queued"}
    jobs = {job_id: {"videos": [entry]}}
    task = asyncio.create_task(base.generate_one(
        job_id, 0, provider, "a calm sea", "9:16", "480p", 5, None, jobs, tmp_path))
    deadline = time.monotonic() + 2
    while not until_waiting(entry):
        assert time.monotonic() < deadline, entry
        await asyncio.sleep(0.005)
    entry["status"] = "error"  # what routers.video._sweep_stuck_entries does
    entry["error"] = "Stuck in 'queued' for over 90 minutes"
    await asyncio.wait_for(task, 2)
    return entry


@pytest.mark.parametrize("provider", ["local-wan-t2v", "wan-t2v"])
async def test_worker_job_stopped_in_line_is_not_sent_to_the_paid_twin(monkeypatch, tmp_path, hosted, provider):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", comfyui.WORKER_QUEUE)
    monkeypatch.setattr(local_worker_queue, "_WAIT_SLICE_SECONDS", 0.01)
    local_worker_queue.touch()  # a worker is online and idle, so the job goes local

    entry = await _stopped_while_waiting(
        tmp_path, provider, "job-stop", lambda e: e.get("status") == "queued" and e.get("provider_request_id"))
    assert hosted.calls == []
    assert _spent() == 0
    assert entry["status"] == "error"
    assert entry.get("served_provider") is None


async def test_direct_job_stopped_at_the_studio_gate_is_not_sent_to_the_paid_twin(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    server = "http://comfy.test"
    monkeypatch.setitem(base.API_KEYS, "comfyui", server)
    monkeypatch.setattr(backend_order, "local_ready", _ready)
    gate = comfyui._server_gates.setdefault(server, comfyui._ServerGate(server))
    await gate.acquire(comfyui.WAN_T2V)  # the Studio is busy with an earlier render

    async def release_soon():
        await asyncio.sleep(0.05)
        gate.release()

    releaser = asyncio.create_task(release_soon())
    entry = await _stopped_while_waiting(
        tmp_path, "local-wan-t2v", "job-gate", lambda e: comfyui.waiting_jobs(server) > 0)
    await releaser
    assert hosted.calls == []
    assert _spent() == 0
    assert entry["status"] == "error"
    assert not gate.locked()


# --- a paid fallback takes a paid slot ---------------------------------------

def test_paid_fallback_of_a_local_request_takes_a_paid_slot(sync_client, monkeypatch):
    """A local request holds only a local permit; when it falls to its paid twin,
    that hosted request must also count against the paid providers' limit."""
    from routers import video as video_router

    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())
    paid = asyncio.Semaphore(1)
    monkeypatch.setattr(video_router, "_gen_semaphore", paid)
    monkeypatch.setattr(video_router, "_local_gen_semaphore", asyncio.Semaphore(1))
    held: list[bool] = []

    async def hosted_generate(prompt, params, client):
        held.append(paid.locked())
        return "https://hosted.test/out.mp4"

    monkeypatch.setattr(replicate, "generate", hosted_generate)
    response = sync_client.post("/api/video/generate", data={
        "prompt": "a calm sea", "provider": "local-wan-t2v", "count": "1",
        "aspect_ratio": "9:16", "resolution": "480p", "project": "video-suite"})
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]
    deadline = time.monotonic() + 5
    entry: dict = {}
    while time.monotonic() < deadline:
        entry = sync_client.get(f"/api/video/jobs/{job_id}").json()["videos"][0]
        if entry["status"] in ("done", "error"):
            break
        time.sleep(0.01)
    assert entry.get("served_provider") == "wan-t2v", entry
    assert held == [True]
    assert not paid.locked()  # released when the hosted request finished


# --- a paid request the Studio serves never touches the paid budget ---------

def _post_and_wait(sync_client, provider):
    response = sync_client.post("/api/video/generate", data={
        "prompt": "a calm sea", "provider": provider, "count": "1", "duration": "5",
        "aspect_ratio": "9:16", "resolution": "480p", "project": "video-suite"})
    if response.status_code != 200:
        return response, None
    job_id = response.json()["job_id"]
    deadline = time.monotonic() + 5
    entry: dict = {}
    while time.monotonic() < deadline:
        entry = sync_client.get(f"/api/video/jobs/{job_id}").json()["videos"][0]
        if entry["status"] in ("done", "error"):
            break
        time.sleep(0.01)
    return response, entry


@pytest.fixture
def studio_first(monkeypatch):
    """Ordering on, a paid request whose chain starts with a Studio engine."""
    from routers import video as video_router

    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "replicate", "test-replicate-key")
    monkeypatch.setitem(base.API_KEYS, "comfyui", "http://comfy.test")
    paid = asyncio.Semaphore(1)
    monkeypatch.setattr(video_router, "_gen_semaphore", paid)
    monkeypatch.setattr(video_router, "_local_gen_semaphore", asyncio.Semaphore(1))
    return paid


@pytest.mark.parametrize("budget", ["0", "50"])
def test_paid_request_the_studio_serves_is_free_even_with_no_paid_budget(
        sync_client, monkeypatch, hosted, studio_first, budget):
    monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", budget)
    monkeypatch.setattr(backend_order, "local_ready", _ready)
    held: list[bool] = []

    async def local_generate(prompt, params, client):
        held.append(studio_first.locked())
        return "http://comfy.test/view?filename=wan.mp4"

    monkeypatch.setattr(comfyui, "generate", local_generate)
    response, entry = _post_and_wait(sync_client, "wan-t2v")
    assert response.status_code == 200, response.text  # not refused by the paid budget
    assert entry["status"] == "done", entry
    assert entry["served_provider"] == "local-wan-t2v"
    assert hosted.calls == []
    assert held == [False]  # a Studio render holds no paid slot
    assert _spent() == 0  # and leaves no paid charge behind


def test_paid_fallback_of_a_studio_first_request_reserves_once_in_a_paid_slot(
        sync_client, monkeypatch, studio_first):
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())
    held: list[bool] = []

    async def hosted_generate(prompt, params, client):
        held.append(studio_first.locked())
        return "https://hosted.test/out.mp4"

    monkeypatch.setattr(replicate, "generate", hosted_generate)
    response, entry = _post_and_wait(sync_client, "wan-t2v")
    assert response.status_code == 200, response.text
    assert entry["status"] == "done", entry
    assert entry["served_provider"] == "wan-t2v"
    assert held == [True]
    assert not studio_first.locked()
    assert _spent() == pytest.approx(0.05)  # one paid generation, reserved once


def test_paid_fallback_of_a_studio_first_request_respects_the_zero_budget_stop(
        sync_client, monkeypatch, hosted, studio_first):
    monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", "0")
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())
    response, entry = _post_and_wait(sync_client, "wan-t2v")
    assert response.status_code == 200, response.text
    assert entry["status"] == "error"
    assert "generation_daily_budget_reached" in entry["error"]
    assert hosted.calls == []
    assert _spent() == 0


def test_paid_request_with_ordering_off_is_still_refused_by_the_paid_budget(
        sync_client, monkeypatch, hosted, studio_first):
    monkeypatch.delenv("CONTENT_LAB_BACKEND_ORDER")
    monkeypatch.setenv("LAB_GENERATION_DAILY_BUDGET_USD", "0")
    response, _entry = _post_and_wait(sync_client, "wan-t2v")
    assert response.status_code == 429
    assert response.json()["detail"]["error"] == "generation_daily_budget_reached"
    assert hosted.calls == []


async def test_request_the_local_engine_cannot_take_goes_hosted_without_alert(monkeypatch, tmp_path, hosted, caplog):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setattr(backend_order, "local_ready", _ready)
    monkeypatch.setattr(comfyui, "generate", _Recorder(errors=[ValueError("resolution must be 480p or 720p")]))
    caplog.set_level(logging.INFO, logger="content_lab.backend_order")

    entry = await _job(tmp_path, "wan-t2v")
    assert entry["served_provider"] == "wan-t2v"
    assert entry["backend_attempts"][0] == {"provider": "local-wan-t2v", "outcome": "skipped",
                                            "reason": "request_shape"}
    assert _messages(caplog, "ALERT") == []


async def test_alert_fires_only_when_every_backend_failed(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())
    failing = _Recorder(errors=[RuntimeError("Prediction failed (code: E005)")])
    monkeypatch.setattr(replicate, "generate", failing)
    caplog.set_level(logging.INFO, logger="content_lab.backend_order")

    entry = await _job(tmp_path, "wan-i2v-fast", "job-x")
    assert entry["status"] == "error" and "E005" in entry["error"]
    assert len(failing.calls) == 1  # no second paid try
    alerts = _messages(caplog, "ALERT backend-order")
    assert len(alerts) == 1
    assert "job=job-x#0 every backend failed: local-wan-i2v skipped (unreachable), then wan-i2v-fast" in alerts[0]


async def test_studio_down_then_back_returns_jobs_to_local(monkeypatch, tmp_path, hosted, caplog):
    """Recovery drill: a real loopback ComfyUI /queue that is down, then comes back."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Queue(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"queue_running": [], "queue_pending": []}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    url = _unreachable_url()
    monkeypatch.setitem(base.API_KEYS, "comfyui", url)
    local = _Recorder(url + "/view?filename=wan.mp4")
    monkeypatch.setattr(comfyui, "generate", local)
    caplog.set_level(logging.INFO, logger="content_lab.backend_order")

    down = await _job(tmp_path, "wan-t2v", "job-1")
    assert down["served_provider"] == "wan-t2v" and local.calls == []

    server = ThreadingHTTPServer(("127.0.0.1", int(url.rsplit(":", 1)[1])), Queue)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        back = await _job(tmp_path, "wan-t2v", "job-2")
    finally:
        server.shutdown()
        server.server_close()
    assert back["served_provider"] == "local-wan-t2v" and back["billing"] == "local"
    assert len(local.calls) == 1 and len(hosted.calls) == 1
    assert _messages(caplog, "is back") == ["backend-order: local engine local-wan-t2v is back"]
    assert _messages(caplog, "ALERT") == []


async def test_resumed_hosted_prediction_never_detours_local(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")

    async def never(client):
        raise AssertionError("a resume must not probe the local engine")

    monkeypatch.setattr(backend_order, "local_ready", never)

    class Checkpoint:
        record = {"state": "submitted", "predictionId": "abc"}

    entry = await _job(tmp_path, "wan-t2v", entry_extra={"_prediction_checkpoint": Checkpoint()})
    assert entry["status"] == "done"
    assert len(hosted.calls) == 1
    assert "backend_attempts" not in entry


async def test_resumed_paid_fallback_of_a_local_request_resumes_on_its_paid_backend(monkeypatch, tmp_path, hosted):
    """A local request that fell back to its paid twin saved a hosted prediction
    checkpoint; its retry resumes that prediction, never the local engine."""
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")

    async def never(client):
        raise AssertionError("a resume must not probe the local engine")

    async def local_never(prompt, params, client):
        raise AssertionError("a hosted prediction must not resume on the local engine")

    monkeypatch.setattr(backend_order, "local_ready", never)
    monkeypatch.setattr(comfyui, "generate", local_never)
    # The original fallback reserved its paid generation under the job's fallback id.
    assert generation_budget.debit_generation_spend_at(
        generation_budget.jobs_store_path(), 0.05, "job-1#0:fallback:wan-t2v")

    class Checkpoint:
        record = {"state": "submitted", "predictionId": "abc",
                  "model": PROVIDERS["wan-t2v"]["models"][0]}

    entry = await _job(tmp_path, "local-wan-t2v", entry_extra={"_prediction_checkpoint": Checkpoint()})
    assert entry["status"] == "done", entry.get("error")
    assert len(hosted.calls) == 1
    assert hosted.calls[0]["model_id"] == PROVIDERS["wan-t2v"]["models"][0]
    assert entry["served_provider"] == "wan-t2v"
    assert _spent() == pytest.approx(0.05)  # resuming reserves nothing new


# --- refusing a busy engine --------------------------------------------------

async def test_busy_comfyui_is_refused_not_queued(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    server = "http://comfy.test:8188"
    monkeypatch.setitem(base.API_KEYS, "comfyui", server)
    depth = {"running": 1, "pending": 1}

    def queue(request):
        assert request.url.path == "/queue"
        return httpx.Response(200, json={"queue_running": [[0, "a"]] * depth["running"],
                                         "queue_pending": [[1, "b"]] * depth["pending"]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(queue)) as client:
        assert await backend_order.local_ready(client) == (False, "busy")
        depth.update(pending=0)
        assert await backend_order.local_ready(client) == (True, "ok")
        comfyui._server_waiting[server] = 1  # one more job of ours waiting for the lock
        assert await backend_order.local_ready(client) == (False, "busy")


def test_worker_readiness_follows_check_ins():
    assert local_worker_queue.worker_ready(2) == (False, "worker_offline")
    local_worker_queue.touch(busy=True)
    assert local_worker_queue.worker_ready(2) == (False, "worker_busy")
    local_worker_queue.touch()
    assert local_worker_queue.worker_ready(2) == (True, "ok")


async def test_worker_queue_full_is_refused(monkeypatch):
    local_worker_queue.touch()
    local_worker_queue.enqueue({"model_id": "m"})
    local_worker_queue.enqueue({"model_id": "m"})
    assert local_worker_queue.worker_ready(2) == (False, "queue_full")


async def test_unclaimed_worker_job_gives_up_after_the_claim_timeout(monkeypatch):
    monkeypatch.setattr(local_worker_queue, "_WAIT_SLICE_SECONDS", 0.01)
    local_worker_queue.touch()
    job = local_worker_queue.enqueue({"model_id": "m"})
    with pytest.raises(local_worker_queue.LocalWorkerError, match="not claimed"):
        await local_worker_queue.wait(job, {}, 60, claim_timeout=0.05)
    assert local_worker_queue.claim() is None  # a late worker cannot take it


def test_busy_check_in_takes_no_job(sync_client, monkeypatch):
    monkeypatch.setenv("LOCAL_WORKER_KEY", KEY)
    resp = sync_client.post("/api/local-worker/claim", params={"busy": "true"},
                            headers={"X-Worker-Key": KEY})
    assert resp.status_code == 200 and resp.json() == {"job": None}
    assert local_worker_queue.worker_ready(2) == (False, "worker_busy")


async def test_worker_skips_claims_while_its_comfyui_is_busy(monkeypatch):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "local_comfy_worker", Path(__file__).resolve().parents[1] / "scripts" / "local_comfy_worker.py")
    worker_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker_mod)
    state = {"running": [[0, "someone-else"]]}

    def comfy(request):
        return httpx.Response(200, json={"queue_running": state["running"], "queue_pending": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(comfy)) as client:
        worker = worker_mod.Worker("http://lab.test", KEY, "http://comfy.test:8188", client)
        assert await worker.busy() == "comfyui_busy"
        state["running"] = []
        assert await worker.busy() is None
        monkeypatch.setenv("LOCAL_WORKER_MAX_LOAD", "-1")
        assert await worker.busy() == "load"


# --- the order file ----------------------------------------------------------

def test_shipped_order_file_is_valid_and_local_first(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    assert backend_order.config() is not None
    assert backend_order.chain_for("wan-i2v") == ("local-wan-i2v", "wan-i2v")
    assert backend_order.chain_for("local-wan-i2v") == ("local-wan-i2v", "wan-i2v-fast")
    assert backend_order.chain_for("h3-highspeed") == ("local-h3-vertical", "h3-highspeed")
    assert backend_order.chain_for("hailuo") == ("hailuo",)
    assert backend_order.chain_for("flux-image") == ("flux-image",)
    assert backend_order.config()["vision"]["authority"] == "hint"


def test_generate_path_status_reports_effective_default_and_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", "http://comfy.test")

    assert backend_order.generate_path_status() == {
        "default_engine": "comfyui",
        "replicate_fallback_enabled": True,
        "comfyui_available": False,
    }

    _order_file(tmp_path, monkeypatch, local={"paid_fallback": False})
    assert backend_order.generate_path_status() == {
        "default_engine": "comfyui",
        "replicate_fallback_enabled": False,
        "comfyui_available": False,
    }

    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", None)
    assert backend_order.generate_path_status() == {
        "default_engine": "replicate",
        "replicate_fallback_enabled": False,
        "comfyui_available": False,
    }

    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "off")
    monkeypatch.setitem(base.API_KEYS, "comfyui", "http://comfy.test")
    assert backend_order.generate_path_status() == {
        "default_engine": "replicate",
        "replicate_fallback_enabled": False,
        "comfyui_available": False,
    }

    path = tmp_path / "malformed.json"
    path.write_text("{invalid json")
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", str(path))
    assert backend_order.config() is None
    assert backend_order.generate_path_status() == {
        "default_engine": "replicate",
        "replicate_fallback_enabled": False,
        "comfyui_available": False,
    }


@pytest.mark.parametrize("target", [None, "", "  \t"])
def test_generate_path_without_target_agrees_with_studio_first(monkeypatch, target):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", target)
    backend_order._mark("local-wan-t2v", True, "ok")

    assert backend_order.generate_path_status() == {
        "default_engine": "replicate",
        "replicate_fallback_enabled": False,
        "comfyui_available": False,
    }
    assert backend_order.studio_first("wan-t2v") is False


def test_generate_path_url_availability_uses_last_default_engine_mark(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", "  http://comfy.test:8188  ")

    def no_probe(*args, **kwargs):
        raise AssertionError("status must not probe ComfyUI")

    monkeypatch.setattr(backend_order, "local_ready", no_probe)
    monkeypatch.setattr(httpx.AsyncClient, "get", no_probe)
    assert backend_order.studio_first("wan-t2v") is True
    assert backend_order.generate_path_status()["default_engine"] == "comfyui"
    assert backend_order.generate_path_status()["comfyui_available"] is False
    backend_order._mark("local-wan-i2v", True, "ok")
    assert backend_order.generate_path_status()["comfyui_available"] is False
    backend_order._mark("local-wan-t2v", True, "ok")
    assert backend_order.generate_path_status()["comfyui_available"] is True
    backend_order._mark("local-wan-t2v", False, "busy")
    assert backend_order.generate_path_status()["comfyui_available"] is False
    assert backend_order.generate_path_status()["default_engine"] == "comfyui"


def test_generate_path_worker_availability_uses_in_memory_readiness(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", f"  {comfyui.WORKER_QUEUE}  ")

    assert backend_order.studio_first("wan-t2v") is True
    assert backend_order.generate_path_status() == {
        "default_engine": "comfyui",
        "replicate_fallback_enabled": True,
        "comfyui_available": False,
    }
    local_worker_queue.touch()
    assert backend_order.generate_path_status()["comfyui_available"] is True
    local_worker_queue.touch(busy=True)
    assert backend_order.generate_path_status()["comfyui_available"] is False
    assert backend_order.generate_path_status()["default_engine"] == "comfyui"


def test_generate_path_default_engine_follows_the_default_provider_chain(tmp_path, monkeypatch):
    """A local-first chain for another provider does not make Generate's default local.

    POST /api/video/generate defaults to wan-t2v. An order file that only names
    an image-to-video chain leaves that default on the hosted provider, which
    is where an omitted provider actually goes.
    """
    monkeypatch.setitem(base.API_KEYS, "comfyui", "http://comfy.test")
    _order_file(tmp_path, monkeypatch, chains={
        "video-i2v": [["local-wan-i2v", "wan-i2v-fast"]],
    })
    assert backend_order.chain_for("wan-t2v") == ("wan-t2v",)
    assert backend_order.generate_path_status() == {
        "default_engine": "replicate",
        "replicate_fallback_enabled": False,
        "comfyui_available": False,
    }

    _order_file(tmp_path, monkeypatch, chains={
        "video-t2v": [["local-wan-t2v", "wan-t2v"]],
    })
    assert backend_order.generate_path_status() == {
        "default_engine": "comfyui",
        "replicate_fallback_enabled": True,
        "comfyui_available": False,
    }

    _order_file(tmp_path, monkeypatch, chains={
        "video-t2v": [["wan-t2v"]],
        "video-i2v": [["local-wan-i2v", "wan-i2v-fast"]],
    })
    assert backend_order.generate_path_status() == {
        "default_engine": "replicate",
        "replicate_fallback_enabled": False,
        "comfyui_available": False,
    }


def test_generate_route_default_is_the_provider_health_reports(sync_client):
    spec = sync_client.get("/openapi.json").json()
    body = spec["paths"]["/api/video/generate"]["post"]["requestBody"]["content"][
        "multipart/form-data"]["schema"]
    name = body["$ref"].rsplit("/", 1)[-1]
    provider = spec["components"]["schemas"][name]["properties"]["provider"]
    assert provider["default"] == backend_order.DEFAULT_GENERATE_PROVIDER == "wan-t2v"


def test_generate_path_fallback_follows_default_local_to_replicate_chain(tmp_path, monkeypatch):
    monkeypatch.setitem(base.API_KEYS, "comfyui", "http://comfy.test")
    cases = [
        ({"video-t2v": [["local-wan-t2v", "wan-t2v"]]}, True, "comfyui", True),
        ({"video-t2v": [["local-h3-vertical", "wan-t2v"]]}, True, "comfyui", True),
        ({"video-t2v": [["local-wan-t2v", "wan-t2v"]]}, False, "comfyui", False),
        ({"video-t2v": [["wan-t2v"]]}, True, "replicate", False),
        ({"still": [["flux-image"]]}, True, "replicate", False),
    ]
    for chains, paid_fallback, engine, fallback in cases:
        local = {**json.loads(backend_order.DEFAULT_PATH.read_text())["local"],
                 "paid_fallback": paid_fallback}
        _order_file(tmp_path, monkeypatch, chains=chains, local=local)
        assert backend_order.generate_path_status() == {
            "default_engine": engine,
            "replicate_fallback_enabled": fallback,
            "comfyui_available": False,
        }, chains


def _order_file(tmp_path, monkeypatch, **overrides):
    data = json.loads(backend_order.DEFAULT_PATH.read_text())
    data.update(overrides)
    path = tmp_path / "order.json"
    path.write_text(json.dumps(data))
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", str(path))
    backend_order.reset()
    return data


@pytest.mark.parametrize("chains", [
    {"video-t2v": [["wan-t2v", "local-wan-t2v"]]},           # local after paid never runs
    {"video-i2v": [["local-wan-i2v", "wan-i2v", "hailuo"]]},  # two paid providers
    {"video-t2v": [["local-wan-t2v", "no-such-engine"]]},
])
def test_bad_order_file_fails_closed_to_each_jobs_own_provider(tmp_path, monkeypatch, caplog, chains):
    _order_file(tmp_path, monkeypatch, chains=chains)
    assert backend_order.config() is None
    assert backend_order.chain_for("wan-t2v") == ("wan-t2v",)
    assert len(_messages(caplog, "ALERT backend-order")) == 1


def test_vision_verdict_authority_needs_a_passing_agreement_run(tmp_path, monkeypatch, caplog):
    data = json.loads(backend_order.DEFAULT_PATH.read_text())
    studio = dict(data["vision"]["studio"], authority="verdict")
    _order_file(tmp_path, monkeypatch, vision={"studio": studio})
    assert backend_order.config()["vision"]["authority"] == "hint"
    assert _messages(caplog, "without a passing agreement record")

    passed = dict(studio, agreement={"model": studio["fast_model"], "rate": 0.97, "frames": 240})
    _order_file(tmp_path, monkeypatch, vision={"studio": passed})
    assert backend_order.config()["vision"]["authority"] == "verdict"
    low = dict(studio, agreement={"model": studio["fast_model"], "rate": 0.90, "frames": 240})
    _order_file(tmp_path, monkeypatch, vision={"studio": low})
    assert backend_order.config()["vision"]["authority"] == "hint"


# --- Studio vision -----------------------------------------------------------

def _vision_fake(calls, studio_verdict="clean", studio_error=None):
    def request(samples, deadline, *, url, model, provider, key=""):
        calls.append((provider, model))
        if provider == "studio":
            if studio_error:
                raise studio_error
            return {"verdict": studio_verdict, "reason": "local evidence",
                    "model": {"name": model, "provider": provider, "fallback": False, "fallbackReason": None}}
        return {"verdict": "clean", "reason": "hosted evidence",
                "model": {"name": model, "provider": provider, "fallback": False, "fallbackReason": None}}
    return request


def test_studio_vision_is_a_hint_beside_the_hosted_verdict(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setenv("CONTENT_LAB_VISION_STUDIO_URL", "http://127.0.0.1:11434/v1/chat/completions")
    monkeypatch.delenv("CONTENT_LAB_VISION_API_KEY", raising=False)
    monkeypatch.setattr(gate, "_studio_resident", lambda url, model, deadline: False)
    calls = []
    monkeypatch.setattr(gate, "_vision_request", _vision_fake(calls, studio_verdict="text"))

    result = gate._vision(["ZmFrZQ=="], time.monotonic() + 5)
    assert calls[0] == ("studio", "mimo-v2.6:9b-nvfp4")
    assert ("studio", "ornith-1.5:122b-nvfp4") not in calls  # decided; ornith never asked
    assert result["model"]["provider"] != "studio"  # the hosted fallback decided
    hint = result["model"]["studioHint"]
    assert hint["authority"] == "hint"
    assert hint["fast"] == {"model": "mimo-v2.6:9b-nvfp4", "verdict": "text", "reason": "local evidence"}


def test_hard_model_is_asked_only_when_already_loaded(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setenv("CONTENT_LAB_VISION_STUDIO_URL", "http://127.0.0.1:11434/v1/chat/completions")
    monkeypatch.delenv("CONTENT_LAB_VISION_API_KEY", raising=False)
    calls = []
    monkeypatch.setattr(gate, "_vision_request", _vision_fake(calls, studio_verdict="unavailable"))

    monkeypatch.setattr(gate, "_studio_resident", lambda url, model, deadline: False)
    result = gate._vision(["ZmFrZQ=="], time.monotonic() + 5)
    assert result["model"]["studioHint"]["hard"] == {"model": "ornith-1.5:122b-nvfp4", "skipped": "not_loaded"}

    calls.clear()
    monkeypatch.setattr(gate, "_studio_resident", lambda url, model, deadline: True)
    gate._vision(["ZmFrZQ=="], time.monotonic() + 5)
    assert ("studio", "ornith-1.5:122b-nvfp4") in calls


def test_studio_down_vision_still_reaches_the_hosted_fallback(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setenv("CONTENT_LAB_VISION_STUDIO_URL", _unreachable_url() + "/v1/chat/completions")
    monkeypatch.delenv("CONTENT_LAB_VISION_API_KEY", raising=False)
    monkeypatch.setattr(gate, "_studio_resident", lambda url, model, deadline: False)
    calls = []
    monkeypatch.setattr(gate, "_vision_request", _vision_fake(
        calls, studio_error=httpx.ConnectError("refused")))

    result = gate._vision(["ZmFrZQ=="], time.monotonic() + 5)
    assert result["verdict"] == "clean" and result["model"]["provider"] != "studio"
    assert result["model"]["studioHint"]["fast"]["error"] == "vision_transport_unavailable"


def test_studio_vision_verdict_after_a_passing_agreement_run(tmp_path, monkeypatch):
    data = json.loads(backend_order.DEFAULT_PATH.read_text())
    studio = dict(data["vision"]["studio"], authority="verdict",
                  agreement={"model": data["vision"]["studio"]["fast_model"], "rate": 0.97, "frames": 240})
    _order_file(tmp_path, monkeypatch, vision={"studio": studio})
    monkeypatch.setenv("CONTENT_LAB_VISION_STUDIO_URL", "http://127.0.0.1:11434/v1/chat/completions")
    monkeypatch.delenv("CONTENT_LAB_VISION_API_KEY", raising=False)
    calls = []
    monkeypatch.setattr(gate, "_vision_request", _vision_fake(calls, studio_verdict="clean"))

    result = gate._vision(["ZmFrZQ=="], time.monotonic() + 5)
    assert result["model"]["provider"] == "studio" and result["model"]["fallback"] is True
    assert calls == [("studio", "mimo-v2.6:9b-nvfp4")]  # no paid fallback call


def test_agreement_for_the_fast_model_gives_the_hard_model_no_verdict(tmp_path, monkeypatch):
    data = json.loads(backend_order.DEFAULT_PATH.read_text())
    studio = dict(data["vision"]["studio"], authority="verdict",
                  agreement={"model": data["vision"]["studio"]["fast_model"], "rate": 0.97, "frames": 240})
    _order_file(tmp_path, monkeypatch, vision={"studio": studio})
    monkeypatch.setenv("CONTENT_LAB_VISION_STUDIO_URL", "http://127.0.0.1:11434/v1/chat/completions")
    monkeypatch.delenv("CONTENT_LAB_VISION_API_KEY", raising=False)
    monkeypatch.setattr(gate, "_studio_resident", lambda url, model, deadline: True)
    calls = []
    hosted_or_studio = _vision_fake(calls, studio_verdict="clean")

    def request(samples, deadline, *, url, model, provider, key=""):
        if provider == "studio" and model == studio["fast_model"]:
            calls.append((provider, model))
            return {"verdict": "unavailable", "reason": "fast model undecided",
                    "model": {"name": model, "provider": provider, "fallback": False, "fallbackReason": None}}
        return hosted_or_studio(samples, deadline, url=url, model=model, provider=provider, key=key)

    monkeypatch.setattr(gate, "_vision_request", request)
    result = gate._vision(["ZmFrZQ=="], time.monotonic() + 5)
    assert ("studio", studio["hard_model"]) in calls  # asked, as a hint
    assert result["model"]["provider"] != "studio"  # the hosted fallback decided
    assert result["model"]["studioHint"]["hard"]["verdict"] == "clean"


def test_vision_without_studio_config_is_unchanged(monkeypatch):
    monkeypatch.delenv("CONTENT_LAB_VISION_API_KEY", raising=False)
    calls = []
    monkeypatch.setattr(gate, "_vision_request", _vision_fake(calls))
    result = gate._vision(["ZmFrZQ=="], time.monotonic() + 5)
    assert "studioHint" not in result["model"]
    assert all(provider != "studio" for provider, _ in calls)


def test_stuck_window_covers_the_slowest_engine_in_the_chain(monkeypatch):
    from datetime import datetime, timedelta, timezone

    from routers import video as video_router

    monkeypatch.setattr(video_router, "_save_jobs", lambda project: True)
    created = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()

    def job():
        return {"provider": "wan-t2v", "created_at": created, "videos": [{"status": "polling"}]}

    off = job()
    video_router._sweep_stuck_entries(off)
    assert off["videos"][0]["status"] == "error"  # hosted-only: 20-minute window, as before

    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", None)
    hosted_only = job()
    video_router._sweep_stuck_entries(hosted_only)
    assert hosted_only["videos"][0]["status"] == "error"  # no local engine: window unchanged

    monkeypatch.setitem(base.API_KEYS, "comfyui", "worker-queue")
    on = job()
    video_router._sweep_stuck_entries(on)
    assert on["videos"][0]["status"] == "polling"  # may be rendering on the local engine


# --- a full Studio queue never buys paid renders (local.overflow) ---------------

async def _busy(client):
    return False, "busy"


async def test_local_request_waits_in_a_busy_studio_line_instead_of_paying(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setattr(backend_order, "local_ready", _busy)
    local = _Recorder("http://comfy.test/view?filename=wan.mp4")
    monkeypatch.setattr(comfyui, "generate", local)

    entries = [await _job(tmp_path, "local-wan-t2v", f"bulk-{i}") for i in range(20)]
    for entry in entries:
        assert entry["status"] == "done", entry.get("error")
        assert entry["served_provider"] == "local-wan-t2v"
        assert entry["backend_attempts"] == [
            {"provider": "local-wan-t2v", "outcome": "served", "queued": True}]
    assert hosted.calls == []
    assert _spent() == 0
    # A waiting job's hand-off is not timed out into a paid fallback.
    assert all("local_claim_timeout" not in call for call in local.calls)


@pytest.mark.parametrize("reason", ["queue_full", "worker_busy"])
async def test_worker_busy_or_full_also_waits(monkeypatch, tmp_path, hosted, reason):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")

    async def not_ready(client):
        return False, reason

    monkeypatch.setattr(backend_order, "local_ready", not_ready)
    monkeypatch.setattr(comfyui, "generate", _Recorder("http://comfy.test/view?filename=wan.mp4"))
    entry = await _job(tmp_path, "local-wan-t2v")
    assert entry["served_provider"] == "local-wan-t2v"
    assert hosted.calls == []


async def test_a_down_studio_still_falls_back_for_a_local_request(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())
    entry = await _job(tmp_path, "local-wan-t2v", "job-down")
    assert entry["served_provider"] == "wan-t2v"
    assert entry["backend_attempts"][0] == {
        "provider": "local-wan-t2v", "outcome": "skipped", "reason": "unreachable"}


async def test_a_hosted_request_still_goes_to_its_own_provider_when_busy(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setattr(backend_order, "local_ready", _busy)
    entry = await _job(tmp_path, "wan-t2v", "job-h")
    assert entry["served_provider"] == "wan-t2v"
    assert len(hosted.calls) == 1
    # The caller reserved the provider it asked for: no extra spend.
    assert _spent() == 0


def test_overflow_hosted_restores_the_old_spill(tmp_path, monkeypatch):
    order = json.loads(backend_order.DEFAULT_PATH.read_text())
    order["local"]["overflow"] = "hosted"
    path = tmp_path / "order.json"
    path.write_text(json.dumps(order))
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", str(path))
    assert backend_order.config()["local"]["overflow"] == "hosted"


@pytest.mark.parametrize("overflow", ["sometimes", [], {}])
def test_unknown_overflow_fails_closed(tmp_path, monkeypatch, overflow):
    order = json.loads(backend_order.DEFAULT_PATH.read_text())
    order["local"]["overflow"] = overflow
    path = tmp_path / "order.json"
    path.write_text(json.dumps(order))
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", str(path))
    assert backend_order.config() is None


# --- one request can refuse the paid twin even when paid_fallback is on ------

async def test_local_only_request_is_served_by_its_local_engine(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setattr(backend_order, "local_ready", _ready)
    local = _Recorder("http://comfy.test/view?filename=wan.mp4")
    monkeypatch.setattr(comfyui, "generate", local)
    entry = await _job(tmp_path, "local-wan-t2v", "job-lo-ok", local_only=True)
    assert entry["status"] == "done", entry.get("error")
    assert hosted.calls == []
    assert _spent() == 0
    assert len(local.calls) == 1
    assert "local_only" not in local.calls[0]


async def test_local_only_request_does_not_fall_back_when_the_studio_is_down(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())
    entry = await _job(tmp_path, "local-wan-t2v", "job-lo-down", local_only=True)
    assert entry["status"] == "error"
    assert hosted.calls == []
    assert _spent() == 0


async def test_local_only_request_does_not_retry_a_failed_render_on_replicate(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    monkeypatch.setattr(backend_order, "local_ready", _ready)
    monkeypatch.setattr(comfyui, "generate", _Recorder(errors=[RuntimeError("ComfyUI render failed")]))
    entry = await _job(tmp_path, "local-wan-t2v", "job-lo-fail", local_only=True)
    assert entry["status"] == "error"
    assert "ComfyUI render failed" in entry["error"]
    assert hosted.calls == []
    assert _spent() == 0


async def test_local_only_request_does_not_resume_a_paid_prediction(monkeypatch, tmp_path, hosted):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    local = _Recorder("http://comfy.test/view?filename=wan.mp4")
    monkeypatch.setattr(comfyui, "generate", local)

    class Checkpoint:
        record = {"state": "submitted", "predictionId": "abc",
                  "model": PROVIDERS["wan-t2v"]["models"][0]}

    entry = await _job(
        tmp_path, "local-wan-t2v", "job-lo-resume",
        entry_extra={"_prediction_checkpoint": Checkpoint()}, local_only=True)
    assert entry["status"] == "done", entry.get("error")
    assert hosted.calls == []
    assert len(local.calls) == 1
    assert _spent() == 0


# --- Studio only: a chain with a local engine never reaches Replicate -----------

def _studio_only(tmp_path, monkeypatch):
    order = json.loads(backend_order.DEFAULT_PATH.read_text())
    order["local"]["paid_fallback"] = False
    path = tmp_path / "studio-only.json"
    path.write_text(json.dumps(order))
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", str(path))


async def test_studio_only_down_studio_fails_the_job_instead_of_paying(monkeypatch, tmp_path, hosted):
    _studio_only(tmp_path, monkeypatch)
    monkeypatch.setitem(base.API_KEYS, "comfyui", _unreachable_url())
    entry = await _job(tmp_path, "local-wan-t2v", "job-so-down")
    assert entry["status"] == "error"
    assert hosted.calls == []
    assert _spent() == 0


async def test_studio_only_serves_a_hosted_request_locally_even_when_busy(monkeypatch, tmp_path, hosted):
    _studio_only(tmp_path, monkeypatch)
    monkeypatch.setattr(backend_order, "local_ready", _busy)
    local = _Recorder("http://comfy.test/view?filename=wan.mp4")
    monkeypatch.setattr(comfyui, "generate", local)
    entry = await _job(tmp_path, "wan-t2v", "job-so-busy")
    assert entry["status"] == "done", entry.get("error")
    assert entry["served_provider"] == "local-wan-t2v"
    assert entry["billing"] == "local"
    assert local.calls[0]["cost_usd"] == 0.0
    assert "local_claim_timeout" not in local.calls[0]
    assert hosted.calls == []


async def test_studio_only_failed_local_render_is_not_retried_on_replicate(monkeypatch, tmp_path, hosted):
    _studio_only(tmp_path, monkeypatch)
    monkeypatch.setattr(backend_order, "local_ready", _ready)
    monkeypatch.setattr(comfyui, "generate", _Recorder(errors=[RuntimeError("ComfyUI render failed")]))
    entry = await _job(tmp_path, "wan-t2v", "job-so-fail")
    assert entry["status"] == "error"
    assert hosted.calls == []


async def test_studio_only_leaves_providers_without_a_local_twin_alone(monkeypatch, tmp_path, hosted):
    _studio_only(tmp_path, monkeypatch)
    await _job(tmp_path, "hailuo", "job-so-hailuo")
    # The hosted provider is still called as asked (the fake clip then fails
    # the landscape crop, which is not what this test is about).
    assert len(hosted.calls) == 1


def test_shipped_order_keeps_the_paid_fallback_on(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", "on")
    assert backend_order.config()["local"]["paid_fallback"] is True


def test_paid_fallback_must_be_a_boolean(tmp_path, monkeypatch):
    order = json.loads(backend_order.DEFAULT_PATH.read_text())
    order["local"]["paid_fallback"] = "no"
    path = tmp_path / "order.json"
    path.write_text(json.dumps(order))
    monkeypatch.setenv("CONTENT_LAB_BACKEND_ORDER", str(path))
    assert backend_order.config() is None
