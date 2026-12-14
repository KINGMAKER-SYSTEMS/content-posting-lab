"""API tests for the Telegram sound library and page-playlist routes.

Covers routers/telegram.py:

  * POST/PUT/DELETE /api/telegram/sounds[/{id}], DELETE /sounds/all
  * PUT/DELETE /pages/{id}/playlist, POST/DELETE /pages/{id}/playlist/songs
  * GET /pages/{id}/playlist and GET /playlists

and the services/telegram.py helpers behind them (`remove_sound`,
`clear_all_sounds`, `update_sound`, `remove_song_from_page`,
`clear_page_playlist`, `get_all_page_playlists`).

State lives in a throwaway telegram_config.json, as in test_telegram_api.py.
"""

import pytest

from services import json_store
from services import telegram as tg

BASE = "/api/telegram"


@pytest.fixture(autouse=True)
def isolate_config(monkeypatch, tmp_path):
    monkeypatch.setattr(tg, "CONFIG_PATH", tmp_path / "telegram_config.json")
    monkeypatch.setattr(json_store, "_LOCKS", {})
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    tg.save_config(tg._empty_config())
    yield


def _add(client, label="song", url="https://example.com/s"):
    response = client.post(f"{BASE}/sounds", json={"url": url, "label": label})
    assert response.status_code == 200
    return response.json()


def _raw_playlists():
    return tg.load_config().get("page_playlists", {})


# ── sound CRUD ──────────────────────────────────────────────────────────────


def test_create_sound_returns_active_entry_and_lists_it(sync_client):
    sound = _add(sync_client, label="A", url="https://x/a")
    assert sound["label"] == "A"
    assert sound["url"] == "https://x/a"
    assert sound["active"] is True
    assert sound["id"]

    listed = sync_client.get(f"{BASE}/sounds").json()
    assert [s["id"] for s in listed] == [sound["id"]]


def test_list_sounds_active_only_flag(sync_client):
    on = _add(sync_client, label="on")
    off = _add(sync_client, label="off")
    assert sync_client.put(
        f"{BASE}/sounds/{off['id']}", json={"active": False}
    ).status_code == 200

    active = sync_client.get(f"{BASE}/sounds").json()
    assert [s["id"] for s in active] == [on["id"]]
    everything = sync_client.get(f"{BASE}/sounds", params={"active_only": "false"}).json()
    assert {s["id"] for s in everything} == {on["id"], off["id"]}


def test_delete_sound_removes_it_and_unknown_is_404(sync_client):
    keep = _add(sync_client, label="keep")
    gone = _add(sync_client, label="gone")

    response = sync_client.delete(f"{BASE}/sounds/{gone['id']}")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert [s["id"] for s in tg.list_sounds(active_only=False)] == [keep["id"]]

    again = sync_client.delete(f"{BASE}/sounds/{gone['id']}")
    assert again.status_code == 404
    assert again.json()["detail"] == "Sound not found"
    assert sync_client.delete(f"{BASE}/sounds/nope").status_code == 404


def test_delete_all_sounds_reports_count_and_is_repeatable(sync_client):
    _add(sync_client, label="a")
    _add(sync_client, label="b")

    first = sync_client.delete(f"{BASE}/sounds/all")
    assert first.status_code == 200
    assert first.json() == {"ok": True, "removed": 2}
    assert tg.list_sounds(active_only=False) == []

    second = sync_client.delete(f"{BASE}/sounds/all")
    assert second.json() == {"ok": True, "removed": 0}


def test_delete_all_route_is_not_shadowed_by_sound_id_route(sync_client):
    """`/sounds/all` must hit the wipe route, not delete a sound named "all"."""
    _add(sync_client)
    response = sync_client.delete(f"{BASE}/sounds/all")
    assert response.status_code == 200
    assert "removed" in response.json()


def test_update_sound_url_and_label(sync_client):
    sound = _add(sync_client, label="old", url="https://old")
    response = sync_client.put(
        f"{BASE}/sounds/{sound['id']}",
        json={"url": "https://new", "label": "new"},
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "sound_id": sound["id"]}
    saved = tg.list_sounds(active_only=False)[0]
    assert (saved["url"], saved["label"], saved["active"]) == ("https://new", "new", True)


def test_update_sound_partial_fields_leave_others_untouched(sync_client):
    sound = _add(sync_client, label="keep", url="https://keep")
    assert sync_client.put(
        f"{BASE}/sounds/{sound['id']}", json={"label": "renamed"}
    ).status_code == 200
    saved = tg.list_sounds(active_only=False)[0]
    assert (saved["url"], saved["label"]) == ("https://keep", "renamed")


def test_update_sound_empty_body_is_ok_noop(sync_client):
    sound = _add(sync_client)
    before = tg.CONFIG_PATH.read_bytes()
    response = sync_client.put(f"{BASE}/sounds/{sound['id']}", json={})
    assert response.status_code == 200
    assert tg.CONFIG_PATH.read_bytes() == before


