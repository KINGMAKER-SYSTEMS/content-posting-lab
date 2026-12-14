"""Tests for routers/clipper.py yt-dlp cookies management routes.

Covers POST /api/clipper/cookies, GET /api/clipper/cookies/status, and
DELETE /api/clipper/cookies with isolated RAILWAY_VOLUME_MOUNT_PATH,
YTDLP_COOKIES, and YTDLP_COOKIES_FILE environments.
"""

import base64
import tempfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import clipper
from scraper import frame_extractor as fe


MAX_COOKIES_BYTES = 2 * 1024 * 1024
VALID_NETSCAPE = (
    b"# Netscape HTTP Cookie File\n"
    b".tiktok.com\tTRUE\t/\tTRUE\t0\tsessionid\tabc123\n"
)
EXISTING_NETSCAPE = (
    b"# Netscape HTTP Cookie File\n"
    b".example.com\tTRUE\t/\tTRUE\t0\told\tkeep-me\n"
)


@pytest.fixture(autouse=True)
def cookies_env(monkeypatch, tmp_path):
    """Isolate env vars, CWD, tempdir, and cookies cache for every test."""
    volume_dir = tmp_path / "volume"
    cwd_dir = tmp_path / "cwd"
    temp_dir = tmp_path / "tmp"
    volume_dir.mkdir()
    cwd_dir.mkdir()
    temp_dir.mkdir()

    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(volume_dir))
    monkeypatch.delenv("YTDLP_COOKIES_FILE", raising=False)
    monkeypatch.delenv("YTDLP_COOKIES", raising=False)
    monkeypatch.setattr(tempfile, "tempdir", str(temp_dir))
    monkeypatch.chdir(cwd_dir)

    fe.reset_cookies_cache()
    try:
        yield {
            "volume_dir": volume_dir,
            "volume_cookies": volume_dir / "cookies.txt",
            "cwd_dir": cwd_dir,
            "cwd_cookies": cwd_dir / "cookies.txt",
            "temp_dir": temp_dir,
        }
    finally:
        fe.reset_cookies_cache()


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(clipper.router, prefix="/api/clipper")
    return TestClient(app)


def _upload(client: TestClient, content: bytes, filename: str = "cookies.txt"):
    return client.post(
        "/api/clipper/cookies",
        files={"file": (filename, content, "text/plain")},
    )


# ── POST /api/clipper/cookies (upload) ───────────────────────────────


def test_upload_writes_atomically_resets_cache_and_leaves_no_tmp(
    client, cookies_env, monkeypatch
):
    # Prime the cache with a CWD cookies.txt so we can verify that uploading
    # to the volume resets the cache and a subsequent get_cookies_path()
    # switches from CWD to the new volume file.
    cwd_cookies = cookies_env["cwd_cookies"]
    cwd_cookies.write_bytes(EXISTING_NETSCAPE)
    assert fe.get_cookies_path() == Path("cookies.txt")

    dest = cookies_env["volume_cookies"]
    expected_tmp = dest.with_suffix(".txt.tmp")

    replace_calls: list[tuple[Path, Path, bytes]] = []
    real_replace = Path.replace

    def spy_replace(self: Path, target):
        replace_calls.append((self, Path(target), self.read_bytes()))
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", spy_replace)

    reset_calls = 0
    real_reset = fe.reset_cookies_cache

    def spy_reset():
        nonlocal reset_calls
        reset_calls += 1
        return real_reset()

    monkeypatch.setattr(fe, "reset_cookies_cache", spy_reset)

    resp = _upload(client, VALID_NETSCAPE)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "ok": True,
        "path": str(dest),
        "size_bytes": len(VALID_NETSCAPE),
    }

    assert dest.read_bytes() == VALID_NETSCAPE
    assert not expected_tmp.exists()
    assert replace_calls == [(expected_tmp, dest, VALID_NETSCAPE)]
    assert reset_calls == 1
    assert fe._cookies_path is None

    # Second get_cookies_path() now resolves to the newly uploaded volume file.
    resolved = fe.get_cookies_path()
    assert resolved == dest
    assert resolved.read_bytes() == VALID_NETSCAPE


