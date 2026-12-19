import asyncio

import pytest

from project_manager import (
    get_project_burn_dir,
    get_project_caption_dir,
    get_project_clips_dir,
    get_project_video_dir,
)
from routers import burn as burn_router


def test_burn_overlay_rejects_path_traversal(sync_client):
    created = sync_client.post("/api/projects", json={"name": "Traversal Suite"})
    assert created.status_code == 201

    resp = sync_client.post(
        "/api/burn/overlay",
        json={
            "project": "traversal-suite",
            "batchId": "batch-y",
            "index": 0,
            "videoPath": "../../etc/passwd",
        },
    )
    assert resp.status_code == 400
    assert resp.json().get("error") == "Invalid path"


def test_legacy_burn_ws_route_removed(sync_client):
    """The legacy /api/burn/ws WebSocket endpoint was removed; nothing serves it."""
    routes = [getattr(r, "path", None) for r in sync_client.app.routes]
    assert "/api/burn/ws" not in routes

    # Attempting to open the WS connection must fail (no route to accept it).
    import pytest
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises((WebSocketDisconnect, Exception)):
        with sync_client.websocket_connect("/api/burn/ws"):
            pass


def test_burn_list_endpoints(sync_client):
    created = sync_client.post("/api/projects", json={"name": "Burn Suite"})
    assert created.status_code == 201

    video_dir = get_project_video_dir("burn-suite") / "provider-a"
    caption_dir = get_project_caption_dir("burn-suite") / "artist123"
    burn_dir = get_project_burn_dir("burn-suite") / "batch-x"

    video_dir.mkdir(parents=True, exist_ok=True)
    caption_dir.mkdir(parents=True, exist_ok=True)
    burn_dir.mkdir(parents=True, exist_ok=True)

    (video_dir / "clip.mp4").write_bytes(b"video")
    (caption_dir / "captions.csv").write_text(
        "video_id,video_url,caption,error\n"
        "123,https://tiktok.com/@artist/video/123,hello world,\n",
        encoding="utf-8",
    )
    (burn_dir / "burned_000.mp4").write_bytes(b"burned")

    videos_response = sync_client.get(
        "/api/burn/videos", params={"project": "burn-suite"}
    )
    assert videos_response.status_code == 200
    videos = videos_response.json()["videos"]
    assert len(videos) == 1
    assert videos[0]["name"] == "clip.mp4"

    captions_response = sync_client.get(
        "/api/burn/captions", params={"project": "burn-suite"}
    )
    assert captions_response.status_code == 200
    sources = captions_response.json()["sources"]
    assert len(sources) == 1
    assert sources[0]["username"] == "artist123"
    assert sources[0]["captions"][0]["text"] == "hello world"

    batches_response = sync_client.get(
        "/api/burn/batches", params={"project": "burn-suite"}
    )
    assert batches_response.status_code == 200
    batches = batches_response.json()["batches"]
    assert len(batches) == 1
    assert batches[0]["id"] == "batch-x"


# ── /zip/{batch_id} streaming download ─────────────────────────────────────
#
# Streams all burned_*.mp4 in a batch as a ZIP_STORED archive, chunked so
# Railway's proxy sees continuous data. Covers: valid archive contents +
# headers, label-from-meta filename, missing batch, empty batch, bad project,
# and the tmp-file cleanup after the stream drains.


def _seed_burn_batch(project_slug, batch_id, files):
    """Create a burn batch dir with the given {name: bytes} files. Returns dir."""
    batch_dir = get_project_burn_dir(project_slug) / batch_id
    batch_dir.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (batch_dir / name).write_bytes(data)
    return batch_dir


