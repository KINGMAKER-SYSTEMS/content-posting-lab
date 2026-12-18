"""Issue #740: clipper/recreate WS broadcasts must survive a dead socket.

The caption `_broadcast` fix (PR #677) applies to the same `_ws_clients`
list pattern in `routers/clipper.py` and `routers/recreate.py`: iterate
over a copy, guard removal, and route pipeline sends through a safe
wrapper so one disconnected browser cannot abort a running pipeline.
"""

import asyncio

import pytest

from routers import clipper, recreate


class DeadWS:
    """A websocket whose send always raises (browser already gone)."""

    def __init__(self):
        self.sent: list[str] = []

    async def send_text(self, msg: str) -> None:
        self.sent.append(msg)
        raise RuntimeError("socket gone")


@pytest.mark.parametrize("router", [clipper, recreate], ids=["clipper", "recreate"])
def test_send_double_removal_of_dead_socket(router):
    """Two concurrent sends marking the same dead socket must not raise.

    The second `clients.remove(ws)` on an already-removed socket used to
    raise ValueError and abort the caller; both sends must run and the
    dead socket must be removed exactly once.
    """
    job_id = "job-ws-dead"
    dead = DeadWS()
    router._ws_clients[job_id] = [dead]
    try:

        async def both():
            await asyncio.gather(
                router._send(job_id, "a", {}),
                router._send(job_id, "b", {}),
            )

        asyncio.run(both())
        assert router._ws_clients[job_id] == []
    finally:
        router._ws_clients.pop(job_id, None)


@pytest.mark.parametrize("router", [clipper, recreate], ids=["clipper", "recreate"])
def test_safe_send_swallows_client_failure(router):
    """`_safe_send` must log-and-continue when every send raises."""
    job_id = "job-ws-safe"
    router._ws_clients[job_id] = [DeadWS()]
    try:
        asyncio.run(router._safe_send(job_id, "status", {"text": "hi"}))
    finally:
        router._ws_clients.pop(job_id, None)


@pytest.mark.parametrize("router", [clipper, recreate], ids=["clipper", "recreate"])
def test_send_removes_only_the_failed_socket(router):
    """A healthy client on the same job still receives every event."""
    job_id = "job-ws-mixed"

    class LiveWS:
        def __init__(self):
            self.sent: list[str] = []

        async def send_text(self, msg: str) -> None:
            self.sent.append(msg)

    live = LiveWS()
    router._ws_clients[job_id] = [DeadWS(), live]
    try:
        asyncio.run(router._send(job_id, "status", {"text": "hi"}))
        assert len(live.sent) == 1
        assert router._ws_clients[job_id] == [live]
    finally:
        router._ws_clients.pop(job_id, None)


def test_recreate_pipeline_survives_dying_browser(monkeypatch, tmp_path):
    """One disconnected browser must not kill the recreate run.

    With every `_safe_send` raising (dead socket registered on the job),
    the pipeline must still extract both frames into the job directory and
    end in its normal error path — not an unhandled broadcast exception.
    """
    job_id = "job-ws-dead-pipeline"
    root = tmp_path / "project" / "recreate"
    root.mkdir(parents=True)
    monkeypatch.setattr(recreate, "get_project_recreate_dir", lambda _: root)

    async def fake_download(url, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 2000)

    async def fake_extract(video, path, timestamp=0.0):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\xff\xd8\xff fake frame")

    async def fake_duration(path):
        return 12.0

    async def fake_remove_text(b64, client, label, receipt):
        return "https://cdn.example.invalid/cleaned.png"

    async def fake_download_cleaned(client, url, path, label):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG fake cleaned frame")

    monkeypatch.setattr(
        "scraper.frame_extractor.download_video", fake_download
    )
    monkeypatch.setattr(
        "scraper.frame_extractor.extract_frame", fake_extract
    )
    monkeypatch.setattr(recreate, "_get_video_duration", fake_duration)
    monkeypatch.setattr(recreate, "_remove_text_with_retry", fake_remove_text)
    monkeypatch.setattr(recreate, "_download_cleaned_image", fake_download_cleaned)

    # Simulate exactly what the real _safe_send does around a failing send:
    # the pipeline's broadcasts raise, the wrapper must absorb them so the
    # pipeline continues to the frames.
    swallowed: list[Exception] = []

    async def pipeline_send(job_id_, event, data):
        raise RuntimeError("browser disconnected")

    async def safe_pipeline_send(j, e, d):
        try:
            await pipeline_send(j, e, d)
        except Exception as exc:  # noqa: BLE001 - mirrors the real wrapper
            swallowed.append(exc)

    monkeypatch.setattr(recreate, "_safe_send", safe_pipeline_send)

    asyncio.run(
        recreate._run_pipeline(job_id, "https://example.invalid/video", "fixture")
    )
    assert swallowed, "every pipeline send raised; all must be absorbed"

    job_dir = root / job_id
    assert (job_dir / "first_frame_original.jpg").exists()
    assert (job_dir / "last_frame_original.jpg").exists()
    assert (job_dir / "first_frame_clean.png").exists()
    assert (job_dir / "last_frame_clean.png").exists()


