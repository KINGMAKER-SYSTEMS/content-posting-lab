"""A retired or held master is skipped, never cut; the page keeps its other masters.

Retiring one master used to take the whole page library down: a library that
held only the retired master was refused at resolve time, and a library that
held the retired master next to clean ones failed to parse, so the named reason
was lost and POST /v1/jobs answered 409 either way. These cases run the real
lists (source_dna_registry.RETIRED_MASTER_SHAS / HELD_MASTER_SHAS) through a
page's ShipStream library, both on /capabilities and on POST /v1/jobs:

- mixed [blocked + clean]: cuts come only from the clean masters;
- all blocked: refused, with source_master_retired / source_master_held named
  on both routes;
- clean only: unchanged.
"""

from __future__ import annotations

from dataclasses import replace
import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.control_plane as cp
import routers.control_plane_recipes as recipes
from services.control_plane_sources import (
    SOURCE_MASTER_HELD,
    SOURCE_MASTER_RETIRED,
    explain_empty_source_plan,
    plan_source_cuts,
    resolve_source_recipe,
)
from services.dossier_ingredients import build_dossier_ingredient_catalog, catalog_selection_version
from services.source_dna_registry import HELD_MASTER_SHAS, RETIRED_MASTER_SHAS
from tests.master_pages_fixtures import bind_current_intent, master_pages
from tests.source_dna_fixture import isolate_source_dna_registry

TOKEN = "test-control-plane-token"
PAGE_ID = "tt-fixture-skip-retired"
HANDLE = "skip.retired.page"
FORMAT = "pov-dirt-bike"
# A real entry of the real list, so the test follows the list as shipped. No
# master is held today, so the held one is made up and put on the list by the
# fixture below.
RETIRED = "3816ff5c4c79d73eff1694cc21f3644aff18bb68c3a97ca5b8306316feda1314"
HELD = "9" * 64
CLEAN_A = "a" * 64
CLEAN_B = "b" * 64


def test_fixture_shas_are_on_the_real_lists():
    assert RETIRED in RETIRED_MASTER_SHAS and RETIRED not in HELD_MASTER_SHAS
    assert HELD not in RETIRED_MASTER_SHAS | HELD_MASTER_SHAS
    assert not RETIRED_MASTER_SHAS & HELD_MASTER_SHAS
    assert not {CLEAN_A, CLEAN_B} & (RETIRED_MASTER_SHAS | HELD_MASTER_SHAS)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    isolate_source_dna_registry(monkeypatch, tmp_path)
    monkeypatch.setenv("CONTENT_LAB_ADVERTISE_ZERO_REASONS", "1")
    import services.control_plane_sources as sources
    import services.dossier_ingredients as ingredients
    import services.page_source_library as page_library
    import services.source_dna_registry as registry

    for module in (sources, ingredients, page_library, registry):
        monkeypatch.setattr(module, "HELD_MASTER_SHAS", HELD_MASTER_SHAS | {HELD})


def _intent():
    return master_pages(
        PAGE_ID,
        handle=HANDLE,
        content_niche="POV - Dirtbike",
        content_engine="sourced_video",
        vault_url=f"https://shipstream.test/vault/{HANDLE}",
    )


def _manifest(shas):
    intent, _ = _intent()
    return {
        "schema": "shipstream.source-manifest.v1",
        "page": HANDLE,
        "notion": {
            "pageId": intent["notionPageId"],
            "contentEngine": intent["contentEngine"],
            "contentNiche": intent["contentNiche"],
            "serviceMode": intent["automationMode"],
        },
        "format": FORMAT,
        "sourceAuthority": {
            "kind": "historical_posted_cut_recovery",
            "pageHandle": HANDLE,
            "notionPageId": intent["notionPageId"],
            "pageBound": True,
            "replacementEligible": True,
        },
        "master": None,
        "historicalPostedCuts": [{
            "type": "historical_posted_cut",
            "pageHandle": HANDLE,
            "notionPageId": intent["notionPageId"],
            "sha256": sha,
            "bytes": 12_345_678 + index,
            "storageKey": f"vault/{HANDLE}/pool/{sha}.mp4",
            "uploadedAt": f"2026-08-25T20:3{index}:39.194Z",
            "media": {"durationSeconds": 600.0},
        } for index, sha in enumerate(shas)],
        "cuts": [],
    }


def _use_library(monkeypatch, shas):
    import services.shipstream_source_manifest as source_manifest

    raw = json.dumps(_manifest(shas)).encode()
    monkeypatch.setattr(source_manifest, "_fetch_manifest", lambda _url: raw)
    intent, _ = _intent()
    return source_manifest.load_shipstream_source_dna_library(
        intent, page_id=PAGE_ID, expected_format=FORMAT,
    )


