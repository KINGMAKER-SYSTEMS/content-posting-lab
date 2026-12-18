"""A page registered outside Notion resolves for jobs and stays out of the fleet.

These tests use the real roster store and the real
``_current_master_pages_intent`` resolver (no ``bind_current_intent`` stub), so
"registered" means the same roster row every source import, clip job and
capability read goes through. Notion is never hit: sync gets a stub fetch.
"""

from __future__ import annotations

import copy
import hashlib
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import routers.control_plane as cp
import routers.control_plane_external_pages as external
import routers.control_plane_recipes as recipes
import services.notion_pages as notion_pages
import services.control_plane_slideshows as slideshows
import services.roster as roster
from services import json_store
from services.control_plane_source_imports import SOURCE_IMPORT_SCHEMA
from services.master_pages_contract import intent_hash


TOKEN = "test-control-plane-token"
LANE = "content-bucket-control-plane"
PAGE_ID = "ns-tt-6b3e9c1a-k7pq3m2x"
HANDLE = "night.walks.artist"
URL = f"/api/control-plane/v1/external-pages/{PAGE_ID}"
AUTH = {"Authorization": f"Bearer {TOKEN}", "X-RT-Lane": LANE}

NOTION_ID = "acct:truck-tok-daily"
NOTION_ROW = {
    "integration_id": NOTION_ID,
    "name": "truck.tok.daily",
    "provider": "tiktok",
    "group": "WARNER",
    "group_label": "Warner UGC",
    "page_type": "UGC theme page",
    "account_type": "ugc",
    "poster_name": "mon",
    "status": "Active",
    "tiktok_url": "https://www.tiktok.com/@truck.tok.daily",
    "notion_page_id": "2f4b1c40aaaabbbbccccddddeeeeffff",
    "source": "notion",
    "content_niche": "TRUCK",
    "content_engine": "ai_video",
    "automation_mode": "Automation",
    "vault_url": "https://shipstream.test/vault/truck.tok.daily",
    "archived": False,
}


def northstar_intent(**overrides):
    """The intent the control plane writes for a North Star page (PR 1165)."""
    intent = {
        "schema": "master-pages.page-intent.v1",
        "pageId": PAGE_ID,
        "handle": HANDLE,
        "group": "NORTH STAR",
        "groupLabel": None,
        "pageType": "Artist page",
        "accountType": "artist",
        "posterName": None,
        "status": "Active",
        "project": None,
        "tiktokUrl": None,
        "notionPageId": None,
        "source": "northstar",
        "contentNiche": "POV — Night Core",
        "contentEngine": "sourced_video",
        "automationMode": "Automation",
        "vaultUrl": f"https://shipstream.test/vault/{HANDLE}",
        "pipeline": None,
        "soundsReference": None,
        "archived": False,
    }
    intent.update(overrides)
    return intent


@pytest.fixture
def lab(monkeypatch, tmp_path):
    monkeypatch.setattr(roster, "ROSTER_PATH", tmp_path / "page_roster.json")
    monkeypatch.setattr(json_store, "_LOCKS", {})
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    monkeypatch.setenv("CONTENT_LAB_CONTROL_PLANE_ORIGIN", "https://control.example.com")
    monkeypatch.setenv("CONTENT_LAB_PUBLIC_ORIGIN", "https://content-lab.example.com")
    monkeypatch.setattr(cp, "_jobs_path", lambda: tmp_path / "jobs.json")
    monkeypatch.setattr(cp, "_generation_root", lambda: tmp_path / "generated")
    monkeypatch.setattr(cp, "validate_source_url", lambda value: value)
    started: list[str] = []
    monkeypatch.setattr(cp, "_start_page_source_import", started.append)
    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    app.include_router(external.router, prefix="/api/control-plane")
    return TestClient(app), started


def _seed(*rows):
    roster.save_roster({
        "version": 1,
        "pages": {row["integration_id"]: dict(row) for row in rows},
    })


