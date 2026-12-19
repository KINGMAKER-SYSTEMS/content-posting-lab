import asyncio
import os
import pathlib
import threading

import pytest
from httpx import ASGITransport, AsyncClient
from app import app
from project_manager import get_project_recreate_dir
import routers.recreate as recreate_router
from routers.recreate import _PROMPT_GEN_SYSTEM

# A minimal valid PNG data URI for the happy-path / format-validation tests.
_PNG_DATA_URI = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class _FakeMessage:
    def __init__(self, content):
        self.content = content


class _FakeChoice:
    def __init__(self, content):
        self.message = _FakeMessage(content)


class _FakeUsage:
    total_tokens = 42


class _FakeResp:
    def __init__(self, content):
        self.choices = [_FakeChoice(content)]
        self.usage = _FakeUsage()


class _FakeCompletions:
    def __init__(self, content, raises):
        self._content = content
        self._raises = raises

    async def create(self, **kwargs):
        if self._raises is not None:
            raise self._raises
        return _FakeResp(self._content)


class _FakeOpenAI:
    """Stand-in for AsyncOpenAI exposing only .chat.completions.create."""

    def __init__(self, content="  a man walks toward the camera  ", raises=None):
        completions = _FakeCompletions(content, raises)
        self.chat = type("_Chat", (), {"completions": completions})()


@pytest.mark.anyio
async def test_list_recreate_jobs_empty():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/recreate/jobs", params={"project": "quick-test"})
        assert r.status_code == 200
        data = r.json()
        assert data["jobs"] == []


@pytest.mark.anyio
async def test_list_jobs_includes_incomplete_jobs():
    """A job that failed at the frame-cleaning stage has original frames but no
    _clean frames. It must still be listed (status='incomplete') so the user can
    see the failure and delete/retry it — otherwise it's silent data loss."""
    recreate_dir = get_project_recreate_dir("quick-test")

    complete = recreate_dir / "complete-job"
    complete.mkdir(parents=True)
    (complete / "first_frame_original.jpg").write_bytes(b"orig")
    (complete / "first_frame_clean.png").write_bytes(b"clean")
    (complete / "last_frame_clean.png").write_bytes(b"clean")

    partial = recreate_dir / "partial-job"
    partial.mkdir(parents=True)
    (partial / "first_frame_original.jpg").write_bytes(b"orig")
    (partial / "first_frame_clean.png").write_bytes(b"clean")

    incomplete = recreate_dir / "incomplete-job"
    incomplete.mkdir(parents=True)
    (incomplete / "first_frame_original.jpg").write_bytes(b"orig")  # no _clean

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/recreate/jobs", params={"project": "quick-test"})
    assert r.status_code == 200
    by_id = {j["job_id"]: j for j in r.json()["jobs"]}

    assert "incomplete-job" in by_id, "failed job must be visible, not silently dropped"
    assert by_id["incomplete-job"]["status"] == "incomplete"
    assert by_id["incomplete-job"]["first_clean"] is None
    assert by_id["partial-job"]["status"] == "incomplete"
    assert by_id["partial-job"]["first_clean"] is not None
    assert by_id["partial-job"]["last_clean"] is None
    assert by_id["complete-job"]["status"] == "complete"


@pytest.mark.anyio
async def test_delete_nonexistent_job_returns_404():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.delete("/api/recreate/jobs/fake-id", params={"project": "quick-test"})
        assert r.status_code == 404


@pytest.mark.anyio
async def test_delete_existing_job_removes_dir():
    job_dir = get_project_recreate_dir("quick-test") / "real-job"
    job_dir.mkdir(parents=True)
    (job_dir / "clip.mp4").write_bytes(b"x")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.delete("/api/recreate/jobs/real-job", params={"project": "quick-test"})
        assert r.status_code == 200
        assert r.json()["deleted"] is True
    assert not job_dir.exists()


@pytest.mark.anyio
async def test_delete_job_reports_rmtree_failure(monkeypatch):
    """A failed deletion must not claim the receipt and job are gone."""
    import services.fsutil as fsutil

    job_dir = get_project_recreate_dir("quick-test") / "locked-job"
    job_dir.mkdir(parents=True)

    def boom(path, ignore_errors=False, **kwargs):
        raise PermissionError("dir is locked")

    monkeypatch.setattr(fsutil.shutil, "rmtree", boom)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.delete("/api/recreate/jobs/locked-job", params={"project": "quick-test"})
    assert r.status_code == 500
    assert job_dir.exists()