def _publication(library_id, recipe_version="dossier-skipretired0001"):
    intent, revision = _intent()
    catalog = build_dossier_ingredient_catalog(PAGE_ID, intent, revision)
    production = {
        "catalogVersion": "",
        "providerId": None,
        "modelId": None,
        "promptModuleId": None,
        "referenceSetId": None,
        "sourceLibraryId": library_id,
        "variationValues": {},
        "controls": {"cutDurationMs": 6_000},
    }
    production["catalogVersion"] = catalog_selection_version(catalog, FORMAT, production)
    spec = {
        "schema": "dossier.recipe-spec.v3",
        "masterPages": intent,
        "masterPagesHash": revision,
        "production": production,
        "renderTreatment": {
            "stylePreset": None, "filters": {}, "captionStyle": {},
            "clipSpeed": 1.0, "clipCrop": {"zoom": 1.0, "focusX": 0.5, "focusY": 0.5},
        },
        "demand": {"formatMix": {FORMAT: 1.0}},
    }
    canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return {
        "schema": recipes.REQUEST_SCHEMA,
        "pageId": PAGE_ID,
        "lane": recipes.LANE,
        "recipeId": f"{FORMAT}:master",
        "engine": "sourced_video",
        "recipeVersion": recipe_version,
        "dossierRevision": "rev-skip-retired",
        "recipeSpecHash": "sha256:" + hashlib.sha256(canonical.encode()).hexdigest(),
        "recipeSpecCanonical": canonical,
    }


def _headers(idempotency):
    return {
        "Authorization": f"Bearer {TOKEN}",
        "X-RT-Lane": recipes.LANE,
        "X-RT-Page-Id": PAGE_ID,
        "Idempotency-Key": idempotency,
    }


def _job_body(payload, quantity=3):
    spec = json.loads(payload["recipeSpecCanonical"])
    return {
        "pageId": PAGE_ID,
        "lane": recipes.LANE,
        "engine": payload["engine"],
        "lockedRecipeId": payload["recipeId"],
        "recipeVersion": payload["recipeVersion"],
        "quantity": quantity,
        "constraints": {},
        "sourceIsolation": {"partitionKey": f"page:{PAGE_ID}"},
        "policyHash": "sha256:policy",
        "masterPages": spec["masterPages"],
        "masterPagesHash": spec["masterPagesHash"],
    }


@pytest.fixture
def page(monkeypatch, tmp_path):
    """A Lab app whose page publication binds a ShipStream library of ``shas``."""
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    monkeypatch.setenv("CONTENT_LAB_RECIPE_ROOT", str(tmp_path / "recipes"))
    monkeypatch.setattr(cp, "_jobs_path", lambda: tmp_path / "jobs.json")
    monkeypatch.setattr(cp, "_generation_root", lambda: tmp_path / "generated")
    monkeypatch.setattr(cp, "_start_dossier_source", lambda *_args, **_kwargs: None)
    intent, revision = _intent()
    bind_current_intent(monkeypatch, cp, intent, revision)
    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    app.include_router(recipes.router, prefix="/api/control-plane")
    client = TestClient(app)

    def bind(shas):
        library = _use_library(monkeypatch, shas)
        payload = _publication(library.library_id)
        registered = client.post(
            "/api/control-plane/v1/recipes", json=payload, headers=_headers("skip-register-0001"),
        )
        assert registered.status_code == 200, registered.text
        return library, payload

    return client, bind


