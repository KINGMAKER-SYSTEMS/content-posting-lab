"""The Dossier ingredient view is a projection of existing authorities only."""

import copy
import json
import os
from pathlib import Path

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers.control_plane_dossier import REQUEST_SCHEMA, router
from routers.control_plane_recipes import LANE
from tests.master_pages_fixtures import master_pages
from tests.source_dna_fixture import isolate_source_dna_registry
from services.master_pages_contract import intent_hash


TOKEN = "test-control-plane-token"
PAGE_ID = "acct:truck-page"


@pytest.fixture(autouse=True)
def _isolated_source_dna(monkeypatch, tmp_path):
    isolate_source_dna_registry(monkeypatch, tmp_path)


def _client(monkeypatch) -> TestClient:
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    app = FastAPI()
    app.include_router(router, prefix="/api/control-plane")
    return TestClient(app)


def _request(content_niche="TRUCK", content_engine="ai_video"):
    intent, revision = master_pages(
        PAGE_ID,
        handle="truck.page",
        content_niche=content_niche,
        content_engine=content_engine,
    )
    return {
        "schema": REQUEST_SCHEMA,
        "masterPages": intent,
        "masterPagesHash": revision,
    }


def _headers():
    return {
        "Authorization": f"Bearer {TOKEN}",
        "X-RT-Lane": LANE,
        "X-RT-Page-Id": PAGE_ID,
    }


def _format(body, format_id):
    return next(entry for entry in body["formats"] if entry["formatId"] == format_id)


def _ingredient(format_entry, ingredient_id):
    return next(
        entry for entry in format_entry["ingredients"]
        if entry["ingredientId"] == ingredient_id
    )


def _production_selection(body, format_id, provider_id="hailuo"):
    selections = _format(body, format_id)["productionSelections"]
    return next(
        entry for entry in selections
        if entry["providerId"] == provider_id
    )


def _source_selection(body, format_id, library_id):
    return next(
        entry for entry in _format(body, format_id)["productionSelections"]
        if entry["sourceLibraryId"] == library_id
    )