def test_update_sound_active_false_then_true(sync_client):
    sound = _add(sync_client)
    sync_client.put(f"{BASE}/sounds/{sound['id']}", json={"active": False})
    assert tg.list_sounds(active_only=False)[0]["active"] is False
    sync_client.put(f"{BASE}/sounds/{sound['id']}", json={"active": True})
    assert tg.list_sounds(active_only=False)[0]["active"] is True


@pytest.mark.parametrize("body", [
    {"active": False},
    {"url": "https://x"},
    {"label": "x"},
    {"active": False, "url": "https://x", "label": "x"},
])
def test_update_unknown_sound_is_404_with_no_write(sync_client, body):
    _add(sync_client)
    before = tg.CONFIG_PATH.read_bytes()
    response = sync_client.put(f"{BASE}/sounds/missing", json=body)
    assert response.status_code == 404
    assert response.json()["detail"] == "Sound not found"
    assert tg.CONFIG_PATH.read_bytes() == before


def test_service_update_sound_unknown_returns_none_and_known_returns_sound(sync_client):
    sound = _add(sync_client, label="a")
    assert tg.update_sound("missing", label="z") is None
    updated = tg.update_sound(sound["id"], url="https://u")
    assert updated["url"] == "https://u"
    assert updated["label"] == "a"


def test_service_remove_and_clear_sounds(sync_client):
    a = _add(sync_client, label="a")
    _add(sync_client, label="b")
    assert tg.remove_sound("missing") is False
    assert tg.remove_sound(a["id"]) is True
    assert tg.remove_sound(a["id"]) is False
    assert tg.clear_all_sounds() == 1
    assert tg.clear_all_sounds() == 0


# ── page playlists ──────────────────────────────────────────────────────────


def test_playlist_of_unknown_page_is_empty(sync_client):
    body = sync_client.get(f"{BASE}/pages/page-1/playlist").json()
    assert body == {"integration_id": "page-1", "sound_ids": [], "sounds": []}


def test_put_playlist_keeps_order_dedups_and_drops_unknown_ids(sync_client):
    a, b, c = (_add(sync_client, label=x) for x in "abc")
    response = sync_client.put(
        f"{BASE}/pages/p1/playlist",
        json={"sound_ids": [c["id"], "ghost", a["id"], c["id"], "", b["id"], a["id"]]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["integration_id"] == "p1"
    assert body["sound_ids"] == [c["id"], a["id"], b["id"]]
    assert [s["id"] for s in body["sounds"]] == [c["id"], a["id"], b["id"]]
    assert _raw_playlists()["p1"] == [c["id"], a["id"], b["id"]]


def test_put_playlist_replaces_and_can_empty(sync_client):
    a, b = _add(sync_client, label="a"), _add(sync_client, label="b")
    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"]]})
    replaced = sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [b["id"]]})
    assert replaced.json()["sound_ids"] == [b["id"]]

    emptied = sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": ["ghost"]})
    assert emptied.json()["sound_ids"] == []
    # An emptied playlist is stored as an empty entry, not removed.
    assert _raw_playlists()["p1"] == []


def test_put_playlist_requires_sound_ids(sync_client):
    assert sync_client.put(f"{BASE}/pages/p1/playlist", json={}).status_code == 422


def test_post_song_appends_and_is_idempotent(sync_client):
    a, b = _add(sync_client, label="a"), _add(sync_client, label="b")
    first = sync_client.post(f"{BASE}/pages/p1/playlist/songs", json={"sound_id": a["id"]})
    assert first.status_code == 200
    assert first.json()["sound_ids"] == [a["id"]]

    sync_client.post(f"{BASE}/pages/p1/playlist/songs", json={"sound_id": b["id"]})
    again = sync_client.post(f"{BASE}/pages/p1/playlist/songs", json={"sound_id": a["id"]})
    assert again.status_code == 200
    body = again.json()
    assert body["sound_ids"] == [a["id"], b["id"]]
    assert [s["label"] for s in body["sounds"]] == ["a", "b"]


def test_post_song_with_unknown_sound_is_400_and_writes_nothing(sync_client):
    before = tg.CONFIG_PATH.read_bytes()
    response = sync_client.post(
        f"{BASE}/pages/p1/playlist/songs", json={"sound_id": "ghost"}
    )
    assert response.status_code == 400
    assert "ghost" in response.json()["detail"]
    assert tg.CONFIG_PATH.read_bytes() == before


def test_delete_song_removes_only_that_sound(sync_client):
    a, b = _add(sync_client, label="a"), _add(sync_client, label="b")
    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"], b["id"]]})

    response = sync_client.delete(f"{BASE}/pages/p1/playlist/songs/{a['id']}")
    assert response.status_code == 200
    body = response.json()
    assert body["sound_ids"] == [b["id"]]
    assert [s["id"] for s in body["sounds"]] == [b["id"]]


def test_delete_song_not_in_playlist_or_page_is_empty_no_error(sync_client):
    a = _add(sync_client)
    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"]]})

    absent_song = sync_client.delete(f"{BASE}/pages/p1/playlist/songs/ghost")
    assert absent_song.status_code == 200
    assert absent_song.json()["sound_ids"] == [a["id"]]

    absent_page = sync_client.delete(f"{BASE}/pages/nowhere/playlist/songs/{a['id']}")
    assert absent_page.status_code == 200
    assert absent_page.json()["sound_ids"] == []