def _capability(client):
    response = client.get(
        "/api/control-plane/v1/capabilities",
        headers={"X-RT-Page-Id": PAGE_ID, "Authorization": f"Bearer {TOKEN}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


MIXED = [
    pytest.param([RETIRED, CLEAN_A], {RETIRED}, id="retired-first+clean"),
    pytest.param([CLEAN_A, RETIRED, CLEAN_B], {RETIRED}, id="clean+retired+clean"),
    pytest.param([HELD, CLEAN_A], {HELD}, id="held+clean"),
    pytest.param([RETIRED, HELD, CLEAN_B], {RETIRED, HELD}, id="retired+held+clean"),
]


@pytest.mark.parametrize("shas, blocked", MIXED)
def test_mixed_library_resolves_to_its_clean_masters_only(monkeypatch, shas, blocked):
    library = _use_library(monkeypatch, shas)
    assert {master.sha256 for master in library.masters} == set(shas)
    resolved = resolve_source_recipe(_publication(library.library_id))
    assert resolved is not None
    assert {master.sha256 for master in resolved.masters} == set(shas) - blocked
    # The published library identity does not move.
    assert (resolved.source_library_id, resolved.source_library_hash) == (library.library_id, library.sha256)
    cuts = plan_source_cuts(resolved, 12, set())
    assert cuts
    assert not {cut.master.sha256 for cut in cuts} & blocked


@pytest.mark.parametrize("shas, blocked", MIXED)
def test_mixed_library_cuts_from_clean_masters_on_both_routes(page, shas, blocked):
    client, bind = page
    _, payload = bind(shas)
    body = _capability(client)
    rows = [row for row in body["capabilities"] if row["recipeId"] == payload["recipeId"]]
    assert rows and rows[0]["maxQuantity"] > 0, body
    created = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-mixed"),
    )
    assert created.status_code == 200, created.text
    job = cp._load_jobs()["jobs"][created.json()["jobId"]]
    cut_shas = {cut["masterSha256"] for cut in job["sourceCuts"]}
    assert len(job["sourceCuts"]) == 3
    assert cut_shas and not cut_shas & blocked


ALL_BLOCKED = [
    pytest.param([RETIRED], SOURCE_MASTER_RETIRED, id="lone-retired-single-original-primary"),
    pytest.param([HELD], SOURCE_MASTER_HELD, id="lone-held"),
    pytest.param([RETIRED, HELD], SOURCE_MASTER_RETIRED, id="retired+held"),
]


@pytest.mark.parametrize("shas, reason", ALL_BLOCKED)
def test_all_blocked_library_refuses_with_named_reason(monkeypatch, shas, reason):
    library = _use_library(monkeypatch, shas)
    reasons: list[str] = []
    assert resolve_source_recipe(_publication(library.library_id), refusal_reasons=reasons) is None
    assert reasons == [reason]


LATER_RETIRED = "c" * 64
LATER_HELD = "d" * 64


def _block_after_publication(monkeypatch, retired=(), held=()):
    """Retire / hold masters AFTER the page published, as in production: the
    publication was registered while its library was clean."""
    import services.control_plane_sources as sources
    import services.dossier_ingredients as ingredients
    import services.page_source_library as page_library
    import services.source_dna_registry as registry

    for module in (sources, ingredients, page_library, registry):
        monkeypatch.setattr(module, "RETIRED_MASTER_SHAS", RETIRED_MASTER_SHAS | set(retired))
        monkeypatch.setattr(module, "HELD_MASTER_SHAS", HELD_MASTER_SHAS | set(held))


@pytest.mark.parametrize("retired, held, reason", [
    pytest.param([LATER_RETIRED], [], SOURCE_MASTER_RETIRED, id="lone-retired-single-original-primary"),
    pytest.param([], [LATER_HELD], SOURCE_MASTER_HELD, id="lone-held"),
    pytest.param([LATER_RETIRED], [LATER_HELD], SOURCE_MASTER_RETIRED, id="retired+held"),
])
def test_all_blocked_library_names_its_reason_on_both_routes(page, monkeypatch, retired, held, reason):
    client, bind = page
    _, payload = bind([*retired, *held])
    _block_after_publication(monkeypatch, retired, held)
    body = _capability(client)
    assert not [row for row in body["capabilities"] if row["recipeId"] == payload["recipeId"]]
    zero = [row for row in body["zeroPlanRecipes"] if row["recipeId"] == payload["recipeId"]]
    assert zero and zero[0]["zeroReason"] == reason, body
    refused = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-blocked"),
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == reason


@pytest.mark.parametrize("retired, held", [
    pytest.param([LATER_RETIRED], [], id="retired-after-publication"),
    pytest.param([], [LATER_HELD], id="held-after-publication"),
])
def test_mixed_library_keeps_cutting_when_a_master_is_blocked_after_publication(page, monkeypatch, retired, held):
    """The production case: the page published a clean library, then one of
    its masters was retired or held. It keeps cutting from the others."""
    client, bind = page
    _, payload = bind([*retired, *held, CLEAN_A])
    _block_after_publication(monkeypatch, retired, held)
    rows = [row for row in _capability(client)["capabilities"] if row["recipeId"] == payload["recipeId"]]
    assert rows and rows[0]["maxQuantity"] > 0
    created = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-later"),
    )
    assert created.status_code == 200, created.text
    job = cp._load_jobs()["jobs"][created.json()["jobId"]]
    assert {cut["masterSha256"] for cut in job["sourceCuts"]} == {CLEAN_A}


def test_clean_library_is_unchanged(page, monkeypatch):
    client, bind = page
    library, payload = bind([CLEAN_A, CLEAN_B])
    resolved = resolve_source_recipe(payload)
    assert resolved is not None and resolved.masters == library.masters
    rows = [row for row in _capability(client)["capabilities"] if row["recipeId"] == payload["recipeId"]]
    assert rows and rows[0]["maxQuantity"] > 0
    created = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-clean"),
    )
    assert created.status_code == 200, created.text