def test_upload_overwrites_existing_volume_cookies(client, cookies_env):
    dest = cookies_env["volume_cookies"]
    dest.write_bytes(EXISTING_NETSCAPE)
    assert fe.get_cookies_path() == dest

    resp = _upload(client, VALID_NETSCAPE)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "ok": True,
        "path": str(dest),
        "size_bytes": len(VALID_NETSCAPE),
    }
    assert dest.read_bytes() == VALID_NETSCAPE
    assert not dest.with_suffix(".txt.tmp").exists()
    assert fe._cookies_path is None
    assert fe.get_cookies_path() == dest


@pytest.mark.parametrize(
    "payload",
    [
        b"  # Netscape HTTP Cookie File\n",
        b".tiktok.com\tTRUE\t/\tTRUE\t0\tsid\tvalue\n",
    ],
    ids=["leading-comment-no-tabs", "tab-separated-no-comment"],
)
def test_upload_accepts_comment_only_or_tab_separated_cookies(
    client, cookies_env, payload
):
    resp = _upload(client, payload)
    assert resp.status_code == 200, resp.text
    dest = cookies_env["volume_cookies"]
    assert dest.read_bytes() == payload
    assert resp.json()["size_bytes"] == len(payload)
    assert not dest.with_suffix(".txt.tmp").exists()


def test_upload_exact_2mib_boundary_accepted_and_over_2mib_rejected(
    client, cookies_env
):
    dest = cookies_env["volume_cookies"]
    header = b"# Netscape HTTP Cookie File\n"

    exact_payload = header + b"a" * (MAX_COOKIES_BYTES - len(header))
    assert len(exact_payload) == MAX_COOKIES_BYTES

    ok_resp = _upload(client, exact_payload)
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["size_bytes"] == MAX_COOKIES_BYTES
    assert dest.read_bytes() == exact_payload
    assert not dest.with_suffix(".txt.tmp").exists()

    oversize_payload = header + b"b" * (MAX_COOKIES_BYTES + 1 - len(header))
    assert len(oversize_payload) == MAX_COOKIES_BYTES + 1

    err_resp = _upload(client, oversize_payload)
    assert err_resp.status_code == 400
    assert "2MB" in err_resp.json()["detail"]
    # Rejected oversize upload must not replace the existing cookies.txt.
    assert dest.read_bytes() == exact_payload
    assert not dest.with_suffix(".txt.tmp").exists()


@pytest.mark.parametrize(
    ("payload", "expected_detail_fragment"),
    [
        (b"", "Empty file"),
        (
            b"# Netscape\n" + b"x" * (MAX_COOKIES_BYTES + 1 - len(b"# Netscape\n")),
            "2MB",
        ),
        (b"# Netscape\n\xff\xfe\x80", "UTF-8"),
        (b"plain text without tabs or leading hash\nstill # not leading\n", "Netscape"),
    ],
    ids=["empty", "over-2mib", "non-utf8", "neither-tab-nor-leading-hash"],
)
def test_upload_rejections_return_400_and_preserve_existing_file(
    client, cookies_env, payload, expected_detail_fragment
):
    dest = cookies_env["volume_cookies"]
    dest.write_bytes(EXISTING_NETSCAPE)
    assert fe.get_cookies_path() == dest

    resp = _upload(client, payload)
    assert resp.status_code == 400
    assert expected_detail_fragment in resp.json()["detail"]
    assert dest.read_bytes() == EXISTING_NETSCAPE
    assert not dest.with_suffix(".txt.tmp").exists()


# ── GET /api/clipper/cookies/status ──────────────────────────────────


def test_status_when_unconfigured(client, cookies_env):
    resp = client.get("/api/clipper/cookies/status")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "configured": False,
        "source": None,
        "path": None,
        "size_bytes": 0,
        "volume_path": str(cookies_env["volume_cookies"]),
        "volume_writable": True,
    }


