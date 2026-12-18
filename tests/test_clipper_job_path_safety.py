"""Job management keeps current and legacy jobs within their clip directory."""

import importlib.util
import json
import threading
from pathlib import Path
from urllib.parse import quote
from zipfile import ZipFile

import httpx
import pytest

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from routers import clipper
from services.fsutil import is_within


def _client(monkeypatch, clipper_dir):
    app = FastAPI()
    app.include_router(clipper.router, prefix="/api/clipper")
    monkeypatch.setattr(clipper, "_get_clipper_dir", lambda project: clipper_dir)
    return TestClient(app)


def test_encoded_dotdot_ids_are_rejected_without_deletion(monkeypatch, tmp_path):
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    project_sentinel = clipper_dir.parent / "keep.txt"
    project_sentinel.write_text("keep")
    removed = []
    monkeypatch.setattr(clipper, "safe_rmtree", lambda path: removed.append(path) or True)
    client = _client(monkeypatch, clipper_dir)

    for encoded in ("%2E%2E", "%2e%2e"):
        response = client.delete(f"/api/clipper/jobs/{encoded}")
        assert response.status_code == 400, response.text
        assert project_sentinel.read_text() == "keep"
        assert removed == []


def test_symlinked_job_directory_is_refused(monkeypatch, tmp_path):
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    target = tmp_path / "outside"
    target.mkdir()
    (target / "keep.txt").write_text("keep")
    job_id = "clip-project-09291234-abcd"
    (clipper_dir / job_id).symlink_to(target, target_is_directory=True)
    removed = []
    monkeypatch.setattr(clipper, "safe_rmtree", lambda path: removed.append(path) or True)
    client = _client(monkeypatch, clipper_dir)

    response = client.delete(f"/api/clipper/jobs/{job_id}")
    assert response.status_code == 400, response.text
    assert (target / "keep.txt").read_text() == "keep"
    assert removed == []


@pytest.mark.parametrize("job_id", [
    "clip-project-09291234-abcd",
    "0123456789ab",
    "0123456789abcdef0123456789abcdef",
    "01234567-89ab-cdef-0123-456789abcdef",
    "foo..bar",
    "older job .. saved",
])
def test_legacy_direct_child_can_be_renamed_downloaded_and_deleted(monkeypatch, tmp_path, job_id):
    clipper_dir = tmp_path / "project" / "clips"
    job_dir = clipper_dir / job_id
    job_dir.mkdir(parents=True)
    (job_dir / "clip_000.mp4").write_bytes(b"legacy clip")
    monkeypatch.setattr(clipper.r2, "is_configured", lambda: False)
    client = _client(monkeypatch, clipper_dir)
    route = f"/api/clipper/jobs/{quote(job_id, safe='')}"

    renamed = client.patch(f"{route}/rename", json={"label": "Saved clip"})
    assert renamed.status_code == 200, renamed.text
    assert json.loads((job_dir / "job_meta.json").read_text()) == {"label": "Saved clip"}

    downloaded = client.get(f"{route}/download-all")
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.headers["content-type"] == "application/zip"
    with ZipFile(job_dir / "clips.zip") as archive:
        assert archive.namelist() == ["clip_000.mp4"]
        assert archive.read("clip_000.mp4") == b"legacy clip"

    deleted = client.delete(route)
    assert deleted.status_code == 200, deleted.text
    assert not job_dir.exists()


@pytest.mark.parametrize("operation", ["rename", "download"])
@pytest.mark.parametrize("job_id", ["%2E%2E", "linked-job"])
def test_rename_and_download_reject_traversal_and_symlink_jobs(monkeypatch, tmp_path, operation, job_id):
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "clip_000.mp4").write_bytes(b"private clip")
    (clipper_dir / "linked-job").symlink_to(outside, target_is_directory=True)
    client = _client(monkeypatch, clipper_dir)
    route = f"/api/clipper/jobs/{job_id}"

    response = (client.patch(f"{route}/rename", json={"label": "Forbidden"})
                if operation == "rename" else client.get(f"{route}/download-all"))

    assert response.status_code == 400, response.text
    assert not (outside / "job_meta.json").exists()
    assert not (outside / "clips.zip").exists()
    assert (outside / "clip_000.mp4").read_bytes() == b"private clip"