@pytest.mark.parametrize("blocked", [RETIRED, HELD])
def test_the_planner_itself_never_cuts_a_blocked_master(monkeypatch, blocked):
    """Defence in depth: a recipe built any other way still never cuts one."""
    library = _use_library(monkeypatch, [CLEAN_A])
    clean = resolve_source_recipe(_publication(library.library_id))
    assert clean is not None
    (master,) = clean.masters
    smuggled = replace(master, sha256=blocked, source_id=f"history-{blocked}")
    mixed = replace(clean, masters=(smuggled, master))
    cuts = plan_source_cuts(mixed, 12, set())
    assert cuts and {cut.master.sha256 for cut in cuts} == {CLEAN_A}
    only_blocked = replace(clean, masters=(smuggled,))
    assert plan_source_cuts(only_blocked, 3, set()) == []
    expected = SOURCE_MASTER_RETIRED if blocked == RETIRED else SOURCE_MASTER_HELD
    assert explain_empty_source_plan(only_blocked, set()) == expected



# her-midnight-run and city.pines (lead 12-13 ruling): their source channels
# burn a location title into the picture at every stop, so each master cut
# from those videos is retired whole. Each page's ShipStream library binds ONE
# master, the current one, and it is retired, so neither page keeps a clean
# master there: the page goes to zero with the named reason. Libraries were
# published before the retire, as in production.
HER_MIDNIGHT_RUN = "4f4c6c588965b813d622b8c2f9ea0ce6ecef72f79ba73b7d9b85d17afa6b6e41"
CITY_PINES = "4e2a4757bc3999ece85072a1af189308e34c9e6f56679e9618e124a09ee4cb30"
LOCATION_TITLE_RETIRED = (
    HER_MIDNIGHT_RUN,
    "d198468ab411b440d8a5592df20425a66f266a2dfb715a46f8d154749549c9da",  # her, 83aIRXC9x00 60-660 s
    "26b306099ba92ec54bcd12a2bb1b40422e45906a8df6acdd51507ed67bcdff02",  # her, 83aIRXC9x00 700-1300 s
    CITY_PINES,
    "bfdcf82097ec560827c5527256475fdcb283b9b63bb03875ca5d0b6300e2fe2a",  # city, IzX4Uwj9RmM 60-660 s
)


def test_location_title_masters_are_retired_not_held():
    for sha in LOCATION_TITLE_RETIRED:
        assert sha in RETIRED_MASTER_SHAS and sha not in HELD_MASTER_SHAS, sha


def _published_before_block(monkeypatch, client_bind, shas, blocked):
    """Register the page while ``blocked`` were still cuttable, then restore
    the real lists, as happened in production."""
    import services.control_plane_sources as sources
    import services.dossier_ingredients as ingredients
    import services.page_source_library as page_library
    import services.source_dna_registry as registry

    modules = (sources, ingredients, page_library, registry)
    for module in modules:
        monkeypatch.setattr(module, "RETIRED_MASTER_SHAS", RETIRED_MASTER_SHAS - set(blocked))
        monkeypatch.setattr(module, "HELD_MASTER_SHAS", HELD_MASTER_SHAS - set(blocked))
    published = client_bind(shas)
    for module in modules:
        monkeypatch.setattr(module, "RETIRED_MASTER_SHAS", RETIRED_MASTER_SHAS)
        monkeypatch.setattr(module, "HELD_MASTER_SHAS", HELD_MASTER_SHAS)
    return published


@pytest.mark.parametrize("sha", [
    pytest.param(HER_MIDNIGHT_RUN, id="her-midnight-run"),
    pytest.param(CITY_PINES, id="city-pines"),
])
def test_her_and_city_libraries_as_published_keep_no_clean_master(page, monkeypatch, sha):
    """The page's library as published (one master, now retired) still parses,
    and the page is refused with source_master_retired on both routes."""
    client, bind = page
    library, payload = _published_before_block(monkeypatch, bind, [sha], [sha])
    assert [master.sha256 for master in library.masters] == [sha]
    body = _capability(client)
    assert not [row for row in body["capabilities"] if row["recipeId"] == payload["recipeId"]]
    zero = [row for row in body["zeroPlanRecipes"] if row["recipeId"] == payload["recipeId"]]
    assert zero and zero[0]["zeroReason"] == SOURCE_MASTER_RETIRED, body
    refused = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-location-title-live"),
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == SOURCE_MASTER_RETIRED