def test_burn_zip_download_happy_path(sync_client):
    """A batch with multiple burned MP4s streams a valid ZIP containing exactly
    those files, with attachment + Content-Length headers."""
    import io
    import zipfile

    sync_client.post("/api/projects", json={"name": "Zip Happy"})
    _seed_burn_batch(
        "zip-happy",
        "batch-z",
        {
            "burned_000.mp4": b"first burned bytes",
            "burned_001.mp4": b"second burned bytes",
            "notes.txt": b"ignore me",  # non-matching file must be excluded
        },
    )

    resp = sync_client.get("/api/burn/zip/batch-z", params={"project": "zip-happy"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    # Default filename is the batch_id (no metadata label present)
    assert 'filename="batch-z.zip"' in resp.headers["content-disposition"]
    assert resp.headers["content-length"] == str(len(resp.content))

    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    assert zf.testzip() is None  # archive is not corrupt
    assert sorted(zf.namelist()) == ["burned_000.mp4", "burned_001.mp4"]
    assert zf.read("burned_000.mp4") == b"first burned bytes"
    assert zf.read("burned_001.mp4") == b"second burned bytes"


def test_burn_zip_download_uses_meta_label_for_filename(sync_client):
    """When batch_meta.json carries a label, the ZIP filename uses it."""
    sync_client.post("/api/projects", json={"name": "Zip Label"})
    batch_dir = _seed_burn_batch(
        "zip-label", "raw-id-123", {"burned_000.mp4": b"x"}
    )
    burn_router._save_batch_meta(batch_dir, {"label": "Rooftop Shoot"})

    resp = sync_client.get(
        "/api/burn/zip/raw-id-123", params={"project": "zip-label"}
    )
    assert resp.status_code == 200
    assert 'filename="Rooftop Shoot.zip"' in resp.headers["content-disposition"]


def test_burn_zip_download_missing_batch_returns_404(sync_client):
    sync_client.post("/api/projects", json={"name": "Zip Missing"})
    resp = sync_client.get(
        "/api/burn/zip/no-such-batch", params={"project": "zip-missing"}
    )
    assert resp.status_code == 404
    assert resp.json()["error"] == "Batch not found"


def test_burn_zip_download_empty_batch_returns_404(sync_client):
    """A batch dir that exists but holds no burned_*.mp4 files is a 404, not an
    empty/corrupt ZIP."""
    sync_client.post("/api/projects", json={"name": "Zip Empty"})
    _seed_burn_batch("zip-empty", "empty-batch", {"stray.txt": b"nothing"})

    resp = sync_client.get(
        "/api/burn/zip/empty-batch", params={"project": "zip-empty"}
    )
    assert resp.status_code == 404
    assert resp.json()["error"] == "No burned files in batch"


def test_burn_zip_download_invalid_project_returns_400(sync_client):
    """A path-traversal / invalid project name is rejected at the dir-resolve
    step with a 400 before any filesystem work."""
    resp = sync_client.get(
        "/api/burn/zip/whatever", params={"project": "../../etc"}
    )
    assert resp.status_code == 400
    assert "error" in resp.json()


def test_burn_zip_download_cleans_up_tmp_file(sync_client, monkeypatch):
    """After the stream fully drains, the temp ZIP built by mkstemp is unlinked
    (the _stream_chunks finally-block). Guards against tmp leak on every
    download."""
    import os
    import tempfile

    created_paths = []
    real_mkstemp = tempfile.mkstemp

    def tracking_mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        created_paths.append(path)
        return fd, path

    monkeypatch.setattr(burn_router.tempfile, "mkstemp", tracking_mkstemp)

    sync_client.post("/api/projects", json={"name": "Zip Cleanup"})
    _seed_burn_batch("zip-cleanup", "cleanup-batch", {"burned_000.mp4": b"data"})

    resp = sync_client.get(
        "/api/burn/zip/cleanup-batch", params={"project": "zip-cleanup"}
    )
    assert resp.status_code == 200
    _ = resp.content  # force the StreamingResponse body to be consumed

    assert created_paths, "mkstemp was not called"
    # The streaming finally-block must have removed the temp ZIP.
    assert all(not os.path.exists(p) for p in created_paths)


def test_burn_zip_download_unicode_label_keeps_latin1_header(sync_client):
    """A label with Unicode punctuation/emoji must still download (200).

    Operators rename batches with curly apostrophes, em-dashes and emoji. The
    raw label is not latin-1 encodable, so it can never be the literal header
    value: the ASCII `filename=` fallback is what Starlette encodes, and the
    operator's label rides along percent-encoded in `filename*`.
    """
    from urllib.parse import unquote

    sync_client.post("/api/projects", json={"name": "Zip Unicode"})
    batch_dir = _seed_burn_batch("zip-unicode", "uni-batch", {"burned_000.mp4": b"x"})

    label = "Summer\u2019s Shoot \u2014 \U0001f525"
    renamed = sync_client.patch(
        "/api/burn/batches/uni-batch/rename",
        params={"project": "zip-unicode"},
        json={"label": label},
    )
    assert renamed.status_code == 200
    assert renamed.json()["label"] == label
    assert burn_router._load_batch_meta(batch_dir)["label"] == label

    resp = sync_client.get("/api/burn/zip/uni-batch", params={"project": "zip-unicode"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"

    disposition = resp.headers["content-disposition"]
    # The header the client received is plain ASCII, so it is latin-1 legal.
    assert disposition.encode("latin-1").decode("latin-1") == disposition
    assert 'filename="Summers Shoot.zip"' in disposition
    assert 'filename*=UTF-8\'\'' in disposition
    encoded = disposition.split("filename*=UTF-8''", 1)[1]
    assert unquote(encoded) == f"{label}.zip"
    assert resp.content[:4] == b"PK\x03\x04"


def test_burn_zip_download_header_breaking_label_is_neutralized(sync_client):
    """Quotes, semicolons and CR/LF in a stored label never reach the header.

    The label is written straight into batch_meta.json (rename strips trailing
    whitespace), so the download must neutralize what it reads even when the
    sidecar holds raw header-breaking bytes.
    """
    sync_client.post("/api/projects", json={"name": "Zip Injection"})
    batch_dir = _seed_burn_batch("zip-injection", "inject-batch", {"burned_000.mp4": b"x"})
    burn_router._save_batch_meta(batch_dir, {"label": 'bad"name\r\nX-Injected: yes'})

    resp = sync_client.get(
        "/api/burn/zip/inject-batch", params={"project": "zip-injection"}
    )
    assert resp.status_code == 200

    disposition = resp.headers["content-disposition"]
    assert "\r" not in disposition and "\n" not in disposition
    assert "X-Injected" not in disposition.split("filename=")[0]
    assert 'filename="badnameX-Injected: yes.zip"' in disposition
    # Exactly one quoted-string, closed where the sanitizer put the quote.
    assert disposition.count('"') == 2
    assert "x-injected" not in resp.headers


def test_burn_zip_download_emoji_only_label_falls_back_to_batch_id(sync_client):
    """A label with no ASCII left, and an over-long one, still download.

    The fallback is the validated batch id and the header stays within a size
    servers accept, so neither shape can fail a download on its own.
    """
    sync_client.post("/api/projects", json={"name": "Zip Fallback"})
    batch_dir = _seed_burn_batch("zip-fallback", "fallback-batch", {"burned_000.mp4": b"x"})

    burn_router._save_batch_meta(batch_dir, {"label": "\U0001f525\U0001f525"})
    resp = sync_client.get("/api/burn/zip/fallback-batch", params={"project": "zip-fallback"})
    assert resp.status_code == 200
    assert 'filename="fallback-batch.zip"' in resp.headers["content-disposition"]

    burn_router._save_batch_meta(batch_dir, {"label": "\U0001f525" * 4000})
    resp = sync_client.get("/api/burn/zip/fallback-batch", params={"project": "zip-fallback"})
    assert resp.status_code == 200
    assert len(resp.headers["content-disposition"]) < 4096


def test_burn_zip_download_plain_ascii_label_unchanged(sync_client):
    """A safe ASCII label keeps the exact legacy filename and adds no filename*."""
    sync_client.post("/api/projects", json={"name": "Zip Plain"})
    batch_dir = _seed_burn_batch("zip-plain", "plain-batch", {"burned_000.mp4": b"x"})
    burn_router._save_batch_meta(batch_dir, {"label": "Rooftop Shoot"})

    resp = sync_client.get("/api/burn/zip/plain-batch", params={"project": "zip-plain"})
    assert resp.status_code == 200
    assert resp.headers["content-disposition"] == 'attachment; filename="Rooftop Shoot.zip"'


def test_burn_zip_download_unlinks_tmp_when_response_construction_fails(
    sync_client, monkeypatch
):
    """A failure while building the StreamingResponse must not leak the temp ZIP.

    Header encoding happens in StreamingResponse.__init__, before the body
    generator runs, so only this route's own cleanup can remove the archive.
    """
    import os
    import tempfile

    created_paths = []
    real_mkstemp = tempfile.mkstemp

    def tracking_mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        created_paths.append(path)
        return fd, path

    monkeypatch.setattr(burn_router.tempfile, "mkstemp", tracking_mkstemp)

    class ExplodingResponse:
        def __init__(self, *args, **kwargs):
            raise UnicodeEncodeError("latin-1", "x", 0, 1, "boom")

    monkeypatch.setattr(burn_router, "StreamingResponse", ExplodingResponse)

    sync_client.post("/api/projects", json={"name": "Zip Failure"})
    _seed_burn_batch("zip-failure", "fail-batch", {"burned_000.mp4": b"data"})

    with pytest.raises(UnicodeEncodeError):
        sync_client.get("/api/burn/zip/fail-batch", params={"project": "zip-failure"})

    assert created_paths, "mkstemp was not called"
    assert all(not os.path.exists(p) for p in created_paths)


# ── /batches/{batch_id}/rename ─────────────────────────────────────────────
#
# A batch id names one directory under the project's burn dir, the same rule
# /overlay and /zip use. A dot-segment id used to be joined straight onto the
# burn dir, so `..` resolved to the project directory itself and its
# batch_meta.json landed outside any batch dir.


def test_burn_rename_rejects_dot_segment_batch_ids(sync_client):
    """`..` (percent-encoded) and a hidden id are refused with 400 and write no
    batch_meta.json into the project directory that `..` resolves to."""
    sync_client.post("/api/projects", json={"name": "Rename Traversal"})
    project_dir = get_project_burn_dir("rename-traversal").parent

    resp = sync_client.patch(
        "/api/burn/batches/%2e%2e/rename",
        params={"project": "rename-traversal"},
        json={"label": "x"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "Invalid batch id"
    # The project directory is the parent of burned/; nothing may be written there.
    assert not (project_dir / "batch_meta.json").exists()
    assert not (get_project_burn_dir("rename-traversal") / "batch_meta.json").exists()

    resp = sync_client.patch(
        "/api/burn/batches/.hidden/rename",
        params={"project": "rename-traversal"},
        json={"label": "x"},
    )
    assert resp.status_code == 400
    assert not (project_dir / "batch_meta.json").exists()


def test_burn_rename_persists_label(sync_client):
    """The happy path stores the label and /batches reports it."""
    sync_client.post("/api/projects", json={"name": "Rename Happy"})
    _seed_burn_batch("rename-happy", "batch-r", {"burned_000.mp4": b"x"})

    resp = sync_client.patch(
        "/api/burn/batches/batch-r/rename",
        params={"project": "rename-happy"},
        json={"label": "Rooftop Shoot"},
    )
    assert resp.status_code == 200
    assert resp.json() == {"ok": True, "label": "Rooftop Shoot"}

    meta = burn_router._load_batch_meta(
        get_project_burn_dir("rename-happy") / "batch-r"
    )
    assert meta["label"] == "Rooftop Shoot"

    listed = sync_client.get("/api/burn/batches", params={"project": "rename-happy"})
    assert listed.status_code == 200
    batch = [b for b in listed.json()["batches"] if b["id"] == "batch-r"][0]
    assert batch["label"] == "Rooftop Shoot"


def test_burn_rename_blank_label_returns_400(sync_client):
    sync_client.post("/api/projects", json={"name": "Rename Blank"})
    _seed_burn_batch("rename-blank", "batch-b", {"burned_000.mp4": b"x"})

    resp = sync_client.patch(
        "/api/burn/batches/batch-b/rename",
        params={"project": "rename-blank"},
        json={"label": "   "},
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "Label is required"


def test_burn_rename_unknown_batch_returns_404(sync_client):
    sync_client.post("/api/projects", json={"name": "Rename Missing"})
    resp = sync_client.patch(
        "/api/burn/batches/no-such-batch/rename",
        params={"project": "rename-missing"},
        json={"label": "x"},
    )
    assert resp.status_code == 404
    assert resp.json()["error"] == "Batch not found"


def test_burn_zip_rejects_dot_segment_batch_id(sync_client):
    """`..` must not make the glob run in the project directory."""
    sync_client.post("/api/projects", json={"name": "Zip Traversal"})
    resp = sync_client.get(
        "/api/burn/zip/%2e%2e", params={"project": "zip-traversal"}
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "Invalid batch id"


def test_burn_batch_status_unknown_batch(sync_client):
    """Polling an unknown/not-yet-registered batch returns a safe empty shape,
    never a 500 — the frontend may poll before /overlay registers the batch."""
    resp = sync_client.get("/api/burn/batch-status/never-seen-batch")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "batchId": "never-seen-batch",
        "items": {},
        "total": 0,
        "done": 0,
        "ok": 0,
        "failed": 0,
    }


def test_burn_batch_status_aggregates_mixed_items(sync_client):
    """batch-status returns the per-item dict plus the done/ok/failed counts the
    Burn.tsx poll loop reads. Seed _burn_jobs directly (real burns need ffmpeg)."""
    import routers.burn as burn

    batch_id = "status-suite-batch"
    burn._burn_jobs[batch_id] = {
        0: {"status": "done", "index": 0, "ok": True, "file": f"{batch_id}/burned_000.mp4"},
        1: {"status": "error", "index": 1, "ok": False, "error": "boom"},
        2: {"status": "burning"},
    }
    try:
        resp = sync_client.get(f"/api/burn/batch-status/{batch_id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["batchId"] == batch_id
        assert body["total"] == 3
        # done counts both "done" and "error" terminal states
        assert body["done"] == 2
        assert body["ok"] == 1
        assert body["failed"] == 1
        # items are keyed by index (JSON stringifies int keys) — Burn.tsx reads finalResults[String(i)]
        assert body["items"]["0"]["file"] == f"{batch_id}/burned_000.mp4"
        assert body["items"]["1"]["error"] == "boom"
    finally:
        burn._burn_jobs.pop(batch_id, None)


def test_caption_export_endpoint(sync_client):
    created = sync_client.post("/api/projects", json={"name": "Caption Suite"})
    assert created.status_code == 201

    username = "creator1"
    csv_dir = get_project_caption_dir("caption-suite") / username
    csv_dir.mkdir(parents=True, exist_ok=True)
    csv_path = csv_dir / "captions.csv"
    csv_path.write_text(
        "video_id,video_url,caption,error\n"
        "1,https://tiktok.com/@creator1/video/1,my caption,\n",
        encoding="utf-8",
    )

    response = sync_client.get(
        f"/api/captions/export/{username}", params={"project": "caption-suite"}
    )
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    assert "my caption" in response.text

    missing = sync_client.get(
        "/api/captions/export/missing-user", params={"project": "caption-suite"}
    )
    assert missing.status_code == 404


def test_burn_folder_rename_happy_path(sync_client):
    created = sync_client.post("/api/projects", json={"name": "Rename Happy"})
    assert created.status_code == 201

    video_dir = get_project_video_dir("rename-happy") / "oldname"
    video_dir.mkdir(parents=True, exist_ok=True)
    (video_dir / "clip.mp4").write_bytes(b"video")

    resp = sync_client.patch(
        "/api/burn/folders/rename",
        params={"project": "rename-happy"},
        json={"folder": "oldname", "new_name": "new name"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["old_folder"] == "oldname"
    # "new name" sanitizes to "new-name"
    assert body["new_folder"] == "new-name"

    # Disk state: old dir gone, new dir contains the file
    assert not (get_project_video_dir("rename-happy") / "oldname").exists()
    assert (get_project_video_dir("rename-happy") / "new-name" / "clip.mp4").exists()

    # videos list reflects the rename
    videos = sync_client.get(
        "/api/burn/videos", params={"project": "rename-happy"}
    ).json()["videos"]
    folders = {v["folder"] for v in videos}
    assert "new-name" in folders
    assert "oldname" not in folders
    # `created` field is now populated
    assert all("created" in v and isinstance(v["created"], int) for v in videos)


def test_burn_folder_rename_collision(sync_client):
    created = sync_client.post("/api/projects", json={"name": "Rename Collide"})
    assert created.status_code == 201

    root = get_project_video_dir("rename-collide")
    (root / "alpha").mkdir(parents=True, exist_ok=True)
    (root / "beta").mkdir(parents=True, exist_ok=True)
    (root / "alpha" / "a.mp4").write_bytes(b"a")
    (root / "beta" / "b.mp4").write_bytes(b"b")

    resp = sync_client.patch(
        "/api/burn/folders/rename",
        params={"project": "rename-collide"},
        json={"folder": "alpha", "new_name": "beta"},
    )
    assert resp.status_code == 409
    # Both dirs still present — no partial state
    assert (root / "alpha").exists()
    assert (root / "beta").exists()


def test_burn_folder_rename_same_name_noop(sync_client):
    """A rename whose sanitized leaf equals the current leaf is a 200 no-op.

    dst_path resolves to src_path, which exists, so the no-op branch must be
    checked before the collision (409) branch or it is unreachable.
    """
    created = sync_client.post("/api/projects", json={"name": "Rename Noop"})
    assert created.status_code == 201

    # Videos folder: same name and padded names that sanitize to the same leaf.
    video_dir = get_project_video_dir("rename-noop") / "alpha"
    video_dir.mkdir(parents=True, exist_ok=True)
    (video_dir / "clip.mp4").write_bytes(b"video")

    for new_name in ("alpha", " alpha ", "ALPHA"):
        resp = sync_client.patch(
            "/api/burn/folders/rename",
            params={"project": "rename-noop"},
            json={"folder": "alpha", "new_name": new_name},
        )
        assert resp.status_code == 200, f"rename to {new_name!r}: {resp.text}"
        body = resp.json()
        assert body["ok"] is True
        assert body["old_folder"] == "alpha"
        assert body["new_folder"] == "alpha"
        # Disk state untouched.
        assert (video_dir / "clip.mp4").read_bytes() == b"video"

    # clips/ folder: keeps the clips/ prefix in the response folder.
    clips_dir = get_project_clips_dir("rename-noop") / "job_xyz"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (clips_dir / "clip_001.mp4").write_bytes(b"clip")

    for new_name in ("job_xyz", " job_xyz "):
        resp = sync_client.patch(
            "/api/burn/folders/rename",
            params={"project": "rename-noop"},
            json={"folder": "clips/job_xyz", "new_name": new_name},
        )
        assert resp.status_code == 200, f"rename to {new_name!r}: {resp.text}"
        body = resp.json()
        assert body["ok"] is True
        assert body["old_folder"] == "clips/job_xyz"
        assert body["new_folder"] == "clips/job_xyz"
        assert (clips_dir / "clip_001.mp4").read_bytes() == b"clip"


def test_burn_folder_rename_rejects_virtual_and_root(sync_client):
    created = sync_client.post("/api/projects", json={"name": "Rename Virt"})
    assert created.status_code == 201

    # Virtual run_* folder
    resp = sync_client.patch(
        "/api/burn/folders/rename",
        params={"project": "rename-virt"},
        json={"folder": "run_abc123", "new_name": "something"},
    )
    assert resp.status_code == 400

    # Root
    resp = sync_client.patch(
        "/api/burn/folders/rename",
        params={"project": "rename-virt"},
        json={"folder": "(root)", "new_name": "something"},
    )
    assert resp.status_code == 400

    # Clips root
    resp = sync_client.patch(
        "/api/burn/folders/rename",
        params={"project": "rename-virt"},
        json={"folder": "clips", "new_name": "something"},
    )
    assert resp.status_code == 400

    # Path traversal in new_name
    (get_project_video_dir("rename-virt") / "foo").mkdir(parents=True, exist_ok=True)
    resp = sync_client.patch(
        "/api/burn/folders/rename",
        params={"project": "rename-virt"},
        json={"folder": "foo", "new_name": "../evil"},
    )
    assert resp.status_code == 400
    assert (get_project_video_dir("rename-virt") / "foo").exists()


def test_burn_video_raises_clearly_when_ffmpeg_missing(monkeypatch, tmp_path):
    """_burn_video must fail gracefully with a clear message (not a raw
    FileNotFoundError) when ffmpeg is not on PATH."""
    monkeypatch.setattr(burn_router.shutil, "which", lambda _name: None)

    src = tmp_path / "in.mp4"
    src.write_bytes(b"video")
    out = tmp_path / "out.mp4"

    with pytest.raises(RuntimeError) as exc:
        asyncio.run(
            burn_router._burn_video(
                str(src), None, str(out), {"brightness": 50}
            )
        )
    assert "ffmpeg not available" in str(exc.value)


def test_burn_video_rejects_oversized_overlay_png(tmp_path):
    """An overlay PNG payload over the 50MB base64 cap is rejected with a clear
    ValueError before any decode/ffmpeg work — guards against OOM."""
    src = tmp_path / "in.mp4"
    src.write_bytes(b"video")
    out = tmp_path / "out.mp4"

    # 50_000_001 chars of valid base64 alphabet -> exceeds the cap by one byte.
    oversized = "A" * 50_000_001

    with pytest.raises(ValueError) as exc:
        asyncio.run(
            burn_router._burn_video(str(src), oversized, str(out), None)
        )
    assert "too large" in str(exc.value).lower()
    # Nothing was written to the output path.
    assert not out.exists()


def test_burn_video_raises_with_stderr_on_ffmpeg_failure(monkeypatch, tmp_path):
    """When ffmpeg exits non-zero, _burn_video raises a RuntimeError carrying the
    tail of stderr, and the temp overlay PNG is cleaned up by the finally-block."""
    import base64

    monkeypatch.setattr(burn_router.shutil, "which", lambda _name: "/usr/bin/ffmpeg")

    created_overlays = []
    real_mkstemp = burn_router.tempfile.mkstemp

    def tracking_mkstemp(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        created_overlays.append(path)
        return fd, path

    monkeypatch.setattr(burn_router.tempfile, "mkstemp", tracking_mkstemp)

    class FakeProc:
        returncode = 1

        async def communicate(self):
            # stderr (2nd element) holds a long banner then the real error — the
            # code keeps only the last 2000 chars, so the error must be at the end.
            return (b"", b"x" * 5000 + b"\nffmpeg: Invalid argument while opening filter\n")

    async def fake_exec(*cmd, **kwargs):
        return FakeProc()

    monkeypatch.setattr(burn_router.asyncio, "create_subprocess_exec", fake_exec)

    src = tmp_path / "in.mp4"
    src.write_bytes(b"video")
    out = tmp_path / "out.mp4"
    overlay_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"fakepng").decode()

    with pytest.raises(RuntimeError) as exc:
        asyncio.run(
            burn_router._burn_video(str(src), overlay_b64, str(out), None)
        )
    # The error message carries the (tail of) ffmpeg stderr.
    assert "Invalid argument" in str(exc.value)
    # stderr is capped to the last 2000 chars.
    assert len(str(exc.value)) <= 2000
    # The temp overlay PNG written before the failure was unlinked (finally-block).
    import os
    assert created_overlays, "overlay mkstemp was not called"
    assert all(not os.path.exists(p) for p in created_overlays)


def test_burn_background_records_error_when_ffmpeg_missing(monkeypatch, tmp_path):
    """A burn job with a missing ffmpeg is recorded as status=error in
    _burn_jobs rather than crashing the background task."""
    monkeypatch.setattr(burn_router.shutil, "which", lambda _name: None)

    src = tmp_path / "in.mp4"
    src.write_bytes(b"video")
    out = tmp_path / "out.mp4"
    batch_id = "ffmpeg-missing-batch"
    burn_router._burn_jobs.pop(batch_id, None)

    asyncio.run(
        burn_router._burn_background(
            batch_id, 0, str(src), None, str(out), {"brightness": 50}, "in.mp4"
        )
    )

    item = burn_router._burn_jobs[batch_id][0]
    assert item["status"] == "error"
    assert item["ok"] is False
    assert item["error"] == "Burn failed (RuntimeError)"
    burn_router._burn_jobs.pop(batch_id, None)


def test_burn_overlay_missing_video_returns_404(sync_client):
    """Burning against a project whose video directory / file doesn't exist
    returns 404 instead of crashing."""
    created = sync_client.post("/api/projects", json={"name": "Missing Video"})
    assert created.status_code == 201

    resp = sync_client.post(
        "/api/burn/overlay",
        json={
            "project": "missing-video",
            "batchId": "batch-missing",
            "index": 0,
            "videoPath": "nope/ghost.mp4",
        },
    )
    assert resp.status_code == 404
    assert "not found" in resp.json()["error"].lower()


def test_burn_folder_rename_clips_preserves_prefix(sync_client):
    created = sync_client.post("/api/projects", json={"name": "Rename Clips"})
    assert created.status_code == 201

    clips_dir = get_project_clips_dir("rename-clips") / "job_xyz"
    clips_dir.mkdir(parents=True, exist_ok=True)
    (clips_dir / "clip_001.mp4").write_bytes(b"clip")

    resp = sync_client.patch(
        "/api/burn/folders/rename",
        params={"project": "rename-clips"},
        json={"folder": "clips/job_xyz", "new_name": "rooftop-shoot"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["new_folder"] == "clips/rooftop-shoot"

    assert not (get_project_clips_dir("rename-clips") / "job_xyz").exists()
    assert (get_project_clips_dir("rename-clips") / "rooftop-shoot" / "clip_001.mp4").exists()


# ── Caption WebSocket pipeline (_run_pipeline) ────────────────────────────
#
# _run_pipeline imports its scraper deps lazily INSIDE the function
# (`from scraper.frame_extractor import ...`), so patches must land on the
# source modules, not on routers.captions. We capture the broadcast stream
# instead of opening a real WebSocket and assert the event/error shapes.

from routers import captions as captions_router  # noqa: E402


def _run_caption_pipeline(monkeypatch, *, list_videos, get_thumbnail, extract_caption,
                          analyze_mood, project="quick-test", max_videos=20):
    """Drive _run_pipeline with stubbed scraper deps; return captured broadcasts.

    Each scraper dep is an async-capable callable (or one that raises). Returns
    the list of (event, data) tuples broadcast for the job.
    """
    import scraper.frame_extractor as fe
    import scraper.caption_extractor as ce
    import scraper.sentiment_analyzer as sa

    monkeypatch.setattr(fe, "list_profile_videos", list_videos)
    monkeypatch.setattr(fe, "get_thumbnail", get_thumbnail)
    monkeypatch.setattr(ce, "extract_caption", extract_caption)
    monkeypatch.setattr(sa, "analyze_mood", analyze_mood)

    events: list[tuple[str, dict]] = []

    async def fake_broadcast(job_id, event, data):
        events.append((event, data))

    monkeypatch.setattr(captions_router, "_broadcast", fake_broadcast)

    asyncio.run(
        captions_router._run_pipeline(
            "job-test-0", "@creator", max_videos, "latest", project
        )
    )
    return events


def _ev(events, name):
    return [d for e, d in events if e == name]


def test_caption_pipeline_happy_path(monkeypatch, sync_client):
    """Full pipeline: list -> download -> OCR -> mood -> CSV -> all_complete."""
    sync_client.post("/api/projects", json={"name": "Pipe Happy"})

    async def list_videos(url, n, sort):
        return [
            "https://www.tiktok.com/@creator/video/111",
            "https://www.tiktok.com/@creator/video/222",
        ]

    async def get_thumbnail(url, dest):
        dest.write_bytes(b"\xff\xd8jpegbytes")
        return dest

    async def extract_caption(frame_bytes, _max_retries=4):
        return "a real caption"

    async def analyze_mood(caption, _max_retries=3):
        return "hype"

    events = _run_caption_pipeline(
        monkeypatch, project="pipe-happy",
        list_videos=list_videos, get_thumbnail=get_thumbnail,
        extract_caption=extract_caption, analyze_mood=analyze_mood,
    )

    assert _ev(events, "urls_collected")[0]["count"] == 2
    assert len(_ev(events, "frame_ready")) == 2
    ocr_done = _ev(events, "ocr_done")
    assert len(ocr_done) == 2
    assert all(d["caption"] == "a real caption" and d["mood"] == "hype" for d in ocr_done)

    complete = _ev(events, "all_complete")[0]
    assert len(complete["results"]) == 2
    assert all(r["error"] is None for r in complete["results"])

    # CSV written to the project-scoped caption dir
    csv_path = get_project_caption_dir("pipe-happy") / "creator" / "captions.csv"
    assert csv_path.exists()
    assert "a real caption" in csv_path.read_text(encoding="utf-8")


def test_caption_pipeline_empty_profile(monkeypatch, sync_client):
    """Zero videos short-circuits to all_complete with empty results, no crash."""
    sync_client.post("/api/projects", json={"name": "Pipe Empty"})

    async def list_videos(url, n, sort):
        return []

    async def unreached(*a, **k):  # pragma: no cover
        raise AssertionError("should not be called for an empty profile")

    events = _run_caption_pipeline(
        monkeypatch, project="pipe-empty",
        list_videos=list_videos, get_thumbnail=unreached,
        extract_caption=unreached, analyze_mood=unreached,
    )

    assert _ev(events, "urls_collected")[0]["count"] == 0
    complete = _ev(events, "all_complete")[0]
    assert complete["results"] == []
    assert complete["csv"] is None


def test_caption_pipeline_thumbnail_timeout(monkeypatch, sync_client):
    """A thumbnail download exceeding the 45s budget records a timeout error,
    emits frame_error, and the row carries through OCR as a skip (not a crash)."""
    sync_client.post("/api/projects", json={"name": "Pipe Timeout"})

    async def list_videos(url, n, sort):
        return ["https://www.tiktok.com/@creator/video/999"]

    async def get_thumbnail(url, dest):
        raise asyncio.TimeoutError()

    async def extract_caption(frame_bytes, _max_retries=4):  # pragma: no cover
        raise AssertionError("OCR must be skipped for a failed thumbnail")

    async def analyze_mood(caption, _max_retries=3):  # pragma: no cover
        raise AssertionError("mood must be skipped for a failed thumbnail")

    events = _run_caption_pipeline(
        monkeypatch, project="pipe-timeout",
        list_videos=list_videos, get_thumbnail=get_thumbnail,
        extract_caption=extract_caption, analyze_mood=analyze_mood,
    )

    frame_errs = _ev(events, "frame_error")
    assert len(frame_errs) == 1
    assert "timed out" in frame_errs[0]["error"].lower()
    # OCR emits ocr_done immediately for the errored row, carrying the error
    ocr_done = _ev(events, "ocr_done")[0]
    assert ocr_done["caption"] == ""
    assert "timed out" in ocr_done["error"].lower()
    assert _ev(events, "all_complete")[0]["results"][0]["error"]


def test_caption_pipeline_thumbnail_network_failure(monkeypatch, sync_client):
    """A non-timeout download exception (network/yt-dlp crash) is captured per-row
    and surfaced as frame_error without aborting the batch."""
    sync_client.post("/api/projects", json={"name": "Pipe Net"})

    async def list_videos(url, n, sort):
        return ["https://www.tiktok.com/@creator/video/1", "https://www.tiktok.com/@creator/video/2"]

    async def get_thumbnail(url, dest):
        if url.endswith("/1"):
            raise RuntimeError("connection reset by peer")
        dest.write_bytes(b"\xff\xd8ok")
        return dest

    async def extract_caption(frame_bytes, _max_retries=4):
        return "caption two"

    async def analyze_mood(caption, _max_retries=3):
        return "chill"

    events = _run_caption_pipeline(
        monkeypatch, project="pipe-net",
        list_videos=list_videos, get_thumbnail=get_thumbnail,
        extract_caption=extract_caption, analyze_mood=analyze_mood,
    )

    frame_errs = _ev(events, "frame_error")
    assert len(frame_errs) == 1
    assert "connection reset" in frame_errs[0]["error"]
    # The healthy second video still completes
    complete = _ev(events, "all_complete")[0]
    errors = [r["error"] for r in complete["results"]]
    captions = [r["caption"] for r in complete["results"]]
    assert "connection reset by peer" in errors
    assert "caption two" in captions


def test_caption_pipeline_ocr_timeout(monkeypatch, sync_client):
    """A successful thumbnail but a stalled OCR call records a caption-extraction
    timeout on the row and emits ocr_done with an empty caption."""
    sync_client.post("/api/projects", json={"name": "Pipe Ocr"})

    async def list_videos(url, n, sort):
        return ["https://www.tiktok.com/@creator/video/5"]

    async def get_thumbnail(url, dest):
        dest.write_bytes(b"\xff\xd8jpeg")
        return dest

    async def extract_caption(frame_bytes, _max_retries=4):
        raise asyncio.TimeoutError()

    async def analyze_mood(caption, _max_retries=3):  # pragma: no cover
        raise AssertionError("mood must not run when OCR times out")

    events = _run_caption_pipeline(
        monkeypatch, project="pipe-ocr",
        list_videos=list_videos, get_thumbnail=get_thumbnail,
        extract_caption=extract_caption, analyze_mood=analyze_mood,
    )

    ocr_done = _ev(events, "ocr_done")[0]
    assert ocr_done["caption"] == ""
    assert "timed out" in ocr_done["error"].lower()
    assert _ev(events, "all_complete")[0]["results"][0]["error"]


def test_caption_pipeline_mood_failure_falls_back_to_chill(monkeypatch, sync_client):
    """If mood analysis fails, the caption is still kept and mood defaults to
    'chill' — a mood error must never lose a good caption."""
    sync_client.post("/api/projects", json={"name": "Pipe Mood"})

    async def list_videos(url, n, sort):
        return ["https://www.tiktok.com/@creator/video/7"]

    async def get_thumbnail(url, dest):
        dest.write_bytes(b"\xff\xd8jpeg")
        return dest

    async def extract_caption(frame_bytes, _max_retries=4):
        return "good caption survives"

    async def analyze_mood(caption, _max_retries=3):
        raise RuntimeError("mood model 500")

    events = _run_caption_pipeline(
        monkeypatch, project="pipe-mood",
        list_videos=list_videos, get_thumbnail=get_thumbnail,
        extract_caption=extract_caption, analyze_mood=analyze_mood,
    )

    ocr_done = _ev(events, "ocr_done")[0]
    assert ocr_done["caption"] == "good caption survives"
    assert ocr_done["mood"] == "chill"
    assert ocr_done["error"] is None


def test_caption_pipeline_playwright_crash_emits_top_level_error(monkeypatch, sync_client):
    """A failure in the video-listing phase (e.g. Playwright/yt-dlp crash) aborts
    the pipeline cleanly with a single top-level `error` event — not an unhandled
    exception that kills the background task silently."""
    sync_client.post("/api/projects", json={"name": "Pipe Crash"})

    async def list_videos(url, n, sort):
        raise RuntimeError("Playwright browser closed unexpectedly")

    async def unreached(*a, **k):  # pragma: no cover
        raise AssertionError("nothing past listing should run")

    events = _run_caption_pipeline(
        monkeypatch, project="pipe-crash",
        list_videos=list_videos, get_thumbnail=unreached,
        extract_caption=unreached, analyze_mood=unreached,
    )

    errs = _ev(events, "error")
    assert len(errs) == 1
    assert "Playwright" in errs[0]["error"]
    assert not _ev(events, "all_complete")


# ── WebSocket endpoint (/ws/{job_id}) ─────────────────────────────────────
#
# The tests above drive _run_pipeline directly. These exercise the actual
# `@router.websocket("/ws/{job_id}")` handler: accept -> register client ->
# receive `start` -> dispatch _run_pipeline -> disconnect cleanup. We stub
# _run_pipeline so the handler is tested in isolation from the scraper deps.


def test_caption_ws_start_dispatches_pipeline(monkeypatch, sync_client):
    """Connecting registers the client, and a `start` action dispatches
    _run_pipeline with the parsed/clamped args. The stubbed pipeline broadcasts
    a sentinel back through the real socket, proving the round trip works."""
    captured: dict = {}

    async def fake_pipeline(job_id, profile_url, max_videos, sort, project):
        captured.update(
            job_id=job_id, profile_url=profile_url,
            max_videos=max_videos, sort=sort, project=project,
        )
        # Client is registered by the time the pipeline runs.
        assert captions_router._ws_clients.get(job_id), "client not registered"
        await captions_router._broadcast(job_id, "status", {"text": "dispatched"})

    monkeypatch.setattr(captions_router, "_run_pipeline", fake_pipeline)

    with sync_client.websocket_connect("/api/captions/ws/job-ws-1") as ws:
        ws.send_json({
            "action": "start",
            "profile_url": "@creator",
            "max_videos": 7,
            "sort": "popular",
            "project": "ws-proj",
        })
        msg = ws.receive_json()

    assert msg == {"event": "status", "text": "dispatched"}
    assert captured == {
        "job_id": "job-ws-1", "profile_url": "@creator",
        "max_videos": 7, "sort": "popular", "project": "ws-proj",
    }


def test_caption_ws_clamps_max_videos(monkeypatch, sync_client):
    """max_videos is clamped to [1, 50] and sort/project default sensibly."""
    seen: list[dict] = []

    async def fake_pipeline(job_id, profile_url, max_videos, sort, project):
        seen.append({"max": max_videos, "sort": sort, "project": project})
        await captions_router._broadcast(job_id, "ack", {})

    monkeypatch.setattr(captions_router, "_run_pipeline", fake_pipeline)

    with sync_client.websocket_connect("/api/captions/ws/job-ws-2") as ws:
        ws.send_json({"action": "start", "profile_url": "@a", "max_videos": 9999})
        ws.receive_json()
        ws.send_json({"action": "start", "profile_url": "@b", "max_videos": 0})
        ws.receive_json()

    assert seen[0]["max"] == 50  # over-cap clamped down
    assert seen[1]["max"] == 1   # under-floor clamped up
    # Defaults applied when omitted
    assert seen[0]["sort"] == "latest"
    assert seen[0]["project"] is None


def test_caption_ws_ignores_unknown_actions(monkeypatch, sync_client):
    """An unknown action is a no-op — the handler keeps listening and never
    dispatches the pipeline."""
    async def fake_pipeline(*a, **k):  # pragma: no cover
        raise AssertionError("pipeline must not run for unknown actions")

    monkeypatch.setattr(captions_router, "_run_pipeline", fake_pipeline)

    with sync_client.websocket_connect("/api/captions/ws/job-ws-3") as ws:
        ws.send_json({"action": "unknown"})
        # Follow with a real start to prove the socket is still alive.
        captured = {}

        async def real_pipeline(job_id, *a, **k):
            captured["ran"] = True
            await captions_router._broadcast(job_id, "ack", {})

        monkeypatch.setattr(captions_router, "_run_pipeline", real_pipeline)
        ws.send_json({"action": "start", "profile_url": "@c"})
        msg = ws.receive_json()

    assert msg["event"] == "ack"
    assert captured.get("ran") is True


def test_caption_ws_disconnect_unregisters_client(monkeypatch, sync_client):
    """Closing the socket removes the client from _ws_clients (no leak)."""
    job_id = "job-ws-4"
    with sync_client.websocket_connect(f"/api/captions/ws/{job_id}"):
        # Inside the context the client is registered.
        assert len(captions_router._ws_clients.get(job_id, [])) == 1
    # After the context exits the finally-block removes it.
    assert captions_router._ws_clients.get(job_id, []) == []


def test_caption_broadcast_double_removal_of_dead_socket():
    """A dead socket removed twice concurrently must not raise.

    Issue #666: _run_pipeline gathers several _broadcast calls per batch;
    when two of them both mark the same dead client, the second
    `clients.remove(ws)` used to raise ValueError (the handler's finally
    removes it too), aborting the gather. Register a fake dead websocket
    (send_text raises) and call _broadcast concurrently twice with
    asyncio.gather: it must not raise and the socket is removed once.
    """

    class DeadWS:
        async def send_text(self, _msg):
            raise RuntimeError("socket gone")

    job_id = "job-ws-dead"
    dead = DeadWS()
    captions_router._ws_clients[job_id] = [dead]
    try:
        async def both():
            await asyncio.gather(
                captions_router._broadcast(job_id, "a", {}),
                captions_router._broadcast(job_id, "b", {}),
            )

        asyncio.run(both())
        assert captions_router._ws_clients[job_id] == []
    finally:
        captions_router._ws_clients.pop(job_id, None)


def test_caption_pipeline_survives_dying_browser(monkeypatch, sync_client):
    """One disconnected browser must not kill the whole scrape (issue #666).

    _broadcast fails on the dead socket mid-pipeline (raising for both
    concurrent batches); the gather and the pipeline run on and the CSV is
    still written.
    """
    import scraper.frame_extractor as fe
    import scraper.caption_extractor as ce
    import scraper.sentiment_analyzer as sa

    urls = [f"https://www.tiktok.com/@creator/video/{n}" for n in range(1, 8)]

    async def fake_list(url, max_videos, sort):
        return urls

    async def fake_thumb(url, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\xff\xd8\xff")
        return str(path)

    async def fake_caption(frame):
        return "a caption"

    async def fake_mood(caption):
        return "chill"

    monkeypatch.setattr(fe, "list_profile_videos", fake_list)
    monkeypatch.setattr(fe, "get_thumbnail", fake_thumb)
    monkeypatch.setattr(ce, "extract_caption", fake_caption)
    monkeypatch.setattr(sa, "analyze_mood", fake_mood)

    job_id = "job-ws-dead-2"
    broadcasts: list[str] = []

    async def flaky_broadcast(job_id_, event, data):
        broadcasts.append(event)
        if len(broadcasts) % 2 == 0:
            raise RuntimeError("browser disconnected")

    monkeypatch.setattr(captions_router, "_broadcast", flaky_broadcast)

    asyncio.run(
        captions_router._run_pipeline(
            job_id, "@creator", 7, "latest", "quick-test"
        )
    )

    csv_path = get_project_caption_dir("quick-test") / "creator" / "captions.csv"
    assert csv_path.exists(), "CSV must be written despite the dead socket"
    lines = csv_path.read_text().splitlines()
    assert len(lines) == 1 + len(urls)  # header + one row per video
    assert "all_complete" in broadcasts
    assert "error" not in broadcasts


# ── /history and /rename-batch endpoints ──────────────────────────────────


def test_caption_history_lists_batches(sync_client):
    sync_client.post("/api/projects", json={"name": "Hist Suite"})

    cdir = get_project_caption_dir("hist-suite") / "artistA"
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "captions.csv").write_text(
        "video_id,video_url,caption,mood,error\n"
        "1,https://tiktok.com/@a/video/1,first cap,hype,\n"
        "2,https://tiktok.com/@a/video/2,second cap,chill,\n",
        encoding="utf-8",
    )

    resp = sync_client.get("/api/captions/history", params={"project": "hist-suite"})
    assert resp.status_code == 200
    batches = resp.json()["batches"]
    assert len(batches) == 1
    b = batches[0]
    assert b["username"] == "artistA"
    assert b["caption_count"] == 2
    assert b["captions"][0]["mood"] == "hype"
    assert "first cap" in b["sample"]


def test_caption_history_empty_project(sync_client):
    sync_client.post("/api/projects", json={"name": "Hist Empty"})
    resp = sync_client.get("/api/captions/history", params={"project": "hist-empty"})
    assert resp.status_code == 200
    assert resp.json()["batches"] == []


def test_caption_rename_batch_happy_path(sync_client):
    sync_client.post("/api/projects", json={"name": "Ren Batch"})
    cdir = get_project_caption_dir("ren-batch") / "oldartist"
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "captions.csv").write_text("video_id,caption\n1,x\n", encoding="utf-8")

    resp = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": "ren-batch", "old_name": "oldartist", "new_name": "new artist"},
    )
    assert resp.status_code == 200
    assert resp.json()["renamed"] is True
    assert not (get_project_caption_dir("ren-batch") / "oldartist").exists()
    assert (get_project_caption_dir("ren-batch") / "new artist" / "captions.csv").exists()


# ── services/captions.py (load_captions / scan_project_captions) ───────────
#
# These power the burn + slideshow caption banks. Tested directly here because
# the router only exercises them indirectly.


def test_load_captions_filters_empty_and_keeps_fields(tmp_path):
    from services import captions as captions_svc

    csv_path = tmp_path / "captions.csv"
    csv_path.write_text(
        "video_id,video_url,caption,mood,error\n"
        "1,https://tiktok.com/@a/video/1,real caption,hype,\n"
        "2,https://tiktok.com/@a/video/2,,chill,\n"          # empty caption -> dropped
        "3,https://tiktok.com/@a/video/3,   ,chill,\n"        # whitespace-only -> dropped
        "4,https://tiktok.com/@a/video/4,  kept w/ space  ,sad,\n",
        encoding="utf-8",
    )

    caps = captions_svc.load_captions(csv_path)
    assert len(caps) == 2
    assert caps[0] == {
        "text": "real caption",
        "video_id": "1",
        "video_url": "https://tiktok.com/@a/video/1",
        "mood": "hype",
        # CSV lacks the newer columns -> they default to empty/0 (CAPTION_FIELDS).
        "creator": "",
        "sound_id": "",
        "song": "",
        "views": 0,
    }
    # text is stripped
    assert caps[1]["text"] == "kept w/ space"


def test_scan_project_captions_skips_dotdirs_and_missing_csv(sync_client):
    from services import captions as captions_svc

    sync_client.post("/api/projects", json={"name": "Scan Suite"})
    base = get_project_caption_dir("scan-suite")

    # Valid batch with one real + one empty caption row
    (base / "artistA").mkdir(parents=True, exist_ok=True)
    (base / "artistA" / "captions.csv").write_text(
        "video_id,video_url,caption,mood,error\n"
        "1,u1,good,hype,\n"
        "2,u2,,chill,\n",
        encoding="utf-8",
    )
    # Hidden dir -> skipped
    (base / ".hidden").mkdir(parents=True, exist_ok=True)
    (base / ".hidden" / "captions.csv").write_text(
        "video_id,caption\n1,nope\n", encoding="utf-8"
    )
    # Dir without a CSV -> skipped
    (base / "noCsv").mkdir(parents=True, exist_ok=True)

    sources = captions_svc.scan_project_captions("scan-suite")
    assert [s["username"] for s in sources] == ["artistA"]
    s = sources[0]
    assert s["count"] == 1  # empty caption filtered out
    assert s["captions"][0]["text"] == "good"
    # csv_path is relative to the project BASE_DIR (not absolute)
    assert not s["csv_path"].startswith("/")
    assert s["csv_path"].endswith("captions.csv")


def test_scan_project_captions_missing_project_returns_empty():
    from services import captions as captions_svc

    assert captions_svc.scan_project_captions("does-not-exist-xyz") == []


def test_load_captions_short_row_defaults_missing_columns_to_empty_strings(tmp_path):
    from services import captions as captions_svc

    csv_path = tmp_path / "captions.csv"
    csv_path.write_text(
        "caption,video_id,video_url,creator,sound_id,song,mood,views\n"
        "short row\n",
        encoding="utf-8",
    )

    caps = captions_svc.load_captions(csv_path)
    assert caps == [
        {
            "text": "short row",
            "video_id": "",
            "video_url": "",
            "creator": "",
            "sound_id": "",
            "song": "",
            "mood": "",
            "views": 0,
        }
    ]


def test_burn_captions_skips_unreadable_csvs(sync_client, caplog):
    import csv as csv_mod

    sync_client.post("/api/projects", json={"name": "Bad Csv Suite"})
    base = get_project_caption_dir("bad-csv-suite")

    # Good CSV
    (base / "good-artist").mkdir(parents=True, exist_ok=True)
    (base / "good-artist" / "captions.csv").write_text(
        "video_id,video_url,caption,mood\n"
        "1,https://tiktok.com/@g/video/1,surviving caption,hype\n",
        encoding="utf-8",
    )
    # Non-UTF-8 + NUL bytes (UnicodeDecodeError)
    (base / "bad-utf8").mkdir(parents=True, exist_ok=True)
    bad_utf8 = base / "bad-utf8" / "captions.csv"
    bad_utf8.write_bytes(b"\xff\xfe\x00")

    # Oversized CSV field (csv.Error across Python versions)
    (base / "bad-csv-err").mkdir(parents=True, exist_ok=True)
    bad_csv_err = base / "bad-csv-err" / "captions.csv"
    bad_csv_err.write_text(
        "video_id,caption\n1," + ("x" * (csv_mod.field_size_limit() + 1)) + "\n",
        encoding="utf-8",
    )

    # Directory named captions.csv (OSError / IsADirectoryError)
    (base / "bad-dir" / "captions.csv").mkdir(parents=True, exist_ok=True)

    with caplog.at_level("WARNING", logger="services.captions"):
        resp = sync_client.get("/api/burn/captions", params={"project": "bad-csv-suite"})

    assert resp.status_code == 200
    sources = resp.json()["sources"]
    assert [s["username"] for s in sources] == ["good-artist"]
    assert sources[0]["captions"][0]["text"] == "surviving caption"
    assert str(bad_utf8) in caplog.text
    assert str(bad_csv_err) in caplog.text
    assert str(base / "bad-dir" / "captions.csv") in caplog.text


def test_caption_rename_batch_validation_and_collisions(sync_client):
    sync_client.post("/api/projects", json={"name": "Ren Guard"})
    base = get_project_caption_dir("ren-guard")
    (base / "alpha").mkdir(parents=True, exist_ok=True)
    (base / "beta").mkdir(parents=True, exist_ok=True)

    # Missing fields -> 400
    r = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": "ren-guard", "old_name": "", "new_name": "x"},
    )
    assert r.status_code == 400

    # Path-traversal new_name sanitizes to empty -> 400
    r = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": "ren-guard", "old_name": "alpha", "new_name": "../"},
    )
    assert r.status_code == 400
    assert (base / "alpha").exists()

    # Unknown old_name -> 404
    r = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": "ren-guard", "old_name": "ghost", "new_name": "fresh"},
    )
    assert r.status_code == 404

    # Collision with existing batch -> 409
    r = sync_client.post(
        "/api/captions/rename-batch",
        json={"project": "ren-guard", "old_name": "alpha", "new_name": "beta"},
    )
    assert r.status_code == 409
    assert (base / "alpha").exists() and (base / "beta").exists()


def test_load_batch_meta_roundtrip_and_resilience(tmp_path):
    # Missing file -> None
    assert burn_router._load_batch_meta(tmp_path) is None

    # Valid round-trip via the atomic saver
    meta = {"batchId": "x-1", "count": 3}
    burn_router._save_batch_meta(tmp_path, meta)
    assert burn_router._load_batch_meta(tmp_path) == meta

    # Corrupt JSON -> None (atomic_load swallows JSONDecodeError)
    (tmp_path / "batch_meta.json").write_text("{not json", encoding="utf-8")
    assert burn_router._load_batch_meta(tmp_path) is None


def test_hosted_and_port_8002_burn_graphs_share_the_colour_renderer():
    import burn_server

    cc = {"brightness": -30, "contrast": 95, "saturation": 65}
    shared = burn_router.build_cc_filter(cc, scale="1080:1920")
    assert shared.startswith("format=rgba64le,")
    assert "ra=-0.475000" in shared
    assert burn_router._build_color_only_filter(cc) == shared
    assert burn_server._build_color_only_filter(cc) == shared
    assert shared in burn_router._build_filter_complex(cc)
    assert shared in burn_server.build_filter_complex(cc)


@pytest.mark.parametrize("use_render", [True, False])
def test_failed_burn_removes_partial_and_zip_refuses(sync_client, monkeypatch, use_render):
    from pathlib import Path

    sync_client.post("/api/projects", json={"name": "Partial Burn"})
    batch_id = "partial-batch"
    batch_dir = _seed_burn_batch("partial-burn", batch_id, {})
    output = batch_dir / "burned_000.mp4"

    def fail_copy(src, path):
        Path(path).write_bytes(b"truncated")
        assert not output.exists()
        assert not list(batch_dir.glob("burned_*.mp4"))
        raise OSError("disk full")

    async def fail_render(src, overlay, path, correction):
        fail_copy(src, path)

    monkeypatch.setattr(burn_router, "_burn_video", fail_render)
    monkeypatch.setattr(burn_router.shutil, "copy2", fail_copy)
    asyncio.run(burn_router._burn_background(
        batch_id, 0, "source.mp4", "overlay" if use_render else None,
        str(output), None, "source.mp4",
    ))
    assert not output.exists()
    assert list(batch_dir.iterdir()) == []
    assert burn_router._burn_jobs[batch_id][0]["status"] == "error"
    response = sync_client.get(
        f"/api/burn/zip/{batch_id}", params={"project": "partial-burn"}
    )
    assert response.status_code == 404
    assert response.json()["error"] == "No burned files in batch"


@pytest.mark.parametrize("use_render", [True, False])
def test_burn_publishes_only_on_success(monkeypatch, tmp_path, use_render):
    from pathlib import Path
    import threading

    tmp_path = tmp_path / "batch"
    tmp_path.mkdir()
    output = tmp_path / "burned_000.mp4"
    loop_thread = threading.get_ident()

    def write_output(path):
        assert Path(path).parent == tmp_path
        Path(path).write_bytes(b"complete")
        assert not output.exists()
        assert not list(tmp_path.glob("burned_*.mp4"))

    def copy(src, path):
        assert threading.get_ident() != loop_thread
        write_output(path)

    async def render(src, overlay, path, correction):
        write_output(path)

    monkeypatch.setattr(burn_router.shutil, "copy2", copy)
    monkeypatch.setattr(burn_router, "_burn_video", render)
    asyncio.run(burn_router._burn_background(
        "success-batch", 0, "source.mp4", "overlay" if use_render else None,
        str(output), None, "source.mp4",
    ))
    assert output.read_bytes() == b"complete"
    assert list(tmp_path.iterdir()) == [output]
    assert burn_router._burn_jobs["success-batch"][0]["status"] == "done"


@pytest.mark.parametrize("cancel", [False, True])
def test_burn_video_kills_and_reaps_on_timeout_or_cancel(monkeypatch, tmp_path, cancel):
    monkeypatch.setattr(burn_router.shutil, "which", lambda _: "/usr/bin/ffmpeg")
    monkeypatch.setattr(burn_router, "_BURN_TIMEOUT_SECONDS", 0.01)

    async def scenario():
        started = asyncio.Event()

        class Process:
            returncode = None
            killed = False
            reaped = False

            async def communicate(self):
                if self.killed:
                    self.returncode = -9
                    self.reaped = True
                    return b"", b""
                started.set()
                await asyncio.Future()

            def kill(self):
                self.killed = True

        process = Process()

        async def spawn(*args, **kwargs):
            return process

        monkeypatch.setattr(burn_router.asyncio, "create_subprocess_exec", spawn)
        task = asyncio.create_task(burn_router._burn_video(
            "source.mp4", None, str(tmp_path / "output.mp4")
        ))
        await started.wait()
        if cancel:
            task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else asyncio.TimeoutError):
            await task
        assert process.killed
        assert process.reaped

    asyncio.run(scenario())



def test_cancelled_copy_settles_before_cleanup(monkeypatch, tmp_path):
    from pathlib import Path
    import threading

    batch_dir = tmp_path / "batch"
    batch_dir.mkdir()
    output = batch_dir / "burned_000.mp4"
    started = threading.Event()
    finish = threading.Event()

    def copy(src, path):
        Path(path).write_bytes(b"partial")
        started.set()
        assert finish.wait(5)
        Path(path).write_bytes(b"finished after cancellation")

    monkeypatch.setattr(burn_router.shutil, "copy2", copy)

    async def scenario():
        task = asyncio.create_task(burn_router._burn_background(
            "cancelled-copy", 0, "source.mp4", None, str(output), None, "source.mp4"
        ))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert list(batch_dir.iterdir()) == []
    assert burn_router._burn_jobs["cancelled-copy"][0]["status"] == "error"


# ── symlinked batches and burned leaves ────────────────────────────────────
#
# `_is_safe_batch_id` keeps batch_id a single name, but mkdir, ffmpeg -y,
# glob('burned_*.mp4') and ZipFile.write all follow symlinks. A symlinked batch
# directory or a symlinked burned_000.mp4 leaf must be refused with a 400 and
# leave the outside target untouched.


def _seed_symlink_case(tmp_path, sync_client, name):
    """A project with a source video, plus an outside burned_000.mp4 target."""
    assert sync_client.post("/api/projects", json={"name": name}).status_code == 201
    slug = name.lower().replace(" ", "-")

    outside = tmp_path / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    outside_mp4 = outside / "burned_000.mp4"
    outside_mp4.write_bytes(b"outside bytes")

    video_dir = get_project_video_dir(slug)
    video_dir.mkdir(parents=True, exist_ok=True)
    (video_dir / "clip.mp4").write_bytes(b"source clip")

    burn_dir = get_project_burn_dir(slug)
    burn_dir.mkdir(parents=True, exist_ok=True)
    return slug, burn_dir, outside, outside_mp4


def test_burn_overlay_refuses_symlinked_batch_dir(tmp_path, sync_client):
    slug, burn_dir, outside, outside_mp4 = _seed_symlink_case(
        tmp_path, sync_client, "Burn Symlink Batch"
    )
    (burn_dir / "linked-batch").symlink_to(outside, target_is_directory=True)
    before = sorted(p.name for p in outside.iterdir())

    resp = sync_client.post(
        "/api/burn/overlay",
        json={
            "project": slug,
            "batchId": "linked-batch",
            "index": 0,
            "videoPath": "clip.mp4",
        },
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "Invalid batch id"
    assert outside_mp4.read_bytes() == b"outside bytes"
    assert sorted(p.name for p in outside.iterdir()) == before


def test_burn_overlay_refuses_symlinked_burned_leaf(tmp_path, sync_client):
    slug, burn_dir, outside, outside_mp4 = _seed_symlink_case(
        tmp_path, sync_client, "Burn Symlink Leaf"
    )
    batch_dir = burn_dir / "batch-link"
    batch_dir.mkdir()
    (batch_dir / "burned_000.mp4").symlink_to(outside_mp4)

    resp = sync_client.post(
        "/api/burn/overlay",
        json={
            "project": slug,
            "batchId": "batch-link",
            "index": 0,
            "videoPath": "clip.mp4",
        },
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "Invalid output path"
    assert outside_mp4.read_bytes() == b"outside bytes"
    assert (batch_dir / "burned_000.mp4").is_symlink()


def test_burn_zip_refuses_symlinked_batch_dir(tmp_path, sync_client):
    slug, burn_dir, outside, outside_mp4 = _seed_symlink_case(
        tmp_path, sync_client, "Burn Zip Symlink Batch"
    )
    (burn_dir / "linked-batch").symlink_to(outside, target_is_directory=True)

    resp = sync_client.get(
        "/api/burn/zip/linked-batch", params={"project": slug}
    )
    assert resp.status_code == 400
    assert resp.json()["error"] == "Invalid batch id"
    assert outside_mp4.read_bytes() == b"outside bytes"


def test_burn_zip_refuses_symlinked_burned_leaf(tmp_path, sync_client):
    slug, burn_dir, outside, outside_mp4 = _seed_symlink_case(
        tmp_path, sync_client, "Burn Zip Symlink Leaf"
    )
    batch_dir = burn_dir / "batch-link"
    batch_dir.mkdir()
    (batch_dir / "burned_000.mp4").symlink_to(outside_mp4)

    resp = sync_client.get("/api/burn/zip/batch-link", params={"project": slug})
    assert resp.status_code == 400
    assert resp.json()["error"] == "Unsafe path in batch"
    assert outside_mp4.read_bytes() == b"outside bytes"

# --- Tesseract caption noise filter (scraper.ocr_extractor._clean_ocr_text) ---


def _clean_ocr_text(text):
    from scraper.ocr_extractor import _clean_ocr_text as clean

    return clean(text)


@pytest.mark.parametrize(
    "noise",
    [
        "ab",  # under 3 characters
        "  x  ",  # under 3 characters once stripped
        "12:45 ###",  # digits and symbols only
        "@@@@@@ a",  # 1 letter in 8 characters
        "aaaa",  # one distinct character
        "abab abab",  # two distinct characters
        "a a a a",  # spaces do not count as a distinct character
    ],
)
def test_clean_ocr_text_drops_each_noise_shape(noise):
    assert _clean_ocr_text(noise) == ""


def test_clean_ocr_text_short_line_boundary():
    assert _clean_ocr_text("ab") == ""
    assert _clean_ocr_text("abc") == "abc"


def test_clean_ocr_text_alpha_ratio_boundary():
    # Fewer than 40% alphabetic is dropped; 40% and above is kept.
    assert _clean_ocr_text("ab!!!!") == ""  # 2/6
    assert _clean_ocr_text("abc!!!") == "abc!!!"  # 3/6
    assert _clean_ocr_text("ab!!!") == "ab!!!"  # 2/5, exactly 40%


def test_clean_ocr_text_distinct_character_boundary():
    assert _clean_ocr_text("aab aab") == ""  # two distinct non-space characters
    assert _clean_ocr_text("abc abc") == "abc abc"  # three distinct


def test_clean_ocr_text_collapses_repeated_spaces_and_strips():
    assert _clean_ocr_text("  hello     world  ") == "hello world"
    assert _clean_ocr_text("\n\n  keep   this \n\n") == "keep this"


def test_clean_ocr_text_keeps_multiline_caption_and_drops_noise_between():
    raw = "\n".join(
        [
            "when you finally   get it",
            "|",
            "@@@ ###",
            "aaaaaa",
            "   ",
            "and it was   worth it",
            "ok",
        ]
    )
    assert _clean_ocr_text(raw) == "when you finally get it\nand it was worth it"


@pytest.mark.parametrize("raw", ["", "   \n \n", "!!!\n..\nxx\n12 34 56"])
def test_clean_ocr_text_returns_empty_string_when_nothing_survives(raw):
    assert _clean_ocr_text(raw) == ""


# --- scraper.caption_extractor.extract_caption ---


def _rate_limit_error():
    import httpx
    from openai import RateLimitError

    request = httpx.Request("POST", "https://api.example.test/v1/chat/completions")
    response = httpx.Response(429, request=request)
    return RateLimitError("rate limited", response=response, body=None)


class _FakeCompletions:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    async def create(self, **kwargs):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome

        class _Message:
            content = outcome

        class _Choice:
            message = _Message()

        class _Resp:
            choices = [_Choice()]

        return _Resp()


class _FakeClient:
    def __init__(self, outcomes):
        self.chat = type("_Chat", (), {})()
        self.chat.completions = _FakeCompletions(outcomes)


def _install_caption_client(monkeypatch, outcomes, sleeps):
    from scraper import caption_extractor as ce

    client = _FakeClient(outcomes)
    monkeypatch.setattr(ce, "_get_client", lambda: client)

    async def fake_sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr(ce.asyncio, "sleep", fake_sleep)
    return client


def test_extract_caption_maps_no_caption_to_empty_string(monkeypatch):
    sleeps = []
    client = _install_caption_client(monkeypatch, ["NO_CAPTION"], sleeps)
    from scraper.caption_extractor import extract_caption

    result = asyncio.run(extract_caption(b"jpeg-bytes"))
    assert result == ""
    assert client.chat.completions.calls == 1
    assert sleeps == []


def test_extract_caption_returns_stripped_text(monkeypatch):
    sleeps = []
    _install_caption_client(monkeypatch, ["  line one\nline two  "], sleeps)
    from scraper.caption_extractor import extract_caption

    result = asyncio.run(extract_caption(b"jpeg-bytes"))
    assert result == "line one\nline two"
    assert sleeps == []


def test_extract_caption_retries_rate_limit_then_succeeds(monkeypatch):
    sleeps = []
    client = _install_caption_client(
        monkeypatch, [_rate_limit_error(), "  real caption  "], sleeps
    )
    from scraper.caption_extractor import extract_caption

    result = asyncio.run(extract_caption(b"jpeg-bytes"))
    assert result == "real caption"
    assert client.chat.completions.calls == 2
    assert sleeps == [2]


def test_extract_caption_raises_after_retries_exhausted(monkeypatch):
    sleeps = []
    client = _install_caption_client(
        monkeypatch, [_rate_limit_error() for _ in range(3)], sleeps
    )
    from openai import RateLimitError
    from scraper.caption_extractor import extract_caption

    with pytest.raises(RateLimitError):
        asyncio.run(extract_caption(b"jpeg-bytes", _max_retries=2))
    assert client.chat.completions.calls == 3
    assert sleeps == [2, 4]


# --- analyze_mood unit tests (issue #1034) -------------------------------
# Every pipeline test above stubs `analyze_mood` itself, so none of the
# function's own branches ran under test. These drive it directly with
# `_get_client` and `asyncio.sleep` monkeypatched: no network, no real wait.
# Named apart from the caption extractor's `_FakeClient` above: both fakes
# stand in for AsyncOpenAI, but they record calls in different places.


class _MoodMessage:
    def __init__(self, content):
        self.content = content


class _MoodChoice:
    def __init__(self, content):
        self.message = _MoodMessage(content)


class _MoodResponse:
    def __init__(self, content):
        self.choices = [_MoodChoice(content)]


class _MoodFakeClient:
    """Stands in for AsyncOpenAI: `client.chat.completions.create` is awaited.

    `replies` is consumed one per call; an exception instance is raised
    instead of returned.
    """

    def __init__(self, replies):
        self.chat = self
        self.completions = self
        self._replies = list(replies)
        self.calls = 0

    async def create(self, **kwargs):
        self.calls += 1
        reply = self._replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return _MoodResponse(reply)


def _patch_mood_client(monkeypatch, replies):
    import scraper.sentiment_analyzer as sa

    client = _MoodFakeClient(replies)
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(sa, "_get_client", lambda: client)
    monkeypatch.setattr(sa.asyncio, "sleep", fake_sleep)
    return client, sleeps


async def test_analyze_mood_accepts_markdown_fenced_json(monkeypatch):
    """A model that wraps its JSON in ```json fences still yields the tag."""
    import scraper.sentiment_analyzer as sa

    client, sleeps = _patch_mood_client(
        monkeypatch, ['```json\n{"mood": "hype"}\n```']
    )

    assert await sa.analyze_mood("we are SO back") == "hype"
    assert client.calls == 1
    assert sleeps == []


async def test_analyze_mood_unknown_tag_falls_back_to_chill(monkeypatch):
    """A well-formed answer naming a tag outside MOOD_TAGS is `chill`."""
    import scraper.sentiment_analyzer as sa

    client, sleeps = _patch_mood_client(monkeypatch, ['{"mood": "melancholy"}'])

    assert await sa.analyze_mood("a caption") == "chill"
    assert client.calls == 1
    assert sleeps == []


async def test_analyze_mood_malformed_json_falls_back_to_chill(monkeypatch):
    """Text that is not JSON gives `chill` on the first attempt, without retry."""
    import scraper.sentiment_analyzer as sa

    client, sleeps = _patch_mood_client(monkeypatch, ["not json at all"])

    assert await sa.analyze_mood("a caption") == "chill"
    assert client.calls == 1
    assert sleeps == []


async def test_analyze_mood_retries_rate_limit_then_succeeds(monkeypatch):
    """A RateLimitError on the first call waits once, then returns the mood."""
    import scraper.sentiment_analyzer as sa

    client, sleeps = _patch_mood_client(
        monkeypatch, [_rate_limit_error(), '{"mood": "sad"}']
    )

    assert await sa.analyze_mood("missing you") == "sad"
    assert client.calls == 2
    assert len(sleeps) == 1
    assert sleeps[0] == 2