def test_clear_playlist_existed_true_then_false(sync_client):
    a = _add(sync_client)
    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"]]})

    first = sync_client.delete(f"{BASE}/pages/p1/playlist")
    assert first.status_code == 200
    assert first.json() == {"ok": True, "existed": True}
    assert "p1" not in _raw_playlists()

    second = sync_client.delete(f"{BASE}/pages/p1/playlist")
    assert second.json() == {"ok": True, "existed": False}


def test_clear_playlist_for_emptied_playlist_still_existed(sync_client):
    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": []})
    assert sync_client.delete(f"{BASE}/pages/p1/playlist").json()["existed"] is True


def test_list_playlists_returns_every_page(sync_client):
    a, b = _add(sync_client, label="a"), _add(sync_client, label="b")
    assert sync_client.get(f"{BASE}/playlists").json() == {}

    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"], b["id"]]})
    sync_client.put(f"{BASE}/pages/p2/playlist", json={"sound_ids": [b["id"]]})
    assert sync_client.get(f"{BASE}/playlists").json() == {
        "p1": [a["id"], b["id"]],
        "p2": [b["id"]],
    }

    sync_client.delete(f"{BASE}/pages/p1/playlist")
    assert sync_client.get(f"{BASE}/playlists").json() == {"p2": [b["id"]]}


def test_service_get_all_page_playlists_is_a_copy_of_the_map(sync_client):
    a = _add(sync_client)
    tg.set_page_playlist("p1", [a["id"]])
    snapshot = tg.get_all_page_playlists()
    assert snapshot == {"p1": [a["id"]]}
    snapshot["p2"] = ["x"]
    assert "p2" not in tg.get_all_page_playlists()


def test_service_remove_song_and_clear_page_playlist(sync_client):
    a, b = _add(sync_client, label="a"), _add(sync_client, label="b")
    tg.set_page_playlist("p1", [a["id"], b["id"]])
    assert tg.remove_song_from_page("p1", a["id"]) == [b["id"]]
    assert tg.remove_song_from_page("p1", a["id"]) == [b["id"]]
    assert tg.remove_song_from_page("other", a["id"]) == []
    assert tg.clear_page_playlist("p1") is True
    assert tg.clear_page_playlist("p1") is False


# ── dangling ids after a sound is removed ───────────────────────────────────


def test_deleting_sound_leaves_dangling_id_that_reads_skip(sync_client):
    a, b = _add(sync_client, label="a"), _add(sync_client, label="b")
    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"], b["id"]]})

    assert sync_client.delete(f"{BASE}/sounds/{a['id']}").status_code == 200

    # The raw playlist still holds the removed id ...
    assert _raw_playlists()["p1"] == [a["id"], b["id"]]
    assert sync_client.get(f"{BASE}/playlists").json()["p1"] == [a["id"], b["id"]]
    # ... but the resolved view skips it.
    body = sync_client.get(f"{BASE}/pages/p1/playlist").json()
    assert body["sound_ids"] == [a["id"], b["id"]]
    assert [s["id"] for s in body["sounds"]] == [b["id"]]
    assert [s["id"] for s in tg.resolve_playlist_sounds("p1")] == [b["id"]]


def test_add_song_rejects_removed_sound_id(sync_client):
    a = _add(sync_client)
    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"]]})
    sync_client.delete(f"{BASE}/sounds/{a['id']}")

    response = sync_client.post(
        f"{BASE}/pages/p1/playlist/songs", json={"sound_id": a["id"]}
    )
    assert response.status_code == 400
    assert _raw_playlists()["p1"] == [a["id"]]


def test_wipe_all_sounds_leaves_playlists_dangling_and_resolving_empty(sync_client):
    a, b = _add(sync_client, label="a"), _add(sync_client, label="b")
    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"], b["id"]]})

    assert sync_client.delete(f"{BASE}/sounds/all").json()["removed"] == 2

    assert _raw_playlists()["p1"] == [a["id"], b["id"]]
    body = sync_client.get(f"{BASE}/pages/p1/playlist").json()
    assert body["sound_ids"] == [a["id"], b["id"]]
    assert body["sounds"] == []
    # PUT re-validates against the (now empty) pool and drops the dangling ids.
    replaced = sync_client.put(
        f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"], b["id"]]}
    )
    assert replaced.json()["sound_ids"] == []


def test_inactive_sound_stays_in_playlist_and_is_listed_inactive(sync_client):
    a = _add(sync_client)
    sync_client.put(f"{BASE}/pages/p1/playlist", json={"sound_ids": [a["id"]]})
    sync_client.put(f"{BASE}/sounds/{a['id']}", json={"active": False})

    body = sync_client.get(f"{BASE}/pages/p1/playlist").json()
    assert body["sound_ids"] == [a["id"]]
    assert body["sounds"][0]["active"] is False
    assert tg.resolve_playlist_sounds("p1", active_only=True) == []