def _roster_bytes():
    path = roster.ROSTER_PATH
    return path.read_bytes() if path.exists() else None


def _register(client, intent=None):
    return client.put(URL, headers=AUTH, json=intent or northstar_intent())


def _source_import(client, intent, key="source:intake:northstar:001"):
    return client.post(
        "/api/control-plane/v1/source-imports",
        headers={**AUTH, "X-RT-Page-Id": PAGE_ID, "Idempotency-Key": key},
        json={
            "schema": SOURCE_IMPORT_SCHEMA,
            "pageId": PAGE_ID,
            "format": "pov-night-core",
            "sourceUrl": "https://cdn.example.com/source/artist-footage.mp4",
            "masterPages": intent,
            "masterPagesHash": intent_hash(intent),
        },
    )


def _clip_job(client, intent, key="clips:northstar:0001"):
    return client.post(
        "/api/control-plane/v1/jobs",
        headers={**AUTH, "X-RT-Page-Id": PAGE_ID, "Idempotency-Key": key},
        json={
            "pageId": PAGE_ID,
            "lane": LANE,
            "engine": "sourced_video",
            "lockedRecipeId": "dossier:ns-tt-6b3e9c1a-k7pq3m2x",
            "recipeVersion": "sha256:" + "a" * 64,
            "policyHash": "sha256:" + "b" * 64,
            "quantity": 1,
            "masterPages": intent,
            "masterPagesHash": intent_hash(intent),
        },
    )


# ── Registration ────────────────────────────────────────────────────────────


def test_register_requires_control_plane_bearer_and_lane_before_any_write(lab, monkeypatch):
    client, _ = lab
    assert client.put(URL, headers={"X-RT-Lane": LANE}, json=northstar_intent()).status_code == 401
    assert client.put(
        URL, headers={"Authorization": "Bearer wrong", "X-RT-Lane": LANE}, json=northstar_intent(),
    ).status_code == 401
    assert client.put(
        URL, headers={"Authorization": f"Bearer {TOKEN}"}, json=northstar_intent(),
    ).status_code == 400
    assert client.put(
        URL, headers={**AUTH, "X-RT-Lane": "warner"}, json=northstar_intent(),
    ).status_code == 400
    assert client.delete(URL, headers={"X-RT-Lane": LANE}).status_code == 401
    monkeypatch.delenv("CONTROL_PLANE_TOKEN")
    assert _register(client).status_code == 503
    assert _roster_bytes() is None


def test_register_stores_a_non_notion_row_and_answers_the_resolved_intent(lab):
    client, _ = lab
    intent = northstar_intent()

    created = _register(client, intent)
    assert created.status_code == 200
    assert created.json() == {
        "schema": cp.RESPONSE_SCHEMA,
        "pageId": PAGE_ID,
        "status": "created",
        "masterPages": intent,
        "masterPagesHash": intent_hash(intent),
    }
    row = roster.get_page(PAGE_ID)
    assert row["source"] == "northstar"
    assert row["notion_page_id"] is None
    assert row["name"] == HANDLE
    assert cp._current_master_pages_intent(PAGE_ID) == (intent, intent_hash(intent))
    assert cp._current_master_pages_intent(PAGE_ID, intent) == (intent, intent_hash(intent))
    assert cp._current_intent_for_capabilities(PAGE_ID) == (intent, intent_hash(intent))

    before = _roster_bytes()
    repeat = _register(client, intent)
    assert repeat.status_code == 200
    assert repeat.json()["status"] == "unchanged"
    assert _roster_bytes() == before

    moved = northstar_intent(contentNiche="POV — Scenic")
    updated = _register(client, moved)
    assert updated.json()["status"] == "updated"
    assert updated.json()["masterPagesHash"] == intent_hash(moved)
    assert cp._current_master_pages_intent(PAGE_ID) == (moved, intent_hash(moved))