def test_clipper_pipeline_survives_dying_browser(monkeypatch, tmp_path):
    """One disconnected browser must not kill the clip run.

    With every `_safe_send` raising, the pipeline must still cut its
    planned segments and report them in the final clips list; the failing
    sends must not abort the run.
    """
    import routers.clipper as clipper_router

    job_id = "clip-ws-dead-0123456789ab"
    clipper_dir = tmp_path / "project" / "clips"
    clipper_dir.mkdir(parents=True)
    monkeypatch.setattr(clipper_router, "_get_clipper_dir", lambda _: clipper_dir)

    async def fake_download(url, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 2000)

    async def fake_info(path):
        return {"duration": 30.0, "width": 1080, "height": 1920}

    async def fake_clip_segment(source, clip_path, start, seg_dur, w, h):
        clip_path.write_bytes(b"\x00\x00\x00\x18ftypfake")
        return True

    monkeypatch.setattr(
        "scraper.frame_extractor.download_video", fake_download
    )
    monkeypatch.setattr(clipper_router, "_get_video_info", fake_info)
    monkeypatch.setattr(clipper_router, "_clip_segment", fake_clip_segment)

    async def pipeline_send(job_id_, event, data):
        raise RuntimeError("browser disconnected")

    swallowed: list[Exception] = []

    async def safe_pipeline_send(j, e, d):
        try:
            await pipeline_send(j, e, d)
        except Exception as exc:  # noqa: BLE001 - mirrors the real wrapper
            swallowed.append(exc)

    monkeypatch.setattr(clipper_router, "_safe_send", safe_pipeline_send)

    asyncio.run(
        clipper_router._run_pipeline(
            job_id, "https://example.invalid/video", "fixture", 8.0, 15.0, "sequential"
        )
    )

    job_dir = clipper_dir / job_id
    clips = sorted(job_dir.glob("clip_*.mp4"))
    assert clips, "clips must be written despite the dead socket"
    # 30s at clip_max=15 sequential: two 15s clips (tail 0s is below clip_min).
    assert len(clips) == 2
    assert swallowed, "every pipeline send raised; all must be absorbed"


def test_pipeline_sends_use_safe_send():
    """Every pipeline broadcast must go through the safe wrapper.

    The pipelines live in `_run_pipeline*`; their sends must never be the
    bare `_send`, so a client failure cannot abort a run (issue #666/#740).
    """
    import inspect

    for module, names in (
        (clipper, ["_run_pipeline", "_run_pipeline_local"]),
        (recreate, ["_run_pipeline", "_run_pipeline_owned"]),
    ):
        for name in names:
            src = inspect.getsource(getattr(module, name))
            assert "await _safe_send(" in src, (module.__name__, name)
            assert "await _send(" not in src, (module.__name__, name)
