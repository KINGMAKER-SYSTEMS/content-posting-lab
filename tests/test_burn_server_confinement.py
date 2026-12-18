"""Port-8002 burn_server path confinement (batchId / videoPath / zip batch id).

burn_server is unauthenticated, so these checks are the only guard: a refused
request must create no file or directory outside BURN_DIR and run no copy/ffmpeg.
"""

import pytest
from fastapi.testclient import TestClient

import burn_server


@pytest.fixture
def env(tmp_path, monkeypatch):
    video_dir = tmp_path / "output"
    burn_dir = tmp_path / "burn_output"
    video_dir.mkdir()
    burn_dir.mkdir()
    (video_dir / "clip.mp4").write_bytes(b"clip-bytes")
    secret = tmp_path / "secret.txt"
    secret.write_text("secret", encoding="utf-8")
    (video_dir / "link.mp4").symlink_to(secret)
    monkeypatch.setattr(burn_server, "VIDEO_DIR", video_dir)
    monkeypatch.setattr(burn_server, "BURN_DIR", burn_dir)
    return tmp_path, video_dir, burn_dir


@pytest.fixture
def client(env):
    return TestClient(burn_server.app)


def _snapshot(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def _post(client, **over):
    body = {"batchId": "b1", "index": 0, "videoPath": "clip.mp4"}
    body.update(over)
    return client.post("/api/burn-overlay", json=body)


def test_normal_relative_video_path_still_burns(client, env):
    _, _, burn_dir = env
    r = _post(client)
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert (burn_dir / "b1" / "burned_000.mp4").read_bytes() == b"clip-bytes"


def test_nested_relative_video_path_still_burns(client, env):
    _, video_dir, burn_dir = env
    (video_dir / "sub").mkdir()
    (video_dir / "sub" / "n.mp4").write_bytes(b"nested")
    assert _post(client, videoPath="sub/n.mp4").status_code == 200
    assert (burn_dir / "b1" / "burned_000.mp4").read_bytes() == b"nested"


@pytest.mark.parametrize(
    "video_path",
    ["ABS", "../secret.txt", "sub/../../secret.txt", "link.mp4", "", ".", None, 5],
)
def test_bad_video_path_refused(client, env, video_path):
    tmp_path, _, burn_dir = env
    if video_path == "ABS":
        video_path = str(tmp_path / "secret.txt")
    before = _snapshot(tmp_path)
    r = _post(client, videoPath=video_path)
    assert r.status_code == 400
    assert r.json()["ok"] is False
    assert _snapshot(tmp_path) == before
    assert not (burn_dir / "b1").exists()


@pytest.mark.parametrize(
    "batch_id", ["../escape", "a/b", "..", ".hidden", "a\\b", "", None, 7]
)
def test_bad_batch_id_refused(client, env, batch_id):
    tmp_path, _, _ = env
    before = _snapshot(tmp_path)
    r = _post(client, batchId=batch_id)
    assert r.status_code == 400
    assert _snapshot(tmp_path) == before
    assert not (tmp_path / "escape").exists()


def test_symlinked_batch_dir_refused(client, env):
    tmp_path, _, burn_dir = env
    outside = tmp_path / "outside"
    outside.mkdir()
    (burn_dir / "evil").symlink_to(outside, target_is_directory=True)
    assert _post(client, batchId="evil").status_code == 400
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("batch_id", ["%2e%2e", "..%2fescape", "a%2fb", "%2ehidden"])
def test_zip_batch_id_traversal_refused(client, env, batch_id):
    tmp_path, _, _ = env
    (tmp_path / "burned_000.mp4").write_bytes(b"outside")
    before = _snapshot(tmp_path)
    r = client.get(f"/api/burn-zip/{batch_id}")
    # 400 from the helper; a slash-bearing id may not even match the route (404).
    assert r.status_code in (400, 404)
    assert _snapshot(tmp_path) == before


def test_zip_dotdot_is_400(client, env):
    tmp_path, _, _ = env
    (tmp_path / "burned_000.mp4").write_bytes(b"outside")
    assert client.get("/api/burn-zip/%2e%2e").status_code == 400
    assert not list(tmp_path.glob("*.zip"))


def test_zip_normal_batch_still_works(client, env):
    assert _post(client).status_code == 200
    r = client.get("/api/burn-zip/b1")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"


def test_ws_burn_refuses_escaping_video_paths(client, env):
    tmp_path, _, burn_dir = env
    pairs = [
        {"videoPath": str(tmp_path / "secret.txt")},
        {"videoPath": "../secret.txt"},
        {"videoPath": "link.mp4"},
        {"videoPath": "clip.mp4"},
    ]
    with client.websocket_connect("/ws/burn") as ws:
        ws.send_json({"pairs": pairs})
        while True:
            msg = ws.receive_json()
            if msg["event"] == "complete":
                break
    oks = [r["ok"] for r in msg["results"]]
    assert oks == [False, False, False, True]
    outs = sorted(p.name for p in (burn_dir / msg["batchId"]).iterdir())
    assert outs == ["burned_003.mp4"]
    assert not (tmp_path / "burned_000.mp4").exists()


@pytest.mark.parametrize("overlay", [False, True])
def test_overlay_symlinked_output_refused(client, env, monkeypatch, overlay):
    tmp_path, _, burn_dir = env
    calls = []

    async def fake_burn(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(burn_server, "burn_video", fake_burn)
    sentinel = tmp_path / "sentinel.mp4"
    sentinel.write_bytes(b"sentinel")
    (burn_dir / "b1").mkdir()
    (burn_dir / "b1" / "burned_000.mp4").symlink_to(sentinel)
    over = {"overlayPng": "AAAA"} if overlay else {}
    r = _post(client, **over)
    assert r.status_code == 400
    assert r.json()["ok"] is False
    assert sentinel.read_bytes() == b"sentinel"
    assert calls == []


def test_overlay_dangling_symlink_output_refused(client, env):
    tmp_path, _, burn_dir = env
    (burn_dir / "b1").mkdir()
    target = tmp_path / "new-outside.mp4"
    (burn_dir / "b1" / "burned_000.mp4").symlink_to(target)
    assert _post(client).status_code == 400
    assert not target.exists()


def test_zip_symlinked_member_refused(client, env):
    tmp_path, _, burn_dir = env
    assert _post(client).status_code == 200
    sentinel = tmp_path / "secret-member.mp4"
    sentinel.write_bytes(b"outside-bytes")
    member = burn_dir / "b1" / "burned_000.mp4"
    member.unlink()
    member.symlink_to(sentinel)
    before = _snapshot(tmp_path)
    r = client.get("/api/burn-zip/b1")
    assert r.status_code == 400
    assert _snapshot(tmp_path) == before
    assert sentinel.read_bytes() == b"outside-bytes"
    assert not (burn_dir / "b1" / "b1.zip").exists()


def test_zip_symlinked_archive_destination_refused(client, env):
    tmp_path, _, burn_dir = env
    assert _post(client).status_code == 200
    outside = tmp_path / "outside.zip"
    outside.write_bytes(b"sentinel-zip")
    (burn_dir / "b1" / "b1.zip").symlink_to(outside)
    r = client.get("/api/burn-zip/b1")
    assert r.status_code == 400
    assert outside.read_bytes() == b"sentinel-zip"


class _FixedUuid:
    hex = "feedface1234"


def _ws_burn_msg(client, pairs):
    with client.websocket_connect("/ws/burn") as ws:
        ws.send_json({"pairs": pairs})
        while True:
            msg = ws.receive_json()
            if msg["event"] in ("complete", "error"):
                return msg


@pytest.mark.parametrize("overlay", [False, True])
def test_ws_burn_symlinked_output_refused(client, env, monkeypatch, overlay):
    tmp_path, _, burn_dir = env
    calls = []

    async def fake_burn(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(burn_server, "burn_video", fake_burn)
    monkeypatch.setattr(burn_server.uuid, "uuid4", lambda: _FixedUuid())
    sentinel = tmp_path / "sentinel.mp4"
    sentinel.write_bytes(b"sentinel")
    (burn_dir / "feedface").mkdir()
    (burn_dir / "feedface" / "burned_000.mp4").symlink_to(sentinel)
    pair = {"videoPath": "clip.mp4"}
    if overlay:
        pair["overlayPng"] = "AAAA"
    msg = _ws_burn_msg(client, [pair])
    assert [r["ok"] for r in msg["results"]] == [False]
    assert msg["successCount"] == 0
    assert sentinel.read_bytes() == b"sentinel"
    assert calls == []


def test_ws_burn_dangling_symlink_output_refused(client, env, monkeypatch):
    tmp_path, _, burn_dir = env
    monkeypatch.setattr(burn_server.uuid, "uuid4", lambda: _FixedUuid())
    target = tmp_path / "new-outside.mp4"
    (burn_dir / "feedface").mkdir()
    (burn_dir / "feedface" / "burned_000.mp4").symlink_to(target)
    msg = _ws_burn_msg(client, [{"videoPath": "clip.mp4"}])
    assert [r["ok"] for r in msg["results"]] == [False]
    assert not target.exists()


def test_ws_burn_symlinked_batch_dir_refused(client, env, monkeypatch):
    tmp_path, _, burn_dir = env
    monkeypatch.setattr(burn_server.uuid, "uuid4", lambda: _FixedUuid())
    outside = tmp_path / "outside-batch"
    outside.mkdir()
    (burn_dir / "feedface").symlink_to(outside)
    msg = _ws_burn_msg(client, [{"videoPath": "clip.mp4"}])
    assert msg["event"] == "error"
    assert list(outside.iterdir()) == []