@pytest.mark.parametrize("sha", LOCATION_TITLE_RETIRED)
def test_no_window_is_planned_from_a_location_title_master(monkeypatch, sha):
    """Next to a clean master, the retired master is skipped, never cut."""
    library = _use_library(monkeypatch, [sha, CLEAN_A])
    assert {master.sha256 for master in library.masters} == {sha, CLEAN_A}
    resolved = resolve_source_recipe(_publication(library.library_id))
    assert resolved is not None
    assert {master.sha256 for master in resolved.masters} == {CLEAN_A}
    cuts = plan_source_cuts(resolved, 12, set())
    assert cuts and {cut.master.sha256 for cut in cuts} == {CLEAN_A}
    # The planner drops it even when a recipe carries it anyway.
    (clean,) = resolved.masters
    smuggled = replace(clean, sha256=sha, source_id=f"history-{sha}")
    cuts = plan_source_cuts(replace(resolved, masters=(smuggled, clean)), 12, set())
    assert cuts and {cut.master.sha256 for cut in cuts} == {CLEAN_A}
    assert plan_source_cuts(replace(resolved, masters=(smuggled,)), 3, set()) == []


@pytest.mark.parametrize("sha", LOCATION_TITLE_RETIRED)
def test_no_job_cut_comes_from_a_location_title_master(page, monkeypatch, sha):
    """Through /capabilities and POST /v1/jobs, published before the retire."""
    client, bind = page
    _, payload = _published_before_block(monkeypatch, bind, [sha, CLEAN_A], [sha])
    rows = [row for row in _capability(client)["capabilities"] if row["recipeId"] == payload["recipeId"]]
    assert rows and rows[0]["maxQuantity"] > 0
    created = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-location-title"),
    )
    assert created.status_code == 200, created.text
    job = cp._load_jobs()["jobs"][created.json()["jobId"]]
    assert len(job["sourceCuts"]) == 3
    assert {cut["masterSha256"] for cut in job["sourceCuts"]} == {CLEAN_A}


# izzyfliessolo (lead 12-13 ruling): four earlier masters from the same
# "Beautiful World 4K & Film Music" channel as the already retired 40da2ab7 and
# 4fa225e5 keep the channel mark at bottom centre for their whole length, so
# each is retired whole. izzy's ShipStream library binds ONE master: today it
# is 40da2ab7 (already retired), and these four sit in its previousMasters, so
# pointing the page back at any of them must still give zero cuts.
IZZY_CURRENT = "40da2ab7902577407d471052d7dfb07431a8da5164eed3844dbd9d18974d391a"
IZZY_CHANNEL_MARK_RETIRED = (
    "400919d4a86fd2b6631a09268934cd08b739693f298c790a095b72eac407dcba",  # 339 s
    "8dfafbc2385ca61b7a9b35958a3179530ab4159fc0eed720ac411e5e3940f651",  # 600 s
    "fa5a8c630535623d522064721220469f5f7a47038918fbfd2b9d28d431cf94d7",  # 73 s
    "b471c36ef6258e71f7ab7b961dbfd1505f3f55b3b531dfb4646c92f2e155fe20",  # 600 s, plus a channel card at 574.5-578.5 s
)


def test_izzy_channel_mark_masters_are_retired_not_held():
    for sha in (IZZY_CURRENT, *IZZY_CHANNEL_MARK_RETIRED):
        assert sha in RETIRED_MASTER_SHAS and sha not in HELD_MASTER_SHAS, sha


@pytest.mark.parametrize("sha", [
    pytest.param(IZZY_CURRENT, id="izzy-current-40da2ab7"),
    *[pytest.param(sha, id=f"izzy-previous-{sha[:8]}") for sha in IZZY_CHANNEL_MARK_RETIRED],
])
def test_izzy_library_bound_to_one_marked_master_keeps_no_clean_master(page, monkeypatch, sha):
    """izzy's library with its one master (current or a previous one) still
    parses, and the page is refused with source_master_retired on both routes."""
    client, bind = page
    library, payload = _published_before_block(monkeypatch, bind, [sha], [sha])
    assert [master.sha256 for master in library.masters] == [sha]
    body = _capability(client)
    assert not [row for row in body["capabilities"] if row["recipeId"] == payload["recipeId"]]
    zero = [row for row in body["zeroPlanRecipes"] if row["recipeId"] == payload["recipeId"]]
    assert zero and zero[0]["zeroReason"] == SOURCE_MASTER_RETIRED, body
    refused = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-izzy-mark-live"),
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == SOURCE_MASTER_RETIRED