def test_status_source_env_ytdlp_cookies_file(
    client, cookies_env, monkeypatch, tmp_path
):
    explicit = tmp_path / "explicit-cookies.txt"
    explicit.write_bytes(VALID_NETSCAPE)
    # Put lower-priority sources in place too to verify precedence.
    cookies_env["volume_cookies"].write_bytes(EXISTING_NETSCAPE)
    cookies_env["cwd_cookies"].write_bytes(EXISTING_NETSCAPE)
    monkeypatch.setenv(
        "YTDLP_COOKIES", base64.b64encode(EXISTING_NETSCAPE).decode("ascii")
    )
    monkeypatch.setenv("YTDLP_COOKIES_FILE", str(explicit))

    resp = client.get("/api/clipper/cookies/status")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["configured"] is True
    assert body["source"] == "env:YTDLP_COOKIES_FILE"
    assert body["path"] == str(explicit)
    assert body["size_bytes"] == len(VALID_NETSCAPE)
    assert body["volume_path"] == str(cookies_env["volume_cookies"])
    assert body["volume_writable"] is True


def test_status_source_env_ytdlp_cookies_base64(client, cookies_env, monkeypatch):
    cookies_env["volume_cookies"].write_bytes(EXISTING_NETSCAPE)
    cookies_env["cwd_cookies"].write_bytes(EXISTING_NETSCAPE)
    encoded = base64.b64encode(VALID_NETSCAPE).decode("ascii")
    monkeypatch.setenv("YTDLP_COOKIES", encoded)

    resp = client.get("/api/clipper/cookies/status")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["configured"] is True
    assert body["source"] == "env:YTDLP_COOKIES"
    assert body["size_bytes"] == len(VALID_NETSCAPE)
    resolved = Path(body["path"])
    assert resolved.parent == cookies_env["temp_dir"]
    assert resolved.name.startswith("ytdlp_cookies_")
    assert resolved.read_bytes() == VALID_NETSCAPE


def test_status_source_volume(client, cookies_env):
    cookies_env["cwd_cookies"].write_bytes(EXISTING_NETSCAPE)
    cookies_env["volume_cookies"].write_bytes(VALID_NETSCAPE)

    resp = client.get("/api/clipper/cookies/status")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "configured": True,
        "source": "volume",
        "path": str(cookies_env["volume_cookies"]),
        "size_bytes": len(VALID_NETSCAPE),
        "volume_path": str(cookies_env["volume_cookies"]),
        "volume_writable": True,
    }


def test_status_source_cwd(client, cookies_env):
    cookies_env["cwd_cookies"].write_bytes(VALID_NETSCAPE)

    resp = client.get("/api/clipper/cookies/status")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "configured": True,
        "source": "cwd",
        "path": "cookies.txt",
        "size_bytes": len(VALID_NETSCAPE),
        "volume_path": str(cookies_env["volume_cookies"]),
        "volume_writable": True,
    }


# ── DELETE /api/clipper/cookies ──────────────────────────────────────


def test_delete_when_missing_returns_deleted_false(client, cookies_env):
    resp = client.delete("/api/clipper/cookies")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"ok": True, "deleted": False}
    assert not cookies_env["volume_cookies"].exists()


def test_delete_removes_volume_file_and_resets_cache(client, cookies_env):
    dest = cookies_env["volume_cookies"]
    upload_resp = _upload(client, VALID_NETSCAPE)
    assert upload_resp.status_code == 200
    assert fe.get_cookies_path() == dest

    del_resp = client.delete("/api/clipper/cookies")
    assert del_resp.status_code == 200, del_resp.text
    assert del_resp.json() == {"ok": True, "deleted": True}
    assert not dest.exists()
    assert fe._cookies_path is None
    assert fe.get_cookies_path() is None

    status_resp = client.get("/api/clipper/cookies/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["configured"] is False
    assert status_resp.json()["source"] is None


def test_delete_does_not_affect_env_cookies_source(
    client, cookies_env, monkeypatch, tmp_path
):
    explicit = tmp_path / "env-cookies.txt"
    explicit.write_bytes(VALID_NETSCAPE)
    monkeypatch.setenv("YTDLP_COOKIES_FILE", str(explicit))
    cookies_env["volume_cookies"].write_bytes(EXISTING_NETSCAPE)

    del_resp = client.delete("/api/clipper/cookies")
    assert del_resp.status_code == 200, del_resp.text
    assert del_resp.json() == {"ok": True, "deleted": True}
    assert not cookies_env["volume_cookies"].exists()
    assert explicit.read_bytes() == VALID_NETSCAPE

    status_resp = client.get("/api/clipper/cookies/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["source"] == "env:YTDLP_COOKIES_FILE"
    assert status_resp.json()["path"] == str(explicit)