def test_recreate_prompt_system_stays_minimal():
    system = _PROMPT_GEN_SYSTEM.lower()
    assert "one plain" in system
    assert "under 30 words" in system
    assert "style stacks" in system
    assert "2-4 sentence" not in system


# ── /generate-prompt error paths + happy path ─────────────────────────


@pytest.mark.anyio
async def test_generate_prompt_happy_path(monkeypatch):
    """Valid frames + working OpenAI client → 200 with stripped prompt text.
    The OpenAI client is patched so no real API call (or key) is needed."""
    monkeypatch.setattr(
        recreate_router, "_get_openai",
        lambda: _FakeOpenAI(content="  a man walks toward the camera  "),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/api/recreate/generate-prompt",
            json={"first_frame": _PNG_DATA_URI, "last_frame": _PNG_DATA_URI},
        )
    assert r.status_code == 200
    # Response is whitespace-stripped per the route's .strip().
    assert r.json()["prompt"] == "a man walks toward the camera"


@pytest.mark.anyio
async def test_generate_prompt_empty_frame_returns_400(monkeypatch):
    """Empty first_frame trips the explicit emptiness guard before any
    OpenAI work. Patch _get_openai so a misfire would be obvious (it isn't called)."""
    monkeypatch.setattr(
        recreate_router, "_get_openai",
        lambda: (_ for _ in ()).throw(AssertionError("OpenAI should not be reached")),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/api/recreate/generate-prompt",
            json={"first_frame": "", "last_frame": _PNG_DATA_URI},
        )
    assert r.status_code == 400
    assert "required" in r.json()["detail"].lower()


@pytest.mark.anyio
async def test_generate_prompt_non_data_uri_returns_400(monkeypatch):
    """A frame that isn't a data:image/... URI is rejected with 400 before
    any OpenAI call."""
    monkeypatch.setattr(
        recreate_router, "_get_openai",
        lambda: (_ for _ in ()).throw(AssertionError("OpenAI should not be reached")),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/api/recreate/generate-prompt",
            json={"first_frame": _PNG_DATA_URI, "last_frame": "https://example.com/x.png"},
        )
    assert r.status_code == 400
    assert "data:image" in r.json()["detail"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "bad_mime",
    [
        "data:text/plain;base64,aGVsbG8=",
        "data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=",
        "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
    ],
)
async def test_generate_prompt_rejects_non_image_mime_returns_400(monkeypatch, bad_mime):
    """Only png/jpeg/webp data URIs are accepted, before any OpenAI call."""
    monkeypatch.setattr(
        recreate_router, "_get_openai",
        lambda: (_ for _ in ()).throw(AssertionError("OpenAI should not be reached")),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/api/recreate/generate-prompt",
            json={"first_frame": bad_mime, "last_frame": _PNG_DATA_URI},
        )
    assert r.status_code == 400
    assert "data:image" in r.json()["detail"]


@pytest.mark.anyio
async def test_generate_prompt_invalid_base64_returns_400(monkeypatch):
    """A data URI whose payload is not valid base64 is rejected with 400."""
    monkeypatch.setattr(
        recreate_router, "_get_openai",
        lambda: (_ for _ in ()).throw(AssertionError("OpenAI should not be reached")),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/api/recreate/generate-prompt",
            json={
                "first_frame": "data:image/png;base64,not base64!!!",
                "last_frame": _PNG_DATA_URI,
            },
        )
    assert r.status_code == 400
    assert "base64" in r.json()["detail"].lower()


@pytest.mark.anyio
async def test_generate_prompt_oversized_frame_returns_413(monkeypatch):
    """A frame data URI past the cap is refused with 413 before any OpenAI call."""
    monkeypatch.setattr(
        recreate_router, "_get_openai",
        lambda: (_ for _ in ()).throw(AssertionError("OpenAI should not be reached")),
    )

    oversized = "data:image/png;base64," + ("A" * recreate_router._MAX_FRAME_DATA_URI_CHARS)
    assert len(oversized) > recreate_router._MAX_FRAME_DATA_URI_CHARS

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/api/recreate/generate-prompt",
            json={"first_frame": oversized, "last_frame": _PNG_DATA_URI},
        )
    assert r.status_code == 413