def test_catalog_is_rooted_in_exact_master_pages_and_content_lab_registries(monkeypatch):
    response = _client(monkeypatch).post(
        "/api/control-plane/v1/dossier-ingredients",
        json=_request(),
        headers=_headers(),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["pageId"] == PAGE_ID
    assert body["masterPages"] == _request()["masterPages"]
    assert body["masterPagesHash"] == _request()["masterPagesHash"]
    assert body["currentFormatCandidates"] == ["truck-scenic", "truck-ugc"]
    assert body["catalogVersion"].startswith("sha256:")

    truck = _format(body, "truck-scenic")
    model = _ingredient(truck, "visual-model")
    prompt = _ingredient(truck, "prompt-module")
    assert model["binding"]["modelId"] == "minimax/hailuo-2.3"
    assert model["binding"]["defaults"] == {
        "duration": 6,
        "optimize_prompt": False,
        "resolution": "1080p",
    }
    hailuo = next(
        option for option in model["options"]
        if option["providerId"] == "hailuo"
    )
    assert hailuo["controls"]["duration"]["options"] == [6, 10]
    assert prompt["binding"]["template"].startswith("Extreme wide")
    assert "setting" in prompt["binding"]["variationGroups"]
    treatment = _ingredient(truck, "clip-treatment")
    assert _production_selection(body, "truck-scenic")["catalogVersion"].startswith("sha256:")
    assert treatment["kind"] == "render_treatment"
    assert treatment["binding"]["clipSpeed"] == {
        "type": "range", "minimum": 0.5, "maximum": 2.0, "default": 1.0,
    }
    assert treatment["binding"]["filters"] == {
        "brightness": {"type": "range", "minimum": 0.0, "maximum": 3.0, "step": 0.05, "default": 1.0, "label": "Brightness"},
        "contrast": {"type": "range", "minimum": 0.0, "maximum": 3.0, "step": 0.05, "default": 1.0, "label": "Contrast"},
        "saturation": {"type": "range", "minimum": 0.0, "maximum": 3.0, "step": 0.05, "default": 1.0, "label": "Saturation"},
        "warmth": {"type": "range", "minimum": -1.0, "maximum": 1.0, "step": 0.05, "default": 0.0, "label": "Warmth"},
        "fade": {"type": "range", "minimum": 0.0, "maximum": 1.0, "step": 0.05, "default": 0.0, "label": "Fade"},
        "grain": {"type": "range", "minimum": 0.0, "maximum": 1.0, "step": 0.05, "default": 0.0, "label": "Grain"},
        "vignette": {"type": "range", "minimum": 0.0, "maximum": 1.0, "step": 0.05, "default": 0.0, "label": "Vignette"},
    }


def test_non_slideshow_catalog_does_not_query_live_syzygy(monkeypatch):
    import services.dossier_ingredients as ingredients

    calls = []

    def unexpected_read(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("an unrelated slideshow library was queried")

    monkeypatch.setattr(ingredients, "load_syzygy_library", unexpected_read)
    request = _request()
    catalog = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )

    assert catalog["currentFormatCandidates"] == ["truck-scenic", "truck-ugc"]
    assert calls == []


def test_current_slideshow_library_read_finishes_inside_dossier_budget(monkeypatch):
    import services.dossier_ingredients as ingredients

    calls = []

    def unavailable(profile, master_pages, *, timeout):
        calls.append((profile.format_slug, master_pages["contentEngine"], timeout))
        raise ingredients.SyzygyError("test unavailable")

    monkeypatch.setattr(ingredients, "load_syzygy_library", unavailable)
    intent, revision = master_pages(
        PAGE_ID,
        handle="meme.page",
        content_niche="meme",
        content_engine="sourced_slideshow",
    )
    catalog = ingredients.build_dossier_ingredient_catalog(PAGE_ID, intent, revision)

    assert catalog["currentFormatCandidates"] == ["meme-slideshow"]
    assert calls == [(
        "meme-slideshow", "sourced_slideshow",
        ingredients.DOSSIER_LIBRARY_TIMEOUT_SECONDS,
    )]
    assert ingredients.DOSSIER_LIBRARY_TIMEOUT_SECONDS < 5


def test_selected_version_ignores_unrelated_format_authority_changes(monkeypatch):
    import services.dossier_ingredients as ingredients

    request = _request()
    before = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    selected_before = _production_selection(before, "truck-scenic")["catalogVersion"]
    original = ingredients._format_entry

    def changed_unrelated(
        contract, profile, catalog, model_options, page_id,
        shipstream_library=None, shipstream_status=None,
        shipstream_projection=None, master_pages=None,
    ):
        entry = original(
            contract, profile, catalog, model_options, page_id,
            shipstream_library, shipstream_status, shipstream_projection,
            master_pages,
        )
        if entry["formatId"] == "pov-night-core":
            entry = copy.deepcopy(entry)
            entry["review"]["gates"].append("new-unrelated-gate")
        return entry

    monkeypatch.setattr(ingredients, "_format_entry", changed_unrelated)
    after = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    assert after["formats"] != before["formats"]
    assert after["catalogVersion"] != before["catalogVersion"]
    assert _production_selection(after, "truck-scenic")["catalogVersion"] == selected_before


def test_selected_version_ignores_an_unused_same_niche_format(monkeypatch):
    import services.dossier_ingredients as ingredients

    request = _request()
    before = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    selected_before = _production_selection(before, "truck-scenic")["catalogVersion"]
    original = ingredients._format_entry

    def changed_unused_candidate(
        contract, profile, catalog, model_options, page_id,
        shipstream_library=None, shipstream_status=None,
        shipstream_projection=None, master_pages=None,
    ):
        entry = original(
            contract, profile, catalog, model_options, page_id,
            shipstream_library, shipstream_status, shipstream_projection,
            master_pages,
        )
        if entry["formatId"] == "truck-ugc":
            entry = copy.deepcopy(entry)
            entry["review"]["gates"].append("new-unused-candidate-gate")
        return entry

    monkeypatch.setattr(ingredients, "_format_entry", changed_unused_candidate)
    after = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    assert _production_selection(after, "truck-scenic")["catalogVersion"] == selected_before


def test_selected_version_ignores_an_unselected_model_option(monkeypatch):
    import services.dossier_ingredients as ingredients

    request = _request()
    before = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    selected_before = _production_selection(before, "truck-scenic")["catalogVersion"]
    original = ingredients._model_options

    def with_unused_model(catalog):
        options = copy.deepcopy(original(catalog))
        option = copy.deepcopy(options[0])
        option["providerId"] = "unused-provider"
        option["modelId"] = "unused/model"
        options.append(option)
        return options

    monkeypatch.setattr(ingredients, "_model_options", with_unused_model)
    after = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    assert _production_selection(after, "truck-scenic")["catalogVersion"] == selected_before


def test_selected_version_ignores_display_only_model_labels(monkeypatch):
    import services.dossier_ingredients as ingredients

    request = _request()
    before = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    selected_before = _production_selection(before, "truck-scenic")["catalogVersion"]
    original = ingredients._model_options

    def relabeled(catalog):
        options = copy.deepcopy(original(catalog))
        for option in options:
            if option["providerId"] == "hailuo":
                option["providerLabel"] = "Display label only"
                option["controls"]["duration"]["label"] = "Display duration only"
                option["controls"]["duration"]["note"] = "Display note only"
        return options

    monkeypatch.setattr(ingredients, "_model_options", relabeled)
    after = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    assert _production_selection(after, "truck-scenic")["catalogVersion"] == selected_before


def test_selected_source_version_ignores_an_unselected_page_library(monkeypatch):
    import services.dossier_ingredients as ingredients

    page_id = "tt-fixture-dirt-bike"
    intent, revision = master_pages(
        page_id, handle="fixture.dirt.bike",
        content_niche="POV - Dirtbike", content_engine="sourced_video",
    )
    before = ingredients.build_dossier_ingredient_catalog(page_id, intent, revision)
    library_id = "pov-dirt-bike-fixture-v1"
    selected_before = _source_selection(
        before, "pov-dirt-bike", library_id,
    )["catalogVersion"]
    original = ingredients._master_source_options

    def with_unused_source(
        format_slug, requested_page_id, shipstream_library=None,
    ):
        options = copy.deepcopy(original(
            format_slug, requested_page_id, shipstream_library,
        ))
        if options:
            unused = copy.deepcopy(options[0])
            unused["libraryId"] = "unused-page-library"
            unused["version"] = "sha256:" + "f" * 64
            options.append(unused)
        return options

    monkeypatch.setattr(ingredients, "_master_source_options", with_unused_source)
    after = ingredients.build_dossier_ingredient_catalog(page_id, intent, revision)
    assert _source_selection(
        after, "pov-dirt-bike", library_id,
    )["catalogVersion"] == selected_before


def test_selected_version_changes_with_its_exact_format_authority(monkeypatch):
    import services.dossier_ingredients as ingredients

    request = _request()
    before = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    selected_before = _production_selection(before, "truck-scenic")["catalogVersion"]
    original = ingredients._format_entry

    def changed_current(
        contract, profile, catalog, model_options, page_id,
        shipstream_library=None, shipstream_status=None,
        shipstream_projection=None, master_pages=None,
    ):
        entry = original(
            contract, profile, catalog, model_options, page_id,
            shipstream_library, shipstream_status, shipstream_projection,
            master_pages,
        )
        if entry["formatId"] == "truck-scenic":
            entry = copy.deepcopy(entry)
            entry["review"]["gates"].append("new-current-format-gate")
        return entry

    monkeypatch.setattr(ingredients, "_format_entry", changed_current)
    after = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    assert _production_selection(after, "truck-scenic")["catalogVersion"] != selected_before


def test_selected_version_differs_from_the_pinned_legacy_fleet_hash():
    import services.dossier_ingredients as ingredients

    request = _request()
    catalog = ingredients.build_dossier_ingredient_catalog(
        PAGE_ID, request["masterPages"], request["masterPagesHash"],
    )
    assert _production_selection(catalog, "truck-scenic")["catalogVersion"] not in (
        ingredients.PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS
    )


def test_live_legacy_exemption_is_bound_to_the_complete_immutable_publication():
    import services.dossier_ingredients as ingredients

    publications = (
        ingredients.PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS_BY_PUBLICATION
    )
    assert len(publications) == 27
    for key, catalog_version in publications.items():
        page_id, recipe_id, recipe_version, dossier_revision, recipe_spec_hash = key
        assert ingredients.is_pinned_legacy_catalog_version(
            catalog_version,
            page_id=page_id,
            recipe_id=recipe_id,
            recipe_version=recipe_version,
            dossier_revision=dossier_revision,
            recipe_spec_hash=recipe_spec_hash,
        )
        assert not ingredients.is_pinned_legacy_catalog_version(
            catalog_version,
            page_id=page_id,
            recipe_id=recipe_id,
            recipe_version=recipe_version,
            dossier_revision=dossier_revision + "-changed",
            recipe_spec_hash=recipe_spec_hash,
        )
        assert not ingredients.is_pinned_legacy_catalog_version(
            catalog_version,
            page_id=page_id,
            recipe_id=recipe_id,
            recipe_version=recipe_version,
            dossier_revision=dossier_revision,
            recipe_spec_hash="sha256:" + "f" * 64,
        )


def test_reference_and_source_slots_come_from_real_catalogs(monkeypatch):
    body = _client(monkeypatch).post(
        "/api/control-plane/v1/dossier-ingredients",
        json=_request(),
        headers=_headers(),
    ).json()
    boat_reference = _ingredient(_format(body, "boat-lake"), "reference-media")
    assert boat_reference["required"] is False
    assert boat_reference["binding"] is None

    dirtbike = _format(body, "pov-dirt-bike")
    master_source = _ingredient(dirtbike, "master-source-video")
    library = _ingredient(dirtbike, "approved-cut-library")
    treatment = _ingredient(dirtbike, "clip-treatment")
    assert master_source["status"] == "missing"
    assert "master-source-video:missing" in dirtbike["blockers"]
    assert library["status"] == "reference"
    assert library["binding"]["libraryId"] == "pov-dirt-bike-8791-20260828"
    assert library["binding"]["clipCount"] == 39
    assert library["binding"]["role"] == "approved_derivative_clips"
    assert library["binding"]["recutEligible"] is False
    assert library["binding"]["lineageStatus"] == "parent_source_and_cut_window_missing"
    assert len(library["binding"]["clips"]) == 39
    assert all(clip["parentSource"] is None and clip["cutWindow"] is None
               for clip in library["binding"]["clips"])
    assert treatment["binding"]["scope"] == "master_source_window"
    assert treatment["binding"]["recutWindow"] == "deterministic_varied_duration_without_replacement"
    assert treatment["binding"]["reservation"] == "active_jobs_and_completed_outputs"
    assert treatment["binding"]["output"] == {
        "aspectRatio": "9:16",
        "encodePreset": "tiktok_delivery_v1",
        "height": 1920,
        "width": 1080,
    }
    assert treatment["binding"]["controls"]["cutDurationMs"] == {
        "type": "range", "min": 5000, "max": 9000,
        "step": 1000, "default": 7000,
    }
    assert treatment["binding"]["clipSpeed"] == {
        "type": "range", "minimum": 0.5, "maximum": 2.0, "default": 1.0,
    }
    assert "window" not in treatment["binding"]

    coffee = _format(body, "coffee-tok")
    assert _ingredient(coffee, "visual-model")["status"] == "bound"
    selected = _production_selection(body, "coffee-tok", "wan-i2v-fast")
    assert selected["providerId"] == "wan-i2v-fast"
    assert selected["promptModuleId"] == "coffee"
    assert _ingredient(coffee, "prompt-module")["status"] == "bound"
    assert _ingredient(coffee, "reference-media")["status"] == "bound"
    assert _ingredient(coffee, "reference-media")["binding"]["sha256"] == "ee2dd41949eb6566a858db9c88ae9c9349dcc77a199d08088336143a4e1d1649"
    assert coffee["blockers"] == []

    construction = _format(body, "construction-scenic")
    assert _ingredient(construction, "visual-model")["status"] == "missing"
    assert _ingredient(construction, "prompt-module")["status"] == "missing"


def test_shipstream_page_source_is_bound_only_to_its_matching_format(monkeypatch):
    import services.dossier_ingredients as ingredients
    from services.shipstream_source_manifest import (
        load_shipstream_source_projection,
        parse_shipstream_source_projection,
    )

    page_id = "acct:operator:love-night"
    intent, revision = master_pages(
        page_id,
        handle="lovenightwalks",
        content_niche="POV — Night Core",
        content_engine="sourced_video",
        vault_url="https://shipstream.test/vault/lovenightwalks",
    )
    intent["notionPageId"] = "3c61465b-b829-8095-86ec-f979f90ee48a"
    intent["automationMode"] = "Operator"
    revision = intent_hash(intent)
    sha256 = "a" * 64
    cut_sha = "c" * 64
    manifest = {
        "schema": "shipstream.source-manifest.v1",
        "page": "lovenightwalks",
        "notion": {
            "pageId": intent["notionPageId"],
            "contentEngine": intent["contentEngine"],
            "contentNiche": intent["contentNiche"],
            "serviceMode": intent["automationMode"],
        },
        "format": "pov-night-core",
        "sourceAuthority": {
            "kind": "historical_posted_cut_recovery",
            "pageHandle": "lovenightwalks",
            "notionPageId": intent["notionPageId"],
            "pageBound": True,
            "replacementEligible": True,
        },
        "master": None,
        "historicalPostedCuts": [{
            "type": "historical_posted_cut",
            "pageHandle": "lovenightwalks",
            "notionPageId": intent["notionPageId"],
            "sha256": sha256,
            "storageKey": f"vault/lovenightwalks/pool/{sha256}.mp4",
            "bytes": 12_345_678,
            "uploadedAt": "2026-08-25T20:35:39.194Z",
            "media": {"durationSeconds": 10.01},
        }],
        "cuts": [{
            "ordinal": 0,
            "sha256": cut_sha,
            "storageKey": f"vault/lovenightwalks/pool/{cut_sha}.mp4",
            "parentSha256": sha256,
            "parentType": "historical_posted_cut",
            "sourceStartSeconds": 0.5,
            "sourceDurationSeconds": 6.0,
            "outputDurationSeconds": 6.0,
            "playbackSpeed": 1.0,
            "status": "ready",
            "review": "technical-pass-and-page-bound-historical-identity",
            "uploadedAt": "2026-09-01T21:25:40Z",
            "media": {
                "audioStreams": 0,
                "bytes": 5_000_000,
                "durationSeconds": 6.0,
                "fps": 30.0,
                "height": 1920,
                "pixelFormat": "yuv420p",
                "videoCodec": "h264",
                "width": 1080,
            },
        }],
    }
    projection = parse_shipstream_source_projection(
        json.dumps(manifest).encode(), intent, page_id=page_id,
    )
    library = projection.source_library
    current_projection = [projection]
    monkeypatch.setattr(
        ingredients, "load_shipstream_source_projection",
        lambda *args, **kwargs: current_projection[0],
    )
    catalog = ingredients.build_dossier_ingredient_catalog(
        page_id, intent, revision,
    )
    night = _format(catalog, "pov-night-core")
    master = _ingredient(night, "master-source-video")
    assert master["status"] == "bound"
    assert master["binding"]["libraryId"] == library.library_id
    assert master["binding"]["masters"][0]["storageKey"] == (
        f"vault/lovenightwalks/pool/{sha256}.mp4"
    )
    selected_version = _source_selection(
        catalog, "pov-night-core", library.library_id,
    )["catalogVersion"]
    assert selected_version.startswith("sha256:")
    approved = _ingredient(night, "approved-cut-library")
    assert approved["status"] == "reference"
    assert approved["binding"]["pageId"] == page_id
    assert approved["binding"]["clipCount"] == 1
    assert approved["binding"]["lineageStatus"] == "complete"
    assert approved["binding"]["clips"][0]["parentSource"] == {
        "sha256": sha256,
        "type": "historical_posted_cut",
    }
    assert approved["binding"]["clips"][0]["cutWindow"] == {
        "sourceStartSeconds": 0.5,
        "sourceDurationSeconds": 6.0,
        "outputDurationSeconds": 6.0,
        "playbackSpeed": 1.0,
    }
    scenic = _ingredient(_format(catalog, "pov-scenic"), "master-source-video")
    assert all(option["libraryId"] != library.library_id
               for option in scenic["options"])

    changed_manifest = copy.deepcopy(manifest)
    second_cut = copy.deepcopy(changed_manifest["cuts"][0])
    second_cut_sha = "d" * 64
    second_cut.update({
        "ordinal": 1,
        "sha256": second_cut_sha,
        "storageKey": f"vault/lovenightwalks/pool/{second_cut_sha}.mp4",
        "sourceStartSeconds": 1.5,
    })
    changed_manifest["cuts"].append(second_cut)
    current_projection[0] = parse_shipstream_source_projection(
        json.dumps(changed_manifest).encode(), intent, page_id=page_id,
    )
    after_refill = ingredients.build_dossier_ingredient_catalog(
        page_id, intent, revision,
    )
    assert after_refill["catalogVersion"] != catalog["catalogVersion"]
    assert _source_selection(
        after_refill, "pov-night-core", library.library_id,
    )["catalogVersion"] == selected_version

    invalid_cut_manifest = copy.deepcopy(manifest)
    invalid_cut_manifest["cuts"][0]["parentSha256"] = "e" * 64
    current_projection[0] = load_shipstream_source_projection(
        intent,
        page_id=page_id,
        fetch_manifest=lambda _url: json.dumps(invalid_cut_manifest).encode(),
    )
    invalid_cuts = ingredients.build_dossier_ingredient_catalog(
        page_id, intent, revision,
    )
    invalid_night = _format(invalid_cuts, "pov-night-core")
    assert _ingredient(invalid_night, "master-source-video")["status"] == "bound"
    approved = _ingredient(invalid_night, "approved-cut-library")
    assert approved["status"] == "invalid"
    assert approved["binding"] is None
    assert _source_selection(
        invalid_cuts, "pov-night-core", library.library_id,
    )["catalogVersion"] == selected_version


def test_newest_ready_shipstream_import_binds_over_legacy_source_dna(monkeypatch):
    """An imported vault master supersedes the page's registered source-dna master."""
    import services.dossier_ingredients as ingredients
    from services.shipstream_source_manifest import (
        parse_shipstream_source_projection,
    )

    page_id = "tt-fixture-dirt-bike"
    handle = "fixture.dirt.bike"
    notion_page_id = "3981465b-b829-8067-9317-eccc81093e4b"
    intent, _ = master_pages(
        page_id,
        handle=handle,
        content_niche="POV - Dirtbike",
        content_engine="sourced_video",
        vault_url=f"https://shipstream.test/vault/{handle}",
    )
    intent["notionPageId"] = notion_page_id
    intent["automationMode"] = "Automation"
    revision = intent_hash(intent)
    imported_sha = "a3073e1000b1a760e38dc8f054c422bbcf1bc9451101dd67e9e354c81148a6dd"
    manifest = {
        "schema": "shipstream.source-manifest.v1",
        "page": handle,
        "notion": {
            "pageId": notion_page_id,
            "contentEngine": "sourced_video",
            "contentNiche": "POV - Dirtbike",
            "serviceMode": "Automation",
        },
        "format": "pov-dirt-bike",
        "sourceAuthority": {
            "kind": "content_lab_page_source_import",
            "pageId": page_id,
            "pageHandle": handle,
            "notionPageId": notion_page_id,
            "replacementEligible": True,
        },
        "master": {
            "sha256": imported_sha,
            "storageKey": f"vault/{handle}/masters/{imported_sha}.mp4",
            "bytes": 99_140_709,
            "media": {"durationSeconds": 120.0},
            "originSourceUrl": "https://www.youtube.com/watch?v=vt5im2TRAKw",
            "originWindowSeconds": [0.0, 120.0],
            "registeredAt": "2026-10-01T18:13:51Z",
        },
        "historicalPostedCuts": [],
        "cuts": [],
        "updatedAt": "2026-10-01T18:13:51Z",
    }
    projection = parse_shipstream_source_projection(
        json.dumps(manifest).encode(), intent,
        page_id=page_id, expected_format="pov-dirt-bike",
    )
    monkeypatch.setattr(
        ingredients, "load_shipstream_source_projection", lambda *args, **kwargs: projection,
    )

    catalog = ingredients.build_dossier_ingredient_catalog(page_id, intent, revision)
    dirtbike = _format(catalog, "pov-dirt-bike")
    master = _ingredient(dirtbike, "master-source-video")

    assert master["status"] == "bound"
    assert master["binding"]["libraryId"] == projection.source_library.library_id
    assert master["binding"]["masters"][0]["sha256"] == imported_sha
    assert {option["libraryId"] for option in master["options"]} == {
        "pov-dirt-bike-fixture-v1",
        projection.source_library.library_id,
    }
    assert "master-source-video:selection_required" not in dirtbike["blockers"]


POOL = "pov-dirt-bike-fixture-v1"


HOUR = 3600
FUTURE = 10**10  # year 2286


@pytest.mark.parametrize(("published", "written", "follows_shipstream", "warns"), [
    pytest.param([], [], False, False, id="never-published"),
    pytest.param([POOL], [HOUR], False, False, id="publishes-its-pool"),
    pytest.param(["shipstream-older", POOL], [HOUR, 2 * HOUR], False, False, id="came-back-to-its-pool"),
    pytest.param([POOL, None], [HOUR, 2 * HOUR], False, False, id="newest-names-no-library"),
    # The page left its pool. The vault has since moved on to a newer import,
    # which must still bind, or the Worker could never switch the page to it.
    pytest.param([POOL, "shipstream-older"], [HOUR, 2 * HOUR], True, False, id="left-its-pool"),
    # A relock a minute after the switch names the same library: no order needed.
    pytest.param([POOL, "shipstream-older", "shipstream-older"], [HOUR, 2 * HOUR, 2 * HOUR + 60], True, False,
                 id="left-its-pool-then-relocked"),
    # File times that give no order (a copy or a restore loses them): the page
    # would have left its pool, but nothing changes and a warning is logged.
    pytest.param([POOL, "shipstream-older"], [HOUR, HOUR], False, True, id="times-equal"),
    pytest.param([POOL, "shipstream-older", "shipstream-older"], [HOUR, 2 * HOUR, 2 * HOUR], False, True,
                 id="newest-times-equal"),
    pytest.param([POOL, "shipstream-older"], [HOUR, HOUR + 60], False, True, id="times-bunched-by-a-copy"),
    pytest.param([POOL, "shipstream-older"], [0, HOUR], False, True, id="time-missing"),
    pytest.param([POOL, "shipstream-older"], [HOUR, FUTURE], False, True, id="time-in-the-future"),
])
def test_an_import_replaces_a_pooled_primary_only_after_the_page_left_its_pool(
    monkeypatch, tmp_path, caplog, published, written, follows_shipstream, warns,
):
    """A registered library holding a backup master is a reviewed page pool: a
    vault import is listed beside it and never bound over its primary while the
    page publishes the pool. A page whose newest recipe names another library
    has left the pool and follows ShipStream. File times are the only sign of
    which recipe is newest, so times that give no order change nothing."""
    import services.dossier_ingredients as ingredients
    from services.shipstream_source_manifest import (
        parse_shipstream_source_projection,
    )

    page_id = "tt-fixture-dirt-bike"
    handle = "fixture.dirt.bike"
    notion_page_id = "3981465b-b829-8067-9317-eccc81093e4b"
    intent, _ = master_pages(
        page_id,
        handle=handle,
        content_niche="POV - Dirtbike",
        content_engine="sourced_video",
        vault_url=f"https://shipstream.test/vault/{handle}",
    )
    intent["notionPageId"] = notion_page_id
    intent["automationMode"] = "Automation"
    revision = intent_hash(intent)
    imported_sha = "a3073e1000b1a760e38dc8f054c422bbcf1bc9451101dd67e9e354c81148a6dd"
    manifest = {
        "schema": "shipstream.source-manifest.v1",
        "page": handle,
        "notion": {
            "pageId": notion_page_id,
            "contentEngine": "sourced_video",
            "contentNiche": "POV - Dirtbike",
            "serviceMode": "Automation",
        },
        "format": "pov-dirt-bike",
        "sourceAuthority": {
            "kind": "content_lab_page_source_import",
            "pageId": page_id,
            "pageHandle": handle,
            "notionPageId": notion_page_id,
            "replacementEligible": True,
        },
        "master": {
            "sha256": imported_sha,
            "storageKey": f"vault/{handle}/masters/{imported_sha}.mp4",
            "bytes": 99_140_709,
            "media": {"durationSeconds": 120.0},
            "originSourceUrl": "https://www.youtube.com/watch?v=vt5im2TRAKw",
            "originWindowSeconds": [0.0, 120.0],
            "registeredAt": "2026-10-01T18:13:51Z",
        },
        "historicalPostedCuts": [],
        "cuts": [],
        "updatedAt": "2026-10-01T18:13:51Z",
    }
    projection = parse_shipstream_source_projection(
        json.dumps(manifest).encode(), intent,
        page_id=page_id, expected_format="pov-dirt-bike",
    )
    monkeypatch.setattr(
        ingredients, "load_shipstream_source_projection", lambda *args, **kwargs: projection,
    )

    # The isolated registry already holds the fixture library; add a backup so
    # it becomes a pooled library whose primary is never replaced by an import.
    registry = Path(ingredients.SOURCE_DNA_MANIFEST_DIR)
    pooled_path = registry / "pov-dirt-bike-fixture-v1.json"
    pooled = json.loads(pooled_path.read_bytes())
    backup = {**pooled["masters"][0], "role": "backup", "sourceId": "zz-backup-night", "sha256": "d" * 64,
              "storageKey": "source-dna/backup/" + "d" * 64 + ".mp4"}
    pooled["masters"].append(backup)
    pooled_path.write_bytes((json.dumps(pooled, sort_keys=True, separators=(",", ":")) + "\n").encode())

    recipes = tmp_path / "recipes"
    recipes.mkdir()
    monkeypatch.setenv("CONTENT_LAB_RECIPE_ROOT", str(recipes))
    monkeypatch.setattr("routers.control_plane_recipes._recipe_order_warned", set())
    # Names sort against publish order, so only the file time can pick the newest.
    rows = [(page_id, "pov-dirt-bike:master", library, at) for library, at in zip(published, written, strict=True)]
    # Newer recipes of another page or another format never count.
    rows += [("tt-other", "pov-dirt-bike:master", "shipstream-other", 9 * HOUR),
             (page_id, "pov-scenic:master", "shipstream-other", 9 * HOUR)]
    for order, (owner, recipe_id, library, at) in enumerate(rows):
        path = recipes / f"{9 - order}.json"
        path.write_text(json.dumps({
            "status": "registered", "pageId": owner, "recipeId": recipe_id,
            "recipeSpecCanonical": json.dumps({"production": {"sourceLibraryId": library}}),
        }))
        os.utime(path, (at, at))

    catalog = ingredients.build_dossier_ingredient_catalog(page_id, intent, revision)
    dirtbike = _format(catalog, "pov-dirt-bike")
    master = _ingredient(dirtbike, "master-source-video")

    assert master["status"] == "bound"
    assert master["binding"]["libraryId"] == (
        projection.source_library.library_id if follows_shipstream else POOL
    )
    assert (imported_sha in {item["sha256"] for item in master["binding"]["masters"]}) is follows_shipstream
    assert ("give no publish order" in caplog.text) is warns
    assert {option["libraryId"] for option in master["options"]} == {
        "pov-dirt-bike-fixture-v1",
        projection.source_library.library_id,
    }
    assert "master-source-video:selection_required" not in dirtbike["blockers"]


def test_shipstream_manifest_format_cannot_override_master_pages_niche(monkeypatch):
    import services.dossier_ingredients as ingredients
    import services.shipstream_source_manifest as source_manifest

    page_id = "acct:operator:love-night"
    intent, _ = master_pages(
        page_id,
        handle="lovenightwalks",
        content_niche="POV — Night Core",
        content_engine="sourced_video",
        vault_url="https://shipstream.test/vault/lovenightwalks",
    )
    intent["notionPageId"] = "3c61465b-b829-8095-86ec-f979f90ee48a"
    intent["automationMode"] = "Operator"
    revision = intent_hash(intent)
    sha256 = "b" * 64
    manifest = {
        "schema": "shipstream.source-manifest.v1",
        "page": "lovenightwalks",
        "notion": {
            "pageId": intent["notionPageId"],
            "contentEngine": intent["contentEngine"],
            "contentNiche": intent["contentNiche"],
            "serviceMode": intent["automationMode"],
        },
        "format": "pov-scenic",
        "sourceAuthority": {
            "kind": "historical_posted_cut_recovery",
            "pageHandle": "lovenightwalks",
            "notionPageId": intent["notionPageId"],
            "pageBound": True,
            "replacementEligible": True,
        },
        "master": None,
        "historicalPostedCuts": [{
            "type": "historical_posted_cut",
            "pageHandle": "lovenightwalks",
            "notionPageId": intent["notionPageId"],
            "sha256": sha256,
            "storageKey": f"vault/lovenightwalks/pool/{sha256}.mp4",
            "bytes": 12_345_678,
            "uploadedAt": "2026-08-25T20:35:39.194Z",
            "media": {"durationSeconds": 10.01},
        }],
    }
    monkeypatch.setattr(
        source_manifest, "_fetch_manifest", lambda _url: json.dumps(manifest).encode(),
    )
    catalog = ingredients.build_dossier_ingredient_catalog(page_id, intent, revision)
    night = _format(catalog, "pov-night-core")
    assert _ingredient(night, "master-source-video")["status"] == "invalid"
    assert "master-source-video:invalid" in night["blockers"]
    scenic = _ingredient(_format(catalog, "pov-scenic"), "master-source-video")
    assert all(option.get("masters", [{}])[0].get("sha256") != sha256
               for option in scenic["options"])


def test_request_fails_closed_on_auth_lane_or_master_pages_drift(monkeypatch):
    client = _client(monkeypatch)
    request = _request()
    assert client.post(
        "/api/control-plane/v1/dossier-ingredients", json=request,
        headers={**_headers(), "Authorization": "Bearer wrong"},
    ).status_code == 401
    assert client.post(
        "/api/control-plane/v1/dossier-ingredients", json=request,
        headers={**_headers(), "X-RT-Lane": "other"},
    ).status_code == 400
    request["masterPagesHash"] = "sha256:" + "0" * 64
    assert client.post(
        "/api/control-plane/v1/dossier-ingredients", json=request,
        headers=_headers(),
    ).status_code == 409


def test_request_refuses_invalid_page_id_body_fields_and_schema(monkeypatch):
    import routers.control_plane_dossier as dossier_router

    def unexpected_catalog_build(*_args, **_kwargs):
        raise AssertionError("catalog builder must not run on invalid requests")

    monkeypatch.setattr(
        dossier_router,
        "build_dossier_ingredient_catalog",
        unexpected_catalog_build,
    )
    client = _client(monkeypatch)
    request = _request()

    bad_page_id = client.post(
        "/api/control-plane/v1/dossier-ingredients",
        json=request,
        headers={**_headers(), "X-RT-Page-Id": "acct:truck page"},
    )
    assert bad_page_id.status_code == 400
    assert bad_page_id.json()["detail"] == "X-RT-Page-Id is invalid"

    extra_field = client.post(
        "/api/control-plane/v1/dossier-ingredients",
        json={**request, "extra": "smuggled"},
        headers=_headers(),
    )
    assert extra_field.status_code == 400
    assert extra_field.json()["detail"] == (
        "dossier ingredient request fields do not match the contract"
    )

    missing_field = client.post(
        "/api/control-plane/v1/dossier-ingredients",
        json={"schema": REQUEST_SCHEMA, "masterPages": request["masterPages"]},
        headers=_headers(),
    )
    assert missing_field.status_code == 400
    assert missing_field.json()["detail"] == (
        "dossier ingredient request fields do not match the contract"
    )

    wrong_schema = client.post(
        "/api/control-plane/v1/dossier-ingredients",
        json={**request, "schema": "content-lab.dossier-ingredient-request.v2"},
        headers=_headers(),
    )
    assert wrong_schema.status_code == 400
    assert wrong_schema.json()["detail"] == "dossier ingredient request schema mismatch"


def test_a_retired_master_library_is_never_offered_in_the_dossier(monkeypatch):
    """Rule #1: a library that still holds a retired master is dropped from the
    Dossier even if its manifest parses (single-primary history). The editor can
    never Save & apply retired footage again."""
    import services.dossier_ingredients as ingredients
    import services.source_dna_registry as registry
    from services.shipstream_source_manifest import ShipStreamSourceMissing

    def missing(*_args, **_kwargs):
        raise ShipStreamSourceMissing("no vault manifest in this test")

    monkeypatch.setattr(ingredients, "load_shipstream_source_projection", missing)

    page = "tt-retired-dirt-bike"
    retired_sha = "c434bf9678fbaa20b9b081c68260cca75eb3dd109ddc1cb82df556ec59ae5bd5"
    library = {
        "schema": "content-lab.source-dna-library.v2",
        "libraryId": "pov-dirt-bike-retired-v1",
        "format": "pov-dirt-bike",
        "pageId": page,
        "masters": [{
            "sourceId": "youtube-retired-120-300",
            "sha256": retired_sha,
            "bytes": 414027449,
            "filename": "retired_master.mp4",
            "mimeType": "video/mp4",
            "storageKey": f"source-dna/pov-dirt-bike/{page}/{retired_sha}.mp4",
            "durationMs": 180000,
            "sourceOffsetMs": 120000,
            "provenance": {
                "sourceUrl": "https://www.youtube.com/watch?v=vt5im2TRAKw",
                "acquiredAt": "2026-07-29T17:37:41Z",
                "authority": "test fixture: retired footage",
            },
        }],
    }
    (registry.MANIFEST_DIR / "pov-dirt-bike-retired-v1.json").write_bytes(
        (json.dumps(library, sort_keys=True, separators=(",", ":")) + "\n").encode()
    )

    intent, revision = master_pages(
        page, handle="retired.dirt.bike",
        content_niche="POV - Dirtbike", content_engine="sourced_video",
        vault_url="https://shipstream.test/vault/retired.dirt.bike",
    )
    catalog = ingredients.build_dossier_ingredient_catalog(page, intent, revision)
    dirtbike = _format(catalog, "pov-dirt-bike")
    master = _ingredient(dirtbike, "master-source-video")

    assert master["options"] == []
    assert master["binding"] is None
    assert master["status"] == "missing"
    assert not any(
        entry["sourceLibraryId"] == "pov-dirt-bike-retired-v1"
        for entry in dirtbike["productionSelections"]
    )


def _recipe_file(root, name, library, written):
    path = root / name
    path.write_text(json.dumps({
        "status": "registered", "pageId": "tt-order", "recipeId": "pov-scenic:master",
        "recipeSpecCanonical": json.dumps({"production": {"sourceLibraryId": library}}),
    }))
    os.utime(path, (written, written))
    return path


def test_newest_library_is_unknown_while_a_record_or_the_store_cannot_be_read(monkeypatch, tmp_path, caplog):
    """An unreadable record could be the newest, so nothing is guessed. One
    warning per page until the order is readable again, then the answer is back."""
    import routers.control_plane_recipes as recipes

    monkeypatch.setenv("CONTENT_LAB_RECIPE_ROOT", str(tmp_path))
    monkeypatch.setattr(recipes, "_recipe_order_warned", set())
    _recipe_file(tmp_path, "a.json", "pool", HOUR)
    _recipe_file(tmp_path, "b.json", "shipstream", 2 * HOUR)
    assert recipes.newest_registered_source_library("tt-order", "pov-scenic") == "shipstream"

    broken = tmp_path / "c.json"
    broken.write_text("{")
    for _ in range(2):
        assert recipes.newest_registered_source_library("tt-order", "pov-scenic") is None
    assert caplog.text.count("a recipe record cannot be read") == 1
    broken.unlink()
    assert recipes.newest_registered_source_library("tt-order", "pov-scenic") == "shipstream"

    def refuse(*_args):
        raise PermissionError("recipe root")

    # A directory that cannot be listed (pathlib's glob reports it as empty),
    # then a root that cannot be opened at all.
    for target in ("os.listdir", "routers.control_plane_recipes._root"):
        caplog.clear()
        recipes._recipe_order_warned.clear()
        with monkeypatch.context() as broken_store:
            broken_store.setattr(target, refuse)
            assert recipes.newest_registered_source_library("tt-order", "pov-scenic") is None
        assert caplog.text.count("the recipe store cannot be read") == 1
    assert recipes.newest_registered_source_library("tt-order", "pov-scenic") == "shipstream"


@pytest.mark.parametrize(("apart", "library"), [(10 * 60, None), (10 * 60 + 1, "shipstream")])
def test_two_libraries_need_more_than_ten_minutes_between_them(monkeypatch, tmp_path, apart, library):
    import routers.control_plane_recipes as recipes

    monkeypatch.setenv("CONTENT_LAB_RECIPE_ROOT", str(tmp_path))
    _recipe_file(tmp_path, "a.json", "pool", HOUR)
    _recipe_file(tmp_path, "b.json", "shipstream", HOUR + apart)
    assert recipes.newest_registered_source_library("tt-order", "pov-scenic") == library