@pytest.mark.parametrize("sha", IZZY_CHANNEL_MARK_RETIRED)
def test_no_window_is_planned_from_an_izzy_channel_mark_master(monkeypatch, sha):
    """Next to a clean master, the retired master is skipped, never cut."""
    library = _use_library(monkeypatch, [sha, CLEAN_A])
    assert {master.sha256 for master in library.masters} == {sha, CLEAN_A}
    resolved = resolve_source_recipe(_publication(library.library_id))
    assert resolved is not None
    assert {master.sha256 for master in resolved.masters} == {CLEAN_A}
    cuts = plan_source_cuts(resolved, 12, set())
    assert cuts and {cut.master.sha256 for cut in cuts} == {CLEAN_A}
    # The planner drops it even when a recipe carries it anyway.
    (clean,) = resolved.masters
    smuggled = replace(clean, sha256=sha, source_id=f"history-{sha}")
    cuts = plan_source_cuts(replace(resolved, masters=(smuggled, clean)), 12, set())
    assert cuts and {cut.master.sha256 for cut in cuts} == {CLEAN_A}
    assert plan_source_cuts(replace(resolved, masters=(smuggled,)), 3, set()) == []


@pytest.mark.parametrize("sha", IZZY_CHANNEL_MARK_RETIRED)
def test_no_job_cut_comes_from_an_izzy_channel_mark_master(page, monkeypatch, sha):
    """Through /capabilities and POST /v1/jobs, published before the retire."""
    client, bind = page
    _, payload = _published_before_block(monkeypatch, bind, [sha, CLEAN_A], [sha])
    rows = [row for row in _capability(client)["capabilities"] if row["recipeId"] == payload["recipeId"]]
    assert rows and rows[0]["maxQuantity"] > 0
    created = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-izzy-mark"),
    )
    assert created.status_code == 200, created.text
    job = cp._load_jobs()["jobs"][created.json()["jobId"]]
    assert len(job["sourceCuts"]) == 3
    assert {cut["masterSha256"] for cut in job["sourceCuts"]} == {CLEAN_A}


# healing.in.the.hills and izzyfliessolo (owner 12-14 ruling): masters whose
# crop leaves another channel's mark out of frame. Cropping is no cure, so the
# masters are retired like the uploads they were cut from.
CROPPED_MARK_RETIRED = (
    "53baa32e55ce5b3632d7f920b99558151cc97431c958771bc443b78914e5cc36",  # healing, YouTube Owz-bv6s6oM
    "9bae04e71f5159c1ecf340cb504df561b014a278ac386a17588ca170bfe1bb57",
    "d7a0a245d5da371217c132f403bed902ffc2dc836d0f2b062630a8c79d3102ca",
    "7511cfa8a719736ac2d3fda73495f63003c67303e1e2e80219d6258d5d8c3fa2",
    "8752f50fb137ec50ffc04fef142730599d9adc737b733aa8b1c0b6b51b7a334b",  # izzy, YouTube a-8XiE7W7u4
    # Every other master cut from a video where another channel's mark shows.
    "4e1ee5cb7d34dfd473382fc51c2180b7b45a9aeab4495741ac5e79785a6ecaf0",  # healing.in.the.hills
    "f341e4995bb7173d865eed59b3c18ac50e0c08a0f7fefe2233f5f26c6d6e55e5",  # healing.in.the.hills
    "1316ec4a1d7bd43ee8aacbe8485eae3bb922062c6add4f5818d2dccaa2481923",  # healing.in.the.hills, pool clip
    "d9f9752eee4c6c30095a35947ca31a1c66edcf9ef7c8a77f832943d389e34186",  # healing.in.the.hills, pool clip
    "882ea386ab19c1e1297068d1e71bfc6e9d147e63320c2ca91372b5c22a6879f0",  # thingsleftunsaid52
    "cd6988f8dddb68faec4df2d924a8c62e06db8121430b18cf70d6a914caed2dbe",  # thingsleftunsaid52
    "ea72b757093442f6a54d08aeedc3366c78b87de2b82a5daffbcac62192c6cb48",  # lovenightwalks
    "1486b7bd25343340d1d42f6483bfcdf1de074a841986892fd71c28bdc9fbda51",  # fog.line72
    "6f8e9a578b2d556fc04976179e009d63964e286f162f8388f2894c41b9791864",  # ellie.dayze
    "e0ffaadaf91481abe150ab3af0fab589476a2a3821f073b33838b610f22bca15",  # ellie.dayze
    "067a25a7f096ea099e5a705f38cdde07c3fd4bb463924da314055f34f99ad0a8",  # dashboardconfessions0
    "1472b2e22a8797a2f9f6a8e3a71c557dcf1e10109d7faf4088e58424d100a070",  # dashboardconfessions0
    "759101af6ea673f9a1388d231def2b65f49fc7a03a641492e3ae88c4d11e0dd4",  # dashboardconfessions0
    "8785a4ea1a33e4bd1438f5023064037be6673f5e1cbe8a1bc35b142c2b54930d",  # dashboardconfessions0
    "e02051a0164e5b7a0f5be6ed33931658f5f308ad63c97ec507e402d25d99b7e1",  # dashboardconfessions0
    "2129ed36828a401d9e73b25c548d016ead5c5c8427c9775bb66a7d335fb0a255",  # friend.tech11
    "696810955160b6b634e80c71bc6f054c684e80118fe5d20823766bec32aba7a1",  # friend.tech11
    "f78294dc0cc29e9d076b0c0669ac84f96ff2369f4d1e1671fcf20501dfecac1b",  # friend.tech11
    "80ab0f4b80315b44169e11b3a23eb685e0fb7be1ffad949386b96e283f9e118f",  # tinroof.lou
    "4de042ddd5d0f6e3eaafc59d533238bdbd128ba36e7269bdd5871d8182851626",  # lovenightwalks
    "7c41131175e4b244b6a67dec15e6f902b6b3645ea77715419491ef534bd1ba55",  # lovenightwalks
    "9fe8f9335d685a2402e4287f862fff758d05bbf788d46853ce99058d8dcd4839",  # lovenightwalks
)
# Lead 12-14 ruling: other people's own films with recognisable faces, and four
# masters with another channel's mark. Refused the same way.
OTHERS_FOOTAGE_RETIRED = (
    "fe100ca026342ca5f2192f52f4c6496f7a65d90b96ebe4ca476547018a83711c",
    "11012025b9db971dd139b5da7cc9e6924ff0d76cd0d99d3f3ddefcd95b6e44e1",
    "1ae9e00d30d44c6a4ed606fbb539199cb39e9adb0c2a20476b970f3b49a49c84",
    "121d341d6c304233253febbef4bd43feb6092dc234bf2ad025331af9149e8fae",  # dohardthings80
    "58f7de761bb01e332a731f7c5dad0675544638b981611c8ecdfd30e39aba184c",  # dohardthings80
    "04ba5432ce66c363413f7205c4f1ee69c048faac40ff08af2c97f68390cbf7cb",  # head.spinz.mp3
    "5244c1cb3baa4cf074da9ff324580f1e9e842801981ba085b6c6c8ed350f2d31",  # head.spinz.mp3
    "3c0dce51cc39f9d03cb701b80d90a5bd4aed56e7be40ea918cd8f093723760cd",  # bluehour.kindling
    "a2f1587b763984cd078d2573172193c86673d7080e5b721754072681066b1cd3",  # friend.tech11
)