@pytest.mark.parametrize(
    ("intent", "detail"),
    [
        (northstar_intent(source="notion"), "source must name an external"),
        (northstar_intent(source=None), "source must name an external"),
        (northstar_intent(source="postiz"), "source must name an external"),
        (northstar_intent(notionPageId="2f4b1c40aaaabbbbccccddddeeeeffff"), "no Notion page id"),
        (northstar_intent(contentNiche=None), "missing contentNiche"),
        (northstar_intent(vaultUrl="  "), "missing vaultUrl"),
        (northstar_intent(handle="Night.Walks.Artist"), "send the handle in lowercase"),
        (northstar_intent(pageId="ns-tt-someone-else"), "complete master-pages.page-intent.v1"),
        ({k: v for k, v in northstar_intent().items() if k != "pipeline"}, "complete master-pages"),
        ({**northstar_intent(), "extra": "field"}, "complete master-pages"),
        (northstar_intent(schema="master-pages.page-intent.v2"), "complete master-pages"),
        (["not", "an", "object"], "intent object"),
    ],
)
def test_register_refuses_malformed_or_notion_intents_without_writing(lab, intent, detail):
    client, _ = lab
    response = _register(client, intent)
    assert response.status_code == 400
    assert detail in response.json()["detail"]
    assert _roster_bytes() is None


def test_register_refuses_the_notion_id_namespace(lab):
    client, _ = lab
    page_id = "acct:night-walks-artist"
    response = client.put(
        f"/api/control-plane/v1/external-pages/{page_id}",
        headers=AUTH,
        json=northstar_intent(pageId=page_id),
    )
    assert response.status_code == 400
    assert "reserved for Notion" in response.json()["detail"]
    assert _roster_bytes() is None


def test_register_refuses_an_id_or_handle_a_notion_row_holds(lab):
    client, _ = lab
    _seed(NOTION_ROW)
    before = _roster_bytes()

    # The Notion row's handle under a new external id, in any letter case.
    clash = client.put(URL, headers=AUTH, json=northstar_intent(
        handle="truck.tok.daily",
        vaultUrl="https://shipstream.test/vault/truck.tok.daily",
    ))
    assert clash.status_code == 409
    assert clash.json()["detail"] == "handle is held by a Notion Master Pages row"
    assert _roster_bytes() == before
    roster.set_page(NOTION_ID, {"name": "Truck.Tok.Daily"})
    before = _roster_bytes()
    assert client.put(URL, headers=AUTH, json=northstar_intent(
        handle="truck.tok.daily",
        vaultUrl="https://shipstream.test/vault/truck.tok.daily",
    )).status_code == 409
    assert _roster_bytes() == before

    # A Notion-shaped id outside the acct: namespace (a hand-made row).
    _seed({**NOTION_ROW, "integration_id": PAGE_ID, "name": "other.handle"})
    before = _roster_bytes()
    held = _register(client)
    assert held.status_code == 409
    assert held.json()["detail"] == "page id is held by a Notion Master Pages row"
    assert _roster_bytes() == before