@pytest.mark.parametrize("error", [OSError("unavailable"), ValueError("invalid path"), RuntimeError("symlink loop")])
def test_path_resolution_errors_return_400(monkeypatch, tmp_path, error):
    def fail_resolution(self, *args, **kwargs):
        raise error

    monkeypatch.setattr(clipper.Path, "resolve", fail_resolution)
    with pytest.raises(HTTPException) as raised:
        clipper._clip_job_path(tmp_path, "job")
    assert raised.value.status_code == 400


def test_null_byte_job_id_returns_400(tmp_path):
    with pytest.raises(HTTPException) as raised:
        clipper._clip_job_path(tmp_path, "job\x00suffix")
    assert raised.value.status_code == 400


def test_missing_job_stays_404_for_every_management_route(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    route = "/api/clipper/jobs/missing"
    assert client.delete(route).status_code == 404
    assert client.patch(f"{route}/rename", json={"label": "Missing"}).status_code == 404
    assert client.get(f"{route}/download-all").status_code == 404


def _upload(client, route, job_id, content):
    if route == "upload-stream":
        return client.post("/api/clipper/upload-stream", params={"job_id": job_id}, content=content)
    return client.post("/api/clipper/upload", data={"job_id": job_id},
                       files={"file": ("video.mp4", content, "video/mp4")})


@pytest.mark.parametrize("route", ["upload", "upload-stream"])
@pytest.mark.parametrize("job_id", ["..", "../outside", "..\\outside", "linked-job", "job\x00suffix"])
def test_upload_cannot_write_through_traversal_or_job_symlink(monkeypatch, tmp_path, route, job_id):
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    private_source = outside / "source.mp4"
    private_source.write_bytes(b"keep outside")
    (clipper_dir / "linked-job").symlink_to(outside, target_is_directory=True)
    client = _client(monkeypatch, clipper_dir)

    response = _upload(client, route, job_id, b"overwrite")

    assert response.status_code == 400, response.text
    assert private_source.read_bytes() == b"keep outside"
    assert not (clipper_dir.parent / "source.mp4").exists()
    assert sorted(child.name for child in clipper_dir.iterdir()) == ["linked-job"]


@pytest.mark.parametrize("route", ["upload", "upload-stream"])
@pytest.mark.parametrize("job_id", ["foo..bar", "0123456789ab", "clip-project-09291234-abcd", ""])
def test_upload_accepts_legacy_ids_and_retries_same_job(monkeypatch, tmp_path, route, job_id):
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    client = _client(monkeypatch, clipper_dir)

    first = _upload(client, route, job_id, b"first upload")
    assert first.status_code == 200, first.text
    actual_id = first.json()["job_id"]
    if job_id:
        assert actual_id == job_id
    source = clipper_dir / actual_id / "source.mp4"
    assert source.read_bytes() == b"first upload"

    retry = _upload(client, route, actual_id, b"retry upload")
    assert retry.status_code == 200, retry.text
    assert retry.json()["job_id"] == actual_id
    assert source.read_bytes() == b"retry upload"
    assert list(clipper_dir.iterdir()) == [source.parent]


def test_real_minted_job_directory_is_deleted(monkeypatch, tmp_path):
    clipper_dir = tmp_path / "project" / "clips"
    job_id = "clip-project-09291234-abcd"
    job_dir = clipper_dir / job_id
    job_dir.mkdir(parents=True)
    (job_dir / "clip_000.mp4").write_bytes(b"clip")
    client = _client(monkeypatch, clipper_dir)

    response = client.delete(f"/api/clipper/jobs/{job_id}")
    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": True, "job_id": job_id}
    assert not job_dir.exists()


def test_legacy_uuid_job_directory_is_deleted(monkeypatch, tmp_path):
    clipper_dir = tmp_path / "project" / "clips"
    job_id = "0123456789ab"
    job_dir = clipper_dir / job_id
    job_dir.mkdir(parents=True)
    client = _client(monkeypatch, clipper_dir)

    response = client.delete(f"/api/clipper/jobs/{job_id}")
    assert response.status_code == 200, response.text
    assert not job_dir.exists()


def test_path_components_are_rejected(monkeypatch, tmp_path):
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    removed = []
    monkeypatch.setattr(clipper, "safe_rmtree", lambda path: removed.append(path) or True)
    client = _client(monkeypatch, clipper_dir)

    for job_id in ("..", "../outside", "..\\outside"):
        # Encoded slashes can reach the route as path components depending on
        # the ASGI client, so exercise the shared guard directly as well.
        try:
            clipper._clip_job_path(clipper_dir, job_id)
        except HTTPException as exc:
            assert exc.status_code == 400
        else:
            raise AssertionError(f"accepted unsafe job ID {job_id!r}")
    assert (outside / "keep.txt").read_text() == "keep"
    assert removed == []


# ── Caller-supplied source paths are confined to the project's clips/ ──
#
# trim-batch, process-batch and the socket pipeline all take a source video
# path from the request. Unconfined, any volume file (reserved service-state
# directories, another project's media) could be clipped into the publicly
# served `/projects/.../clips/` tree and mirrored to R2.

def _recording_ffmpeg(monkeypatch):
    calls = []

    async def fake_info(path):
        calls.append(("info", str(path)))
        return {"duration": 10.0, "width": 1080, "height": 1920}

    async def fake_clip(source, output, start, duration, width, height):
        calls.append(("clip", str(source), str(output)))
        Path(output).write_bytes(b"clip")
        return True

    monkeypatch.setattr(clipper, "_get_video_info", fake_info)
    monkeypatch.setattr(clipper, "_clip_segment", fake_clip)
    return calls


def _private_source(tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    source = private / "source.mp4"
    source.write_bytes(b"private bytes")
    return source


def _unsafe_sources(clipper_dir, private_source):
    """Paths that must never be read: outside, traversal, and a symlink out."""
    link = clipper_dir / "_staging_0123456789ab"
    link.mkdir(parents=True, exist_ok=True)
    (link / "escape.mp4").symlink_to(private_source)
    return [
        str(private_source),
        "../private/source.mp4",
        f"{clipper_dir}/../../private/source.mp4",
        str(link / "escape.mp4"),
        str(clipper_dir),
    ]


@pytest.mark.parametrize("source_index", range(5))
def test_trim_batch_refuses_source_outside_clips(monkeypatch, tmp_path, source_index):
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    private_source = _private_source(tmp_path)
    bad = _unsafe_sources(clipper_dir, private_source)[source_index]
    calls = _recording_ffmpeg(monkeypatch)
    client = _client(monkeypatch, clipper_dir)

    response = client.post("/api/clipper/trim-batch", json={
        "project": "project",
        "batch_id": "0123456789ab",
        "trims": [{"path": bad, "start": 0.0, "end": 3.0}],
    })

    assert response.status_code == 400, response.text
    assert calls == []
    assert private_source.read_bytes() == b"private bytes"
    assert [child.name for child in clipper_dir.iterdir()] == ["_staging_0123456789ab"]
    assert not list((clipper_dir.parent).glob("clip_*.mp4"))


@pytest.mark.parametrize("source_index", range(5))
def test_process_batch_refuses_source_outside_clips(monkeypatch, tmp_path, source_index):
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    private_source = _private_source(tmp_path)
    bad = _unsafe_sources(clipper_dir, private_source)[source_index]
    calls = _recording_ffmpeg(monkeypatch)
    started = []
    monkeypatch.setattr(clipper.r2, "is_configured", lambda: False)

    async def fake_batch(*args, **kwargs):
        started.append(args)

    monkeypatch.setattr(clipper, "_run_batch_job", fake_batch)
    client = _client(monkeypatch, clipper_dir)

    response = client.post("/api/clipper/process-batch", json={
        "project": "project",
        "batch_id": "0123456789ab",
        "clip_length": 3,
        "sources": [{"path": bad, "trim_start": 0.0, "trim_end": 6.0}],
    })

    assert response.status_code == 400, response.text
    assert calls == []
    assert started == []
    assert private_source.read_bytes() == b"private bytes"
    assert [child.name for child in clipper_dir.iterdir()] == ["_staging_0123456789ab"]


def test_process_batch_accepts_staged_source_inside_clips(monkeypatch, tmp_path):
    clipper_dir = tmp_path / "project" / "clips"
    staged = clipper_dir / "_staging_0123456789ab"
    staged.mkdir(parents=True)
    (staged / "source.mp4").write_bytes(b"staged bytes")
    calls = _recording_ffmpeg(monkeypatch)
    started = []

    async def fake_batch(job_id, project, batch_id, clip_length, sources):
        started.append(job_id)

    monkeypatch.setattr(clipper, "_run_batch_job", fake_batch)
    client = _client(monkeypatch, clipper_dir)

    response = client.post("/api/clipper/process-batch", json={
        "project": "project",
        "batch_id": "0123456789ab",
        "clip_length": 3,
        "sources": [{"path": str(staged / "source.mp4"), "trim_start": 0.0, "trim_end": 6.0}],
    })

    assert response.status_code == 200, response.text
    assert response.json()["total_clips"] == 2
    assert calls == []
    assert len(started) == 1


def test_trim_batch_accepts_staged_source_inside_clips(monkeypatch, tmp_path):
    clipper_dir = tmp_path / "project" / "clips"
    staged = clipper_dir / "_staging_0123456789ab"
    staged.mkdir(parents=True)
    (staged / "source.mp4").write_bytes(b"staged bytes")
    calls = _recording_ffmpeg(monkeypatch)
    client = _client(monkeypatch, clipper_dir)

    response = client.post("/api/clipper/trim-batch", json={
        "project": "project",
        "batch_id": "0123456789ab",
        "trims": [{"path": str(staged / "source.mp4"), "start": 0.0, "end": 3.0}],
    })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok_count"] == 1
    assert [call[0] for call in calls] == ["info", "clip"]
    assert calls[1][1] == str((staged / "source.mp4").resolve())
    assert (clipper_dir / body["job_id"] / "clip_001.mp4").exists()
    assert not staged.exists()


def _ws_pipeline_recorder(monkeypatch):
    """Record pipeline scheduling without running ffmpeg, and wake the test."""
    recorded = []
    woke = threading.Event()

    async def fake_local(*args, **kwargs):
        recorded.append(args)
        woke.set()

    async def fake_remote(*args, **kwargs):
        recorded.append(args)
        woke.set()

    monkeypatch.setattr(clipper, "_run_pipeline_local", fake_local)
    monkeypatch.setattr(clipper, "_run_pipeline", fake_remote)
    return recorded, woke


def test_ws_refuses_source_outside_clips(monkeypatch, tmp_path):
    clipper_dir = tmp_path / "project" / "clips"
    staged = clipper_dir / "clip-project-09291234-abcd"
    staged.mkdir(parents=True)
    (staged / "source.mp4").write_bytes(b"staged bytes")
    private_source = _private_source(tmp_path)
    (staged / "escape.mp4").symlink_to(private_source)
    recorded, _woke = _ws_pipeline_recorder(monkeypatch)
    client = _client(monkeypatch, clipper_dir)

    for bad in (str(private_source), str(staged / "escape.mp4"), "../private/source.mp4"):
        with client.websocket_connect("/api/clipper/ws/clip-project-09291234-abcd") as ws:
            ws.send_text(json.dumps({
                "action": "start_local",
                "source_path": bad,
                "project": "project",
            }))
            message = json.loads(ws.receive_text())
        assert message["event"] == "error", message

    assert recorded == []
    assert private_source.read_bytes() == b"private bytes"
    assert not list(clipper_dir.parent.glob("clip_*.mp4"))


@pytest.mark.parametrize("job_id", ["%2E%2E", "linked-job", "..%2Foutside"])
def test_ws_refuses_traversal_and_symlink_job_ids(monkeypatch, tmp_path, job_id):
    clipper_dir = tmp_path / "project" / "clips"
    staged = clipper_dir / "_staging_0123456789ab"
    staged.mkdir(parents=True)
    (staged / "source.mp4").write_bytes(b"staged bytes")
    outside = tmp_path / "outside"
    outside.mkdir()
    (clipper_dir / "linked-job").symlink_to(outside, target_is_directory=True)
    recorded, _woke = _ws_pipeline_recorder(monkeypatch)
    client = _client(monkeypatch, clipper_dir)

    message = None
    try:
        with client.websocket_connect(f"/api/clipper/ws/{job_id}") as ws:
            ws.send_text(json.dumps({
                "action": "start_local",
                "source_path": str(staged / "source.mp4"),
                "project": "project",
            }))
            message = json.loads(ws.receive_text())
    except WebSocketDisconnect:
        # A job ID carrying a path separator never matches the socket route at
        # all, which refuses it just as firmly as the in-handler check.
        message = None

    assert message is None or message["event"] == "error", message
    assert recorded == []
    assert list(outside.iterdir()) == []
    assert not list(clipper_dir.parent.glob("clip_*.mp4"))
    assert sorted(child.name for child in clipper_dir.iterdir()) == ["_staging_0123456789ab", "linked-job"]


def test_ws_runs_pipeline_for_confined_source_and_job_id(monkeypatch, tmp_path):
    clipper_dir = tmp_path / "project" / "clips"
    job_id = "clip-project-09291234-abcd"
    job_dir = clipper_dir / job_id
    job_dir.mkdir(parents=True)
    (job_dir / "source.mp4").write_bytes(b"staged bytes")
    recorded, woke = _ws_pipeline_recorder(monkeypatch)
    client = _client(monkeypatch, clipper_dir)

    with client.websocket_connect(f"/api/clipper/ws/{job_id}") as ws:
        ws.send_text(json.dumps({
            "action": "start_local",
            "source_path": str(job_dir / "source.mp4"),
            "project": "project",
        }))
        assert woke.wait(5), "pipeline was not scheduled"

    assert len(recorded) == 1
    assert recorded[0][0] == job_id
    assert Path(recorded[0][1]) == (job_dir / "source.mp4").resolve()


@pytest.mark.parametrize(
    "bounds",
    [
        {"clip_min": 0, "clip_max": 0},
        {"clip_min": 8, "clip_max": 0.0001},
        {"clip_min": -1, "clip_max": 5},
        {"clip_min": 5, "clip_max": 3},
        {"clip_min": "nan", "clip_max": 15},
        {"clip_min": 8, "clip_max": "inf"},
    ],
)
@pytest.mark.parametrize("action", ["start", "start_local"])
def test_ws_rejects_invalid_clip_bounds_with_error_event(monkeypatch, tmp_path, action, bounds):
    clipper_dir = tmp_path / "project" / "clips"
    job_id = "clip-project-09291234-abcd"
    job_dir = clipper_dir / job_id
    job_dir.mkdir(parents=True)
    (job_dir / "source.mp4").write_bytes(b"staged bytes")
    recorded, _woke = _ws_pipeline_recorder(monkeypatch)
    client = _client(monkeypatch, clipper_dir)

    message = {"action": action, "project": "project", **bounds}
    if action == "start":
        # A global IP literal: the public-host check must not need DNS under the
        # offline guard. The bounds, not the URL, are what this test exercises.
        message["video_url"] = "https://93.184.216.34/video.mp4"
    else:
        message["source_path"] = str(job_dir / "source.mp4")
    with client.websocket_connect(f"/api/clipper/ws/{job_id}") as ws:
        ws.send_text(json.dumps(message))
        reply = json.loads(ws.receive_text())

    assert reply["event"] == "error", reply
    assert recorded == []


@pytest.mark.parametrize("clip_length", ["nan", "inf", "-inf", "abc", 0.5])
def test_process_batch_rejects_non_finite_or_small_clip_length(monkeypatch, tmp_path, clip_length):
    clipper_dir = tmp_path / "project" / "clips"
    client = _client(monkeypatch, clipper_dir)

    response = client.post("/api/clipper/process-batch", json={
        "project": "project",
        "clip_length": clip_length,
        "sources": ["x.mp4"],
    })

    assert response.status_code == 400


# ── Caller contract tests (send_to_lab.py and Clipper staging flows) ──

def _load_send_to_lab():
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "send_to_lab_contract_test", root / "tools/blockout/send_to_lab.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _stub_staging_media(monkeypatch):
    async def fake_faststart(_path):
        return None

    async def fake_thumb(_src, _dst):
        return True

    monkeypatch.setattr(clipper, "_faststart", fake_faststart)
    monkeypatch.setattr(clipper, "_generate_thumbnail", fake_thumb)


def test_send_to_lab_sends_only_confined_staged_paths_to_trim_batch(monkeypatch, tmp_path):
    """send_to_lab.py stages via upload-batch and sends only clips/ paths to trim-batch."""
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    library_dir = tmp_path / "library" / "pov"
    library_dir.mkdir(parents=True)
    local_clips = [library_dir / "clip01.mp4", library_dir / "clip02.mp4"]
    for idx, clip_file in enumerate(local_clips):
        clip_file.write_bytes(f"mp4-bytes-{idx}".encode())

    calls = _recording_ffmpeg(monkeypatch)
    _stub_staging_media(monkeypatch)
    mod = _load_send_to_lab()
    monkeypatch.setattr(mod, "duration", lambda _p: 5.0)

    raw_client = _client(monkeypatch, clipper_dir)
    sent_trim_payloads = []

    class RecordingClient:
        def post(self, path, **kwargs):
            if path == "/api/clipper/trim-batch":
                sent_trim_payloads.append(kwargs["json"])
            return raw_client.post(path, **kwargs)

    recorded_batches = []
    rows = mod.send(
        RecordingClient(),
        "http://lab.test",
        "project",
        local_clips,
        on_batch=recorded_batches.append,
    )

    assert len(sent_trim_payloads) == 1
    trims = sent_trim_payloads[0]["trims"]
    assert len(trims) == 2
    local_resolved = {p.resolve() for p in local_clips}
    for trim in trims:
        sent_path = Path(trim["path"])
        assert is_within(sent_path, clipper_dir), f"sent path escaped clips/: {sent_path}"
        assert sent_path.resolve() not in local_resolved
    assert len(rows) == 2
    assert all(row["ok"] for row in rows)
    assert len(recorded_batches) == 1
    assert len(recorded_batches[0]) == 2
    assert [c[0] for c in calls].count("clip") == 2
    assert not list(clipper_dir.glob("_staging_*"))


def test_send_to_lab_aborts_on_trim_batch_400_without_recording_ledger(monkeypatch, tmp_path):
    """If upload-batch returns a path outside clips/, real trim-batch returns 400 and send_to_lab aborts."""
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    private_source = _private_source(tmp_path)
    library_dir = tmp_path / "library" / "pov"
    library_dir.mkdir(parents=True)
    local_clip = library_dir / "clip01.mp4"
    local_clip.write_bytes(b"mp4-bytes-0")

    calls = _recording_ffmpeg(monkeypatch)
    mod = _load_send_to_lab()
    monkeypatch.setattr(mod, "duration", lambda _p: 5.0)

    raw_client = _client(monkeypatch, clipper_dir)

    class EscapingUploadClient:
        def post(self, path, **kwargs):
            if path == "/api/clipper/upload-batch":
                return httpx.Response(
                    200,
                    json={
                        "batch_id": "0123456789ab",
                        "files": [{"path": str(private_source)}],
                        "errors": [],
                    },
                    request=httpx.Request("POST", "http://lab.test/api/clipper/upload-batch"),
                )
            return raw_client.post(path, **kwargs)

    recorded_batches = []
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        mod.send(
            EscapingUploadClient(),
            "http://lab.test",
            "project",
            [local_clip],
            on_batch=recorded_batches.append,
        )

    assert exc_info.value.response.status_code == 400
    assert recorded_batches == []
    assert calls == []
    assert list(clipper_dir.iterdir()) == []


def test_stage_streamed_path_passes_process_batch_confinement(monkeypatch, tmp_path):
    """Clipper UI legacy upload stages under clips/ and its returned path passes process-batch."""
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    _recording_ffmpeg(monkeypatch)
    _stub_staging_media(monkeypatch)
    started = []

    async def fake_batch(job_id, project, batch_id, clip_length, sources):
        started.append((job_id, sources))

    monkeypatch.setattr(clipper, "_run_batch_job", fake_batch)
    client = _client(monkeypatch, clipper_dir)

    stage_resp = client.post(
        "/api/clipper/stage-streamed",
        params={"project": "project", "filename": "clip.mp4", "index": "0"},
        content=b"streamed-mp4-bytes",
    )
    assert stage_resp.status_code == 200, stage_resp.text
    staged = stage_resp.json()
    staged_path = Path(staged["file"]["path"])
    assert is_within(staged_path, clipper_dir)

    proc_resp = client.post("/api/clipper/process-batch", json={
        "project": "project",
        "batch_id": staged["batch_id"],
        "clip_length": 5,
        "sources": [{
            "path": staged["file"]["path"],
            "trim_start": 0.0,
            "trim_end": 10.0,
            "original_name": "clip.mp4",
        }],
    })
    assert proc_resp.status_code == 200, proc_resp.text
    assert len(started) == 1