@pytest.mark.parametrize("sha", CROPPED_MARK_RETIRED + OTHERS_FOOTAGE_RETIRED, ids=lambda sha: sha[:8])
def test_no_window_is_planned_from_a_cropped_mark_master(monkeypatch, sha):
    """Next to a clean master, the retired one is skipped, never cut."""
    library = _use_library(monkeypatch, [sha, CLEAN_A])
    resolved = resolve_source_recipe(_publication(library.library_id))
    assert resolved is not None
    assert {master.sha256 for master in resolved.masters} == {CLEAN_A}
    cuts = plan_source_cuts(resolved, 12, set())
    assert cuts and {cut.master.sha256 for cut in cuts} == {CLEAN_A}


@pytest.mark.parametrize("sha", CROPPED_MARK_RETIRED + OTHERS_FOOTAGE_RETIRED, ids=lambda sha: sha[:8])
def test_a_library_bound_to_a_cropped_mark_master_is_refused_as_retired(page, monkeypatch, sha):
    """Published while the master was cuttable, bound to it alone: the library
    still parses, and the page is refused with source_master_retired on both routes."""
    assert sha in RETIRED_MASTER_SHAS and sha not in HELD_MASTER_SHAS
    client, bind = page
    library, payload = _published_before_block(monkeypatch, bind, [sha], [sha])
    assert [master.sha256 for master in library.masters] == [sha]
    body = _capability(client)
    assert not [row for row in body["capabilities"] if row["recipeId"] == payload["recipeId"]]
    zero = [row for row in body["zeroPlanRecipes"] if row["recipeId"] == payload["recipeId"]]
    assert zero and zero[0]["zeroReason"] == SOURCE_MASTER_RETIRED, body
    refused = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-cropped-mark"),
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == SOURCE_MASTER_RETIRED