@pytest.mark.anyio
async def test_generate_prompt_client_init_failure_returns_500(monkeypatch):
    """If the OpenAI client can't initialize (e.g. missing key), the route
    surfaces a 500 with the RuntimeError message — not an unhandled 502."""
    def _boom():
        raise RuntimeError("OPENAI_API_KEY not set")

    monkeypatch.setattr(recreate_router, "_get_openai", _boom)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/api/recreate/generate-prompt",
            json={"first_frame": _PNG_DATA_URI, "last_frame": _PNG_DATA_URI},
        )
    assert r.status_code == 500
    assert r.json()["detail"] == "OPENAI_API_KEY not set"


@pytest.mark.anyio
async def test_generate_prompt_openai_call_failure_returns_502(monkeypatch):
    """An exception during the OpenAI completion call maps to a 502 with the
    error detail (the status_code-prefixed branch when present)."""
    class _ApiError(Exception):
        status_code = 429

    monkeypatch.setattr(
        recreate_router, "_get_openai",
        lambda: _FakeOpenAI(raises=_ApiError("rate limited")),
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post(
            "/api/recreate/generate-prompt",
            json={"first_frame": _PNG_DATA_URI, "last_frame": _PNG_DATA_URI},
        )
    assert r.status_code == 502
    detail = r.json()["detail"]
    assert "429" in detail
    assert "rate limited" in detail

@pytest.mark.parametrize("encoded", ["%2e%2e", "%252e%252e"])
def test_recreate_delete_rejects_encoded_parent_and_preserves_outside_marker(monkeypatch, tmp_path, encoded):
    from fastapi.testclient import TestClient

    root = tmp_path / "project" / "recreate"
    root.mkdir(parents=True)
    marker = root.parent / "marker.txt"
    marker.write_text("keep")
    monkeypatch.setattr(recreate_router, "get_project_recreate_dir", lambda _: root)
    with TestClient(app) as client:
        response = client.delete(f"/api/recreate/jobs/{encoded}?project=fixture")
    assert response.status_code in (400, 404)
    assert marker.read_text() == "keep"
    assert root.exists()


@pytest.mark.parametrize("encoded", ["%2e%2e", "%252e%252e"])
def test_recreate_websocket_rejects_encoded_parent_without_pipeline(monkeypatch, tmp_path, encoded):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    root = tmp_path / "project" / "recreate"
    root.mkdir(parents=True)
    marker = root.parent / "marker.txt"
    marker.write_text("keep")
    monkeypatch.setattr(recreate_router, "get_project_recreate_dir", lambda _: root)
    starts = []

    async def fake_pipeline(*args):
        starts.append(args)

    monkeypatch.setattr(recreate_router, "_run_pipeline", fake_pipeline)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(f"/api/recreate/ws/{encoded}") as ws:
                ws.send_json({"action": "start", "video_url": "https://example.invalid/video", "project": "fixture"})
                ws.receive_json()
    assert starts == []
    assert marker.read_text() == "keep"
    assert root.exists()

@pytest.mark.anyio
async def test_recreate_inner_rejects_parent_before_any_write(monkeypatch, tmp_path):
    root = tmp_path / "project" / "recreate"
    root.mkdir(parents=True)
    marker = root.parent / "marker.txt"
    marker.write_text("keep")
    monkeypatch.setattr(recreate_router, "get_project_recreate_dir", lambda _: root)
    sent = []

    async def record(*args):
        sent.append(args)

    monkeypatch.setattr(recreate_router, "_send", record)
    await recreate_router._run_pipeline("..", "https://example.invalid/video", "fixture")
    assert sent and sent[0][1] == "error"
    assert marker.read_text() == "keep"
    assert root.exists()


@pytest.mark.anyio
async def test_recreate_rejects_symlinked_job_and_skips_symlinked_assets(monkeypatch, tmp_path):
    root = tmp_path / "project" / "recreate"
    root.mkdir(parents=True)
    outside = tmp_path / "secret"
    outside.mkdir()
    (outside / "first_frame_original.jpg").write_bytes(b"secret")
    (root / "linked-job").symlink_to(outside, target_is_directory=True)
    valid = root / "valid-job"
    valid.mkdir()
    (valid / "first_frame_original.jpg").symlink_to(outside / "first_frame_original.jpg")
    monkeypatch.setattr(recreate_router, "get_project_recreate_dir", lambda _: root)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        listing = await client.get("/api/recreate/jobs?project=fixture")
        deletion = await client.delete("/api/recreate/jobs/linked-job?project=fixture")
    assert listing.status_code == 200
    assert listing.json()["jobs"] == []
    assert deletion.status_code == 400
    assert (outside / "first_frame_original.jpg").read_bytes() == b"secret"


@pytest.mark.anyio
async def test_recreate_valid_uuid_job_still_lists_and_deletes(monkeypatch, tmp_path):
    root = tmp_path / "project" / "recreate"
    root.mkdir(parents=True)
    job_id = "4bd53710-2f72-4ceb-bb7e-e4a6590134e1"
    job = root / job_id
    job.mkdir()
    (job / "first_frame_original.jpg").write_bytes(b"fixture")
    monkeypatch.setattr(recreate_router, "get_project_recreate_dir", lambda _: root)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        listing = await client.get("/api/recreate/jobs?project=fixture")
        deletion = await client.delete(f"/api/recreate/jobs/{job_id}?project=fixture")
    assert listing.status_code == 200
    assert listing.json()["jobs"][0]["job_id"] == job_id
    assert deletion.status_code == 200
    assert not job.exists()


# ── /jobs bounded, newest-first, off-loop scan ─────────────────────────


def _touch_job(root, name: str, when: float) -> None:
    """Create one visible incomplete job with a fixed directory mtime."""
    job = root / name
    job.mkdir()
    (job / "first_frame_original.jpg").write_bytes(b"orig")
    os.utime(job, (when, when))


@pytest.mark.anyio
async def test_list_recreate_jobs_limit_returns_newest_first(monkeypatch, tmp_path):
    """With more visible jobs than ``limit``, the newest ``limit`` by directory
    mtime are returned, oldest first dropped."""
    root = tmp_path / "project" / "recreate"
    root.mkdir(parents=True)
    monkeypatch.setattr(recreate_router, "get_project_recreate_dir", lambda _: root)
    for index in range(6):
        _touch_job(root, f"job-{index}", when=1_000_000.0 + index)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/recreate/jobs?project=fixture&limit=4")
    assert r.status_code == 200
    returned = [job["job_id"] for job in r.json()["jobs"]]
    assert returned == ["job-5", "job-4", "job-3", "job-2"], (
        "limit keeps exactly the newest jobs, newest first"
    )


@pytest.mark.anyio
async def test_list_recreate_jobs_rejects_bad_limit():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/recreate/jobs?project=fixture&limit=0")
        assert r.status_code == 422
        r = await client.get("/api/recreate/jobs?project=fixture&limit=201")
        assert r.status_code == 422


@pytest.mark.anyio
async def test_list_recreate_jobs_scan_runs_off_event_loop(monkeypatch, tmp_path):
    """The file-bound scan runs in a worker thread: the thread that runs the
    scan and the frame reads must differ from the event loop's thread (the
    thread this test coroutine itself is running on)."""
    loop_thread = threading.get_ident()
    seen_threads: list[int] = []

    real_to_thread = asyncio.to_thread

    async def recording_to_thread(func, *args, **kwargs):
        marker_thread: list[int] = []

        def instrumented(*a, **kw):
            # Runs inside the worker thread asyncio.to_thread chose.
            marker_thread.append(threading.get_ident())
            return func(*a, **kw)

        result = await real_to_thread(instrumented, *args, **kwargs)
        if func is recreate_router._scan_recreate_jobs:
            seen_threads.extend(marker_thread)
        return result

    def recording_read_bytes(self):
        seen_threads.append(threading.get_ident())
        return b"orig"

    monkeypatch.setattr(asyncio, "to_thread", recording_to_thread)
    monkeypatch.setattr(pathlib.Path, "read_bytes", recording_read_bytes)

    root = tmp_path / "project" / "recreate"
    root.mkdir(parents=True)
    (root / "job-0").mkdir()
    (root / "job-0" / "first_frame_original.jpg").write_bytes(b"orig")
    monkeypatch.setattr(recreate_router, "get_project_recreate_dir", lambda _: root)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/recreate/jobs?project=fixture")
    assert r.status_code == 200
    assert r.json()["jobs"][0]["job_id"] == "job-0"
    assert seen_threads, "scan or frame read never ran"
    assert all(tid != loop_thread for tid in seen_threads), (
        "file-bound work happened on the event loop thread"
    )
