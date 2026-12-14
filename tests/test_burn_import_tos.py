"""Tests for /api/burn/import-tos validation, non-blocking execution, views coercion, and atomic CSV writes."""

import asyncio
import csv
import os
import threading

import pytest
import requests

import app as app_module
from routers.burn import import_tos_captions


TOKEN = "server-only-control-plane-token"
PROJECT = "tos-import-test"
URL = "/api/burn/import-tos"


def _configure_env(monkeypatch):
    monkeypatch.setattr(app_module, "_APP_API_KEY", None)
    monkeypatch.delenv("APP_API_KEY", raising=False)
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    monkeypatch.setenv("SUPABASE_URL", "https://supabase.invalid")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "test-service-key")


@pytest.mark.parametrize(
    "bad_project",
    [
        "../x",
        "_post_render",
        "control_plane_generated",
        "a/b",
        "a\\b",
        "",
        "!!!",
        "...",
    ],
)
def test_import_rejects_invalid_project_before_fetching(
    sync_client, monkeypatch, isolated_projects_root, bad_project
):
    _configure_env(monkeypatch)
    before = set(isolated_projects_root.iterdir())
    called = []

    def forbidden(*_args, **_kwargs):
        called.append(True)
        raise AssertionError("requests.get must not be called for an invalid project")

    monkeypatch.setattr(requests, "get", forbidden)

    response = sync_client.post(
        URL,
        params={"project": bad_project},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert response.status_code == 400
    assert "error" in response.json()
    assert called == []
    assert set(isolated_projects_root.iterdir()) == before


def test_import_coerces_fractional_and_malformed_views(
    sync_client, monkeypatch, isolated_projects_root
):
    _configure_env(monkeypatch)

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [
                {
                    "text_raw": "Fractional views",
                    "username": "@alpha",
                    "video_url": "https://www.tiktok.com/@alpha/video/111",
                    "views": "12.5",
                    "sound_id": "s1",
                    "song_title": "Song One",
                    "campaign_slug": "camp-one",
                },
                {
                    "text_raw": "Comma views",
                    "username": "@beta",
                    "video_url": "https://www.tiktok.com/@beta/video/222",
                    "views": "1,250",
                    "sound_id": "s1",
                    "song_title": "Song One",
                    "campaign_slug": "camp-one",
                },
                {
                    "text_raw": "Float views",
                    "username": "@gamma",
                    "video_url": "https://www.tiktok.com/@gamma/video/333",
                    "views": 99.9,
                    "sound_id": "s1",
                    "song_title": "Song One",
                    "campaign_slug": "camp-one",
                },
                {
                    "text_raw": "Malformed views",
                    "username": "@delta",
                    "video_url": "https://www.tiktok.com/@delta/video/444",
                    "views": "not-a-number",
                    "sound_id": "s1",
                    "song_title": "Song One",
                    "campaign_slug": "camp-one",
                },
                {
                    "text_raw": "Non-finite views",
                    "username": "@eps",
                    "video_url": "https://www.tiktok.com/@eps/video/555",
                    "views": "nan",
                    "sound_id": "s1",
                    "song_title": "Song One",
                    "campaign_slug": "camp-one",
                },
                {
                    "text_raw": "Bool views",
                    "username": "@zeta",
                    "video_url": "https://www.tiktok.com/@zeta/video/666",
                    "views": True,
                    "sound_id": "s1",
                    "song_title": "Song One",
                    "campaign_slug": "camp-one",
                },
            ]

    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: Response())

    response = sync_client.post(
        URL,
        params={"project": PROJECT},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["imported"] == 1
    assert body["total_captions"] == 6

    csv_path = isolated_projects_root / PROJECT / "captions" / "tos-camp-one" / "captions.csv"
    assert csv_path.exists()
    with open(csv_path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))

    assert [r["views"] for r in rows] == ["1250", "99", "12", "0", "0", "0"]
    by_caption = {r["caption"]: r["views"] for r in rows}
    assert by_caption["Fractional views"] == "12"
    assert by_caption["Comma views"] == "1250"
    assert by_caption["Float views"] == "99"
    assert by_caption["Malformed views"] == "0"
    assert by_caption["Non-finite views"] == "0"
    assert by_caption["Bool views"] == "0"