# lola-veill: every frame of YouTube viLVqF3ytHM carries a fixed "Scenic
# Relaxation Films" mark that only the page's crop kept out. The owner's answer
# is no cropping to hide a mark, so its three masters are RETIRED (lead 12-14).
LOLA_SCENIC_RETIRED = (
    "4f287f3bdbc84810536675404541895ad89d4f98fa55441b4dba0dfafd576bcf",
    "df207359064e8f06aab8dc8bc893b1a3a99c0d8c100b611fa0f602c21ed2037c",
    "feb3c8b24a80723d346b62fc33880408474ca8f5dd52cdb04c62b0b5d77f45f7",
)


@pytest.mark.parametrize("sha", LOLA_SCENIC_RETIRED, ids=lambda sha: sha[:8])
def test_lola_scenic_masters_are_retired_not_held(sha):
    assert sha in RETIRED_MASTER_SHAS
    assert sha not in HELD_MASTER_SHAS


def test_lola_library_as_bound_today_is_refused_as_retired(page, monkeypatch):
    """lola's library with its three masters, published while they were
    cuttable, still parses, and the page is refused with source_master_retired."""
    client, bind = page
    shas = list(LOLA_SCENIC_RETIRED)
    library, payload = _published_before_block(monkeypatch, bind, shas, shas)
    assert [master.sha256 for master in library.masters] == shas
    body = _capability(client)
    assert not [row for row in body["capabilities"] if row["recipeId"] == payload["recipeId"]]
    zero = [row for row in body["zeroPlanRecipes"] if row["recipeId"] == payload["recipeId"]]
    assert zero and zero[0]["zeroReason"] == SOURCE_MASTER_RETIRED, body
    refused = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-lola-scenic-retired"),
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == SOURCE_MASTER_RETIRED


@pytest.mark.parametrize("sha", LOLA_SCENIC_RETIRED, ids=lambda sha: sha[:8])
def test_no_window_is_planned_from_a_lola_scenic_master(monkeypatch, sha):
    """Next to a clean master, a retired lola master is skipped, never cut."""
    library = _use_library(monkeypatch, [sha, CLEAN_A])
    resolved = resolve_source_recipe(_publication(library.library_id))
    assert resolved is not None
    assert {master.sha256 for master in resolved.masters} == {CLEAN_A}
    cuts = plan_source_cuts(resolved, 12, set())
    assert cuts and {cut.master.sha256 for cut in cuts} == {CLEAN_A}


# snowedin.cozy and pen.pal3 (coordinator 12-14 ruling): every master cut from
# the "Scenes By Sevy" video YouTube fKwwyst4e6M is another channel's footage.
SEVY_SNOWEDIN_CURRENT = "6e8db40948400c0936e99c621a73a32a09085b68d6a2d7a9d9eefd8b13c90728"
SEVY_VIDEO_RETIRED = (
    SEVY_SNOWEDIN_CURRENT,
    "117775dd342ca0f2771f2a68d9f4b3b04260a29d180659c49bfdfa21b1427de2",  # snowedin.cozy, earlier
    "c883570f6d72645c25f697658d870de09f31d80862265a42b880d44c8d247ae7",  # the rest: pen.pal3
    "955966d55abbd3580575a5b1e9aae1234be1a5f01fafa5b765497e0981dd4bfb",
    "69cc956f2823a9fb2ef737b60d78c421b014f4c7d64ba7e6555857e4d7bfecb4",
    "7eaf07a49bb20277397567f128080f16b58ae37ae6de975ee58feeee898cd3c9",
    "3f40700c3b8515c40c83324c9cc4710a19d8be758d718ff359b56635378bdfb1",
)


@pytest.mark.parametrize("sha", SEVY_VIDEO_RETIRED, ids=lambda sha: sha[:8])
def test_an_order_bound_to_a_sevy_video_master_is_refused_as_retired(page, monkeypatch, sha):
    """A library published before the retire still parses with its master kept
    for history, but an order gets no clip and fails with source_master_retired,
    and no job is recorded."""
    assert sha in RETIRED_MASTER_SHAS and sha not in HELD_MASTER_SHAS
    client, bind = page
    library, payload = _published_before_block(monkeypatch, bind, [sha], [sha])
    assert [master.sha256 for master in library.masters] == [sha]
    body = _capability(client)
    assert not [row for row in body["capabilities"] if row["recipeId"] == payload["recipeId"]]
    zero = [row for row in body["zeroPlanRecipes"] if row["recipeId"] == payload["recipeId"]]
    assert zero and zero[0]["zeroReason"] == SOURCE_MASTER_RETIRED, body
    jobs_before = cp._load_jobs()["jobs"]
    refused = client.post(
        "/api/control-plane/v1/jobs", json=_job_body(payload), headers=_headers("skip-job-sevy-video"),
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == SOURCE_MASTER_RETIRED
    assert cp._load_jobs()["jobs"] == jobs_before