def test_register_refuses_legacy_rows_and_handles_another_external_page_holds(lab):
    client, _ = lab
    _seed({"integration_id": PAGE_ID, "name": "postiz row", "source": None})
    before = _roster_bytes()
    legacy = _register(client)
    assert legacy.status_code == 409
    assert legacy.json()["detail"] == "page id is held by a roster row this route does not own"
    assert _roster_bytes() == before

    _seed()
    assert _register(client).status_code == 200
    second = northstar_intent(pageId="ns-tt-0000aaaa-zzzz9999")
    response = client.put(
        "/api/control-plane/v1/external-pages/ns-tt-0000aaaa-zzzz9999",
        headers=AUTH,
        json=second,
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "handle is held by another roster page"


def test_register_refuses_a_syzygy_subject_another_roster_page_derives(lab, monkeypatch):
    client, _ = lab
    # Differs from HANDLE only in punctuation, so the handle check passes but
    # the ordinary slugger turns both into `night-walks-artist`.
    notion_row = {**NOTION_ROW, "name": "Night.Walks-Artist"}
    _seed(notion_row)
    before = _roster_bytes()
    subject = slideshows._subject(HANDLE)
    assert subject == slideshows._subject(notion_row["name"]) == "night-walks-artist"

    # Real derivation: the external subject is `external--<sha256(pageId)>`,
    # which no ordinary handle can produce, so this registration is not a clash.
    assert slideshows.library_subject(PAGE_ID, HANDLE, "northstar").startswith("external--")

    # A regression that derived the external subject from its handle would
    # put both pages on one picture pool; the route must refuse it by name.
    monkeypatch.setattr(external, "library_subject", lambda page_id, handle, source: slideshows._subject(handle))
    refused = _register(client)
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert subject in detail and NOTION_ID in detail
    assert detail == f"Syzygy library subject {subject} is already derived by roster page {NOTION_ID}"
    assert _roster_bytes() == before


def test_library_subject_holder_names_the_page_deriving_a_subject():
    candidates = [
        ("acct:other", "other.page", "notion"),
        ("acct:holder", "Night.Walks-Artist", "notion"),
    ]
    assert slideshows.library_subject_holder("night-walks-artist", candidates) == "acct:holder"
    assert slideshows.library_subject_holder("unrelated-subject", candidates) is None
    assert slideshows.library_subject_holder(None, candidates) is None
    # An external page derives from its exact id, never from its handle.
    external_row = [("ns-tt-0000aaaa-zzzz9999", "night.walks.artist", "northstar")]
    assert slideshows.library_subject_holder("night-walks-artist", external_row) is None
    own = slideshows.library_subject("ns-tt-0000aaaa-zzzz9999", "x", "northstar")
    assert slideshows.library_subject_holder(own, external_row) == "ns-tt-0000aaaa-zzzz9999"


def test_register_succeeds_when_no_roster_page_derives_the_subject(lab):
    client, _ = lab
    # Same punctuation-distinct handle as the collision case, real derivation.
    _seed({**NOTION_ROW, "name": "Night.Walks-Artist"})
    response = _register(client)
    assert response.status_code == 200
    assert response.json()["status"] == "created"
    assert roster.get_page(PAGE_ID)["source"] == "northstar"
    assert roster.get_page(NOTION_ID)["name"] == "Night.Walks-Artist"


# ── Source imports, clip jobs and capabilities resolve the registered page ──


def test_source_import_runs_for_a_registered_external_page_and_not_before(lab):
    client, started = lab
    intent = northstar_intent()

    refused = _source_import(client, intent)
    assert refused.status_code == 409
    assert refused.json()["detail"] == "source import Master Pages intent does not match the current roster"
    assert started == []

    assert _register(client, intent).status_code == 200
    accepted = _source_import(client, intent)
    assert accepted.status_code == 200, accepted.json()
    assert accepted.json()["status"] == "queued"
    assert started == [accepted.json()["jobId"]]
    job = cp._load_jobs()["jobs"][accepted.json()["jobId"]]
    assert job["masterPages"] == intent
    assert job["masterPagesHash"] == intent_hash(intent)

    # A stale intent (the page moved niche after this caller read it) refuses.
    _register(client, northstar_intent(contentNiche="POV — Scenic"))
    stale = _source_import(client, intent, key="source:intake:northstar:002")
    assert stale.status_code == 409
    assert stale.json()["detail"] == "source import Master Pages intent does not match the current roster"


def test_clip_job_passes_the_roster_check_for_a_registered_external_page(lab):
    client, _ = lab
    intent = northstar_intent()

    refused = _clip_job(client, intent)
    assert refused.status_code == 409
    assert refused.json()["detail"] == "job Master Pages intent does not match the current roster"

    assert _register(client, intent).status_code == 200
    # Past the roster check, the job stops at the next gate: this page has no
    # dossier publication yet. That gate is the recipe slice's, not this one's.
    passed = _clip_job(client, intent)
    assert passed.status_code == 409
    assert passed.json()["detail"] == "hash-bound dossier publication is required"


def test_capabilities_resolve_the_registered_page_intent(lab):
    client, _ = lab
    assert cp._current_intent_for_capabilities(PAGE_ID) is None
    _register(client)
    intent = northstar_intent()
    assert cp._current_intent_for_capabilities(PAGE_ID) == (intent, intent_hash(intent))
    response = client.get(
        "/api/control-plane/v1/capabilities",
        headers={"Authorization": f"Bearer {TOKEN}", "X-RT-Page-Id": PAGE_ID},
    )
    assert response.status_code == 200


def _publication_body(intent, revision, *, recipe_version):
    spec = json.dumps(
        {
            "schema": "dossier.recipe-spec.v2",
            "masterPages": intent,
            "masterPagesHash": revision,
            "renderTreatment": {
                "stylePreset": None,
                "filters": {},
                "captionStyle": {},
                "clipSpeed": 1.0,
            },
            "demand": {"formatMix": {"truck-scenic": 1}},
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return {
        "schema": recipes.REQUEST_SCHEMA,
        "pageId": intent["pageId"],
        "lane": recipes.LANE,
        "recipeId": "trucks",
        "engine": intent["contentEngine"],
        "recipeVersion": recipe_version,
        "dossierRevision": "rev-1",
        "recipeSpecHash": "sha256:" + hashlib.sha256(spec.encode("utf-8")).hexdigest(),
        "recipeSpecCanonical": spec,
    }


def test_ambiguous_publication_identities_fail_closed_for_capabilities(lab, monkeypatch, tmp_path):
    """Two publications for one migrated page id that resolve to two intents.

    The capability route must advertise nothing rather than guess which of
    the two current intents this operational id means.
    """
    client, _ = lab
    monkeypatch.setenv("CONTENT_LAB_RECIPE_ROOT", str(tmp_path / "dossier-recipes"))
    recipes._recipe_cache.clear()
    identities = (
        ("pilot.page.one", "11110000aaaabbbbccccddddeeeeffff"),
        ("pilot.page.two", "22220000aaaabbbbccccddddeeeeffff"),
    )
    _seed(*(_notion_row(name, notion_id) for name, notion_id in identities))
    # No roster row owns this operational id directly; only the asserted
    # Notion identities reach the roster.
    assert cp._current_master_pages_intent(PAGE_ID) is None

    resolved = []
    for name, notion_id in identities:
        current = cp._current_master_pages_intent(
            PAGE_ID, {"notionPageId": notion_id, "handle": name},
        )
        assert current is not None
        resolved.append(current)
    assert len({revision for _, revision in resolved}) == 2

    for index, (intent, revision) in enumerate(resolved):
        recipes.register_recipe(
            _publication_body(
                intent, revision, recipe_version=f"dossier-ambiguous-000{index}",
            ),
            lane=recipes.LANE,
            page_id=PAGE_ID,
            idempotency_key=f"dossier:ambiguous:{index}",
        )
    assert len(recipes.list_registered_recipes(PAGE_ID)) == 2

    assert cp._current_intent_for_capabilities(PAGE_ID) is None
    response = client.get(
        "/api/control-plane/v1/capabilities",
        headers={"Authorization": f"Bearer {TOKEN}", "X-RT-Page-Id": PAGE_ID},
    )
    assert response.status_code == 200
    assert response.json()["capabilities"] == []


# ── Notion sync and the fleet projection leave the page alone ───────────────


def _notion_row(name, notion_page_id, **overrides):
    row = {
        "integration_id": notion_pages.mint_integration_id(name),
        "name": name,
        "provider": "tiktok",
        "tiktok_url": f"https://www.tiktok.com/@{name}",
        "signup_email": "",
        "fwd_address": "",
        "password": "",
        "poster_name": "PIXEL-1",
        "group": "INTERNAL",
        "group_label": "Internal",
        "account_type": "theme",
        "notes": "",
        "notion_page_id": notion_page_id,
        "source": "notion",
        "status": "In Production",
        "account_status": "In Production",
        "pipeline": "",
        "page_type": "",
        "content_niche": "TRUCK",
        "content_engine": "ai_video",
        "automation_mode": "Automation",
        "vault_url": "https://example.com/vault",
        "archived": False,
        "sounds_reference": "",
        "go_live_date": "",
        "drive_folder_url": "",
    }
    row.update(overrides)
    return row


@pytest.mark.asyncio
async def test_notion_sync_never_overwrites_or_removes_an_external_page(lab, monkeypatch):
    client, _ = lab
    _seed(NOTION_ROW)
    assert _register(client).status_code == 200
    registered = copy.deepcopy(roster.get_page(PAGE_ID))
    intent = northstar_intent()

    fetched: list[list[dict]] = [
        # A full fetch that drops the only prior Notion row (prunes it) ...
        [],
        # ... then one that adds Notion rows, including one whose username
        # is this external handle. Notion can only mint acct: ids, and this
        # route refuses those, so the new row lands beside the external one.
        [
            _notion_row("truck.tok.daily", "2f4b1c40aaaabbbbccccddddeeeeffff"),
            _notion_row(HANDLE, "99990000aaaabbbbccccddddeeeeffff"),
        ],
    ]
    for rows in fetched:
        async def fetch(rows=rows):
            return [dict(row) for row in rows]

        monkeypatch.setattr(notion_pages, "fetch_all_pages", fetch)
        result = await notion_pages.sync_into_roster()
        assert result["errors"] == []
        assert roster.get_page(PAGE_ID) == registered
        assert cp._current_master_pages_intent(PAGE_ID, intent) == (intent, intent_hash(intent))

    pages = roster.load_roster()["pages"]
    assert NOTION_ID in pages
    assert notion_pages.mint_integration_id(HANDLE) in pages


def test_fleet_roster_projection_never_includes_an_external_page(lab):
    client, _ = lab
    _seed(NOTION_ROW)
    projection_before, complete = cp._roster_projection()
    assert complete

    assert _register(client).status_code == 200
    projection_after, _ = cp._roster_projection()
    assert projection_after["projectionHash"] == projection_before["projectionHash"]
    assert projection_after["snapshotVersion"] == projection_before["snapshotVersion"]
    assert [page["pageId"] for page in projection_after["pages"]] == [NOTION_ID]

    snapshot = client.get("/api/control-plane/v1/roster", headers=AUTH)
    assert snapshot.status_code == 200
    assert PAGE_ID not in json.dumps(snapshot.json())
    assert HANDLE not in json.dumps(snapshot.json())


# ── Removal ─────────────────────────────────────────────────────────────────


def test_delete_removes_only_rows_this_route_owns(lab):
    client, _ = lab
    legacy = {"integration_id": "postiz:operator", "name": "operator", "source": None}
    _seed(NOTION_ROW, legacy)
    assert _register(client).status_code == 200

    for page_id, detail in (
        (NOTION_ID, "Notion Master Pages rows are removed only by Notion sync"),
        ("postiz:operator", "page id is held by a roster row this route does not own"),
    ):
        before = _roster_bytes()
        response = client.delete(f"/api/control-plane/v1/external-pages/{page_id}", headers=AUTH)
        assert response.status_code == 409
        assert response.json()["detail"] == detail
        assert _roster_bytes() == before

    deleted = client.delete(URL, headers=AUTH)
    assert deleted.status_code == 200
    assert deleted.json() == {"schema": cp.RESPONSE_SCHEMA, "pageId": PAGE_ID, "status": "deleted"}
    assert roster.get_page(PAGE_ID) is None
    assert cp._current_master_pages_intent(PAGE_ID) is None
    assert set(roster.load_roster()["pages"]) == {NOTION_ID, "postiz:operator"}

    again = client.delete(URL, headers=AUTH)
    assert again.status_code == 200
    assert again.json()["status"] == "absent"

    refused = _source_import(client, northstar_intent())
    assert refused.status_code == 409


def test_app_serves_the_external_page_routes(lab, monkeypatch):
    import app as app_module

    # FastAPI may expose included routers lazily; exercise the actual app and
    # generated method contract instead of private route object internals.
    methods = app_module.app.openapi()["paths"]["/api/control-plane/v1/external-pages/{page_id}"]
    assert {"put", "delete"} <= set(methods)
    monkeypatch.setattr(app_module, "_APP_API_KEY", "")
    client = TestClient(app_module.app)
    registered = client.put(URL, headers=AUTH, json=northstar_intent())
    assert registered.status_code == 200 and registered.json()["status"] == "created"
    removed = client.delete(URL, headers=AUTH)
    assert removed.status_code == 200 and removed.json()["status"] == "deleted"


def test_registered_external_import_serializes_real_artifact_and_bound_download(lab, monkeypatch):
    import asyncio
    import hashlib
    import os
    from pathlib import Path
    from services.control_plane_source_imports import SourceImportArtifact, SourceImportMedia

    client, _ = lab
    intent = northstar_intent()
    assert client.put(URL, headers=AUTH, json=intent).status_code == 200
    created = _source_import(client, intent)
    assert created.status_code == 200
    job_id = created.json()['jobId']
    data = b'synthetic external page source'
    digest = hashlib.sha256(data).hexdigest()
    media = SourceImportMedia(42500, 1080, 1920, 'h264', 'yuv420p', 30.0, 0)
    async def download(_url, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return SourceImportArtifact(destination, digest, len(data), media, digest, len(data), media)
    async def thumbnail(root, _video, _index):
        image = root / 'thumbnail.jpg'
        image.write_bytes(b'synthetic jpg')
        return cp._generated_manifest(root, image)
    monkeypatch.setattr(cp, 'download_source_video', download)
    monkeypatch.setattr(cp, '_thumbnail_manifest', thumbnail)
    asyncio.run(cp._run_page_source_import(job_id))
    headers = {**AUTH, 'X-RT-Page-Id': PAGE_ID}
    status = client.get(f'/api/control-plane/v1/jobs/{job_id}', headers=headers)
    artifacts = client.get(f'/api/control-plane/v1/jobs/{job_id}/artifacts', headers=headers)
    assert status.status_code == artifacts.status_code == 200
    assert status.json()['status'] == 'completed'
    job = cp._load_jobs()['jobs'][job_id]
    downloaded = client.get(f'/api/control-plane/v1/jobs/{job_id}/download/0', params={'token':job['token']})
    assert downloaded.status_code == 200 and downloaded.content == data
    assert client.get(f'/api/control-plane/v1/jobs/{job_id}/download/0', params={'token':'wrong'}).status_code == 403
    assert 'artifactRoot' not in status.json() and 'sourceImportAttemptId' not in status.json()
    source = artifacts.json()['artifacts'][0]['source']
    assert source['pageId'] == PAGE_ID and source['masterPagesHash'] == intent_hash(intent)
    assert source['contentEngine'] == intent['contentEngine']
    assert cp._load_jobs()['jobs'][job_id]['masterPages'] == intent
    destination = os.environ.get('LAB_NS_IMPORT_CONTRACT_RECEIPT')
    if destination:
        Path(destination).write_text(json.dumps({'pageId':PAGE_ID,'jobId':job_id,
            'status':status.json(),'artifacts':artifacts.json()},indent=2)+'\n')