def test_import_does_not_block_event_loop(monkeypatch, isolated_projects_root):
    _configure_env(monkeypatch)

    fetch_started = threading.Event()
    allow_finish = threading.Event()
    fetch_thread_id: list[int] = []
    main_thread_id = threading.get_ident()

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [
                {
                    "text_raw": "Async friendly caption",
                    "username": "@creator",
                    "video_url": "https://www.tiktok.com/@creator/video/777",
                    "views": "12.5",
                    "sound_id": "s2",
                    "song_title": "Async Song",
                    "campaign_slug": "async-camp",
                }
            ]

    def blocking_get(*_args, **_kwargs):
        fetch_thread_id.append(threading.get_ident())
        fetch_started.set()
        assert allow_finish.wait(timeout=5.0), "event loop was blocked; peer coroutine never ran"
        return Response()

    monkeypatch.setattr(requests, "get", blocking_get)

    async def _run():
        peer_ticks = 0

        async def peer_coroutine():
            nonlocal peer_ticks
            while not fetch_started.is_set():
                await asyncio.sleep(0.005)
            for _ in range(5):
                peer_ticks += 1
                await asyncio.sleep(0.005)
            allow_finish.set()

        import_task = asyncio.create_task(
            import_tos_captions(project=PROJECT, authorization=f"Bearer {TOKEN}")
        )
        peer_task = asyncio.create_task(peer_coroutine())
        result, _ = await asyncio.gather(import_task, peer_task)
        return result, peer_ticks

    result, peer_ticks = asyncio.run(_run())
    assert peer_ticks == 5
    assert fetch_thread_id and fetch_thread_id[0] != main_thread_id
    assert result["imported"] == 1
    assert result["total_captions"] == 1
    csv_path = isolated_projects_root / PROJECT / "captions" / "tos-async-camp" / "captions.csv"
    assert csv_path.exists()


def test_import_writes_csv_atomically_and_cleans_up_on_replace_failure(
    sync_client, monkeypatch, isolated_projects_root
):
    _configure_env(monkeypatch)

    src_dir = isolated_projects_root / PROJECT / "captions" / "tos-atomic-camp"
    src_dir.mkdir(parents=True, exist_ok=True)
    dest = src_dir / "captions.csv"
    dest.write_text("existing-csv-bytes\n", encoding="utf-8")

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return [
                {
                    "text_raw": "Fresh caption",
                    "username": "@creator",
                    "video_url": "https://www.tiktok.com/@creator/video/888",
                    "views": 42,
                    "sound_id": "s3",
                    "song_title": "Atomic Song",
                    "campaign_slug": "atomic-camp",
                }
            ]

    monkeypatch.setattr(requests, "get", lambda *_args, **_kwargs: Response())

    real_replace = os.replace
    replace_calls: list[tuple[str, str]] = []

    def tracking_replace(src, dst):
        replace_calls.append((str(src), str(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", tracking_replace)

    response = sync_client.post(
        URL,
        params={"project": PROJECT},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert response.status_code == 200
    assert len(replace_calls) == 1
    tmp_src, final_dst = replace_calls[0]
    assert final_dst == str(dest)
    assert tmp_src != final_dst
    assert os.path.dirname(tmp_src) == str(src_dir)
    assert [p.name for p in src_dir.iterdir()] == ["captions.csv"]

    # If os.replace fails on a later write, the existing CSV stays intact and no temp file remains.
    existing_before_failure = dest.read_text(encoding="utf-8")

    def failing_replace(_src, _dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        asyncio.run(import_tos_captions(project=PROJECT, authorization=f"Bearer {TOKEN}"))

    assert dest.read_text(encoding="utf-8") == existing_before_failure
    assert [p.name for p in src_dir.iterdir()] == ["captions.csv"]


def test_import_redacts_secrets_from_supabase_fetch_errors(
    sync_client, monkeypatch, isolated_projects_root
):
    _configure_env(monkeypatch)
    long_key = "K" * 40

    def failing_get(*_args, **_kwargs):
        raise RuntimeError(
            "GET https://user:pw@supabase.invalid/rest/v1/tos_captions?apikey=secret99#frag "
            f"failed with Bearer super-secret-bearer token=tok123 test-service-key {long_key}"
        )

    monkeypatch.setattr(requests, "get", failing_get)

    response = sync_client.post(
        URL,
        params={"project": PROJECT},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert response.status_code == 502
    error_text = response.json()["error"]
    for leaked in (
        "user:pw",
        "apikey=secret99",
        "#frag",
        "super-secret-bearer",
        "tok123",
        "test-service-key",
        long_key,
    ):
        assert leaked not in error_text
