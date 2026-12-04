"""``artist-carousel``: a TikTok photo post the Lab registers and never makes.

An Artist Carousel page posts two finished slide images as one photo post on a
sound. The slides arrive through the page's vault pool with a silent carrier
clip, so the format is truthfully a ``video/mp4`` entry in both registries, and
its "executor" (``pool-photo-carousel``) is a file that says what a pool item
is. Nothing here renders: no Syzygy library is read and no render is asked for.

These tests go through the real entry points: both registry loaders, the
format-contracts route, the Dossier catalog, recipe registration, the
capabilities route and job creation. A page is "listed" through a temporary
copy of the pool-supplied list; the committed list is not changed.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.control_plane as cp
import routers.control_plane_recipes as recipes
import services.control_plane_slideshows as slides
import services.dossier_ingredients as di
import services.pool_supplied_pages as psp
from services import control_plane_plan_reasons as reasons
from services.content_engine_registry import load_engine_registry, resolve_material_profile
from services.content_format_contracts import (
    CONTRACTS_PATH,
    format_page_admits,
    load_format_contracts,
)
from services.control_plane_generation import typed_recipe_spec
from services.dossier_ingredients import (
    build_dossier_ingredient_catalog,
    catalog_selection_version,
)
from services.json_store import atomic_save
from tests.master_pages_fixtures import master_pages
from tests.test_pool_supplied_worker_contract import _require_node_or_skip

TOKEN = "test-control-plane-token"
FORMAT = "artist-carousel"
RECIPE_ID = f"{FORMAT}:master"
NICHE = "Artist Carousel"
ENGINE = "sourced_image"
EXECUTOR_ID = "pool-photo-carousel"
EXECUTOR_PATH = CONTRACTS_PATH.parent / "executors" / "pool-photo-carousel.v1.json"
LISTED = "acct:carousel-listed"
UNLISTED = "acct:carousel-unlisted"
HANDLES = {LISTED: "carousel.listed", UNLISTED: "carousel.unlisted"}
# The Worker at rpa main 2e76eb28, which accepts the engine list (rpa#1562, B9).
WORKER_SRC = Path(__file__).resolve().parent / "fixtures/worker-main-2e76eb28/src"
DIMENSIONS = {
    "subject", "setting", "shotGrammar", "lighting", "motion", "duration",
    "textPolicy", "negativeRules", "referenceExamples",
}


def _intent(page_id, *, niche=NICHE, engine=ENGINE):
    return master_pages(
        page_id, handle=HANDLES[page_id], content_niche=niche, content_engine=engine,
    )


def _format(catalog, format_id=FORMAT):
    return next(entry for entry in catalog["formats"] if entry["formatId"] == format_id)


def _ingredient(entry, ingredient_id):
    return next(item for item in entry["ingredients"] if item["ingredientId"] == ingredient_id)


def _list_pages(monkeypatch, tmp_path, *extra):
    """Point the pool-supplied list at a copy of the committed list plus ``extra``."""
    committed = json.loads(
        (CONTRACTS_PATH.parent / "pool-supplied-pages.v1.json").read_text()
    )["pages"]
    path = tmp_path / f"pool-supplied-pages-{len(extra)}.json"
    path.write_text(json.dumps({"schema": psp.SCHEMA, "pages": [*committed, *extra]}))
    # The list is cached per path, so a new path is a fresh read.
    monkeypatch.setattr(psp, "_PATH", path)


@pytest.fixture
def syzygy_calls(monkeypatch):
    """Every way the Lab reaches Syzygy records a call here; none may happen."""
    calls: list[str] = []

    def tripwire(name):
        def record(*args, **kwargs):
            calls.append(name)
            raise AssertionError(f"{name} was called for a format the Lab never makes")
        return record

    async def submit(*args, **kwargs):
        calls.append("submit_syzygy_render")
        raise AssertionError("a Syzygy render was asked for")

    monkeypatch.setattr(slides, "_fetch_library", tripwire("_fetch_library"))
    monkeypatch.setattr(slides, "submit_syzygy_render", submit)
    monkeypatch.setattr(cp, "load_syzygy_library", tripwire("cp.load_syzygy_library"))
    monkeypatch.setattr(cp, "load_recipe_library", tripwire("cp.load_recipe_library"))
    monkeypatch.setattr(cp, "_start_syzygy_slideshow", tripwire("_start_syzygy_slideshow"))
    monkeypatch.setattr(cp, "submit_syzygy_render", submit, raising=False)
    return calls


@pytest.fixture
def lab(monkeypatch, tmp_path, syzygy_calls):
    """The real routers, with Syzygy configured as ready so that a zero or a
    refusal can never be explained by the slideshow runtime being off."""
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    monkeypatch.setenv("CONTENT_LAB_ADVERTISE_ZERO_REASONS", "1")
    monkeypatch.setenv("CONTENT_LAB_RECIPE_ROOT", str(tmp_path / "dossier-recipes"))
    monkeypatch.setenv("CONTENT_LAB_GENERATION_MODE", "ready")
    monkeypatch.setenv("SYZYGY_API_URL", "https://syzygy.example")
    monkeypatch.setenv("SYZYGY_API_KEY", "syz_test_key")
    assert slides.syzygy_runtime_available()
    _list_pages(monkeypatch, tmp_path, LISTED)
    assert psp.is_pool_supplied(LISTED) and not psp.is_pool_supplied(UNLISTED)

    jobs_path = tmp_path / "jobs.json"
    atomic_save(jobs_path, {"jobs": {}, "version": 1, "byIdempotency": {}, "served": {}})
    monkeypatch.setattr(cp, "_jobs_path", lambda: jobs_path)
    monkeypatch.setattr(cp, "_jobs_snapshot", None)
    monkeypatch.setattr(cp, "_capabilities_cache", {})
    cp._jobs_decode_pending.clear()
    intents = {page_id: _intent(page_id) for page_id in (LISTED, UNLISTED)}
    monkeypatch.setattr(
        cp, "_current_master_pages_intent",
        lambda page_id, asserted=None: intents.get(page_id),
    )
    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    app.include_router(recipes.router, prefix="/api/control-plane")
    with TestClient(app) as client:
        yield client, jobs_path
    assert syzygy_calls == []


def _headers(page_id, idempotency="artist-carousel-0001"):
    return {
        "Authorization": f"Bearer {TOKEN}",
        "X-RT-Lane": recipes.LANE,
        "X-RT-Page-Id": page_id,
        "Idempotency-Key": idempotency,
    }


def _recipe_body(page_id):
    """The one recipe a pool page can save for this format: no Lab library."""
    intent, revision = _intent(page_id)
    catalog = build_dossier_ingredient_catalog(page_id, intent, revision)
    production = {
        "catalogVersion": "", "providerId": None, "modelId": None,
        "promptModuleId": None, "referenceSetId": None, "sourceLibraryId": None,
        "variationValues": {}, "controls": {},
    }
    production["catalogVersion"] = catalog_selection_version(catalog, FORMAT, production) or ""
    spec = {
        "schema": "dossier.recipe-spec.v3",
        "masterPages": intent, "masterPagesHash": revision,
        "renderTreatment": {"stylePreset": None, "filters": {}, "captionStyle": {}},
        "demand": {"formatMix": {FORMAT: 1}},
        "production": production,
    }
    canonical = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return {
        "schema": recipes.REQUEST_SCHEMA, "pageId": page_id, "lane": recipes.LANE,
        "recipeId": RECIPE_ID, "engine": ENGINE,
        "recipeVersion": "dossier-carousel00000001", "dossierRevision": "rev-carousel",
        "recipeSpecHash": "sha256:" + hashlib.sha256(canonical.encode()).hexdigest(),
        "recipeSpecCanonical": canonical,
    }


def _register(client, page_id):
    body = _recipe_body(page_id)
    response = client.post(
        "/api/control-plane/v1/recipes", json=body,
        headers=_headers(page_id, "artist-carousel-register"),
    )
    return body, response


def _capabilities(client, page_id):
    response = client.get("/api/control-plane/v1/capabilities", headers={
        "X-RT-Page-Id": page_id, "Authorization": f"Bearer {TOKEN}",
    })
    assert response.status_code == 200, response.text
    return response.json()


def _worker_verdict(tmp_path, kind, payload):
    """Run the vendored Worker validator on a copy, leaving the fixture untouched."""
    _require_node_or_skip()
    work = Path(tempfile.mkdtemp(prefix=f"worker-{kind}-", dir=tmp_path))
    shutil.copytree(WORKER_SRC, work / "src")
    source = (work / "src/adapters/contentLabClient.js").read_text()
    (work / "src/adapters/probe.mjs").write_text(
        f"{source}\nexport {{ validateResponseEnvelope }};\n"
    )
    (work / "payload.json").write_text(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    script = (
        "import { readFileSync } from 'node:fs';"
        "const mod = await import(process.argv[1]);"
        "try { mod.validateResponseEnvelope(process.argv[2],"
        " JSON.parse(readFileSync(process.argv[3], 'utf8'))); console.log('ACCEPTED'); }"
        " catch (error) { console.error(`REJECTED ${error?.code} - ${error?.message}`);"
        " process.exitCode = 1; }"
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script,
         str(work / "src/adapters/probe.mjs"), kind, str(work / "payload.json")],
        capture_output=True, text=True,
    )
    return result.returncode == 0 and "ACCEPTED" in result.stdout, result.stdout + result.stderr


def _worker_accepts(tmp_path, kind, payload):
    accepted, output = _worker_verdict(tmp_path, kind, payload)
    assert accepted, output


def _worker_loads_format_authority(tmp_path, payload):
    """Feed the response to the Worker's ``loadFormatAuthority``, which checks
    the engine list against ``contentEnginesVersion`` and every format's engine."""
    _require_node_or_skip()
    work = Path(tempfile.mkdtemp(prefix="worker-authority-", dir=tmp_path))
    shutil.copytree(WORKER_SRC, work / "src")
    (work / "payload.json").write_text(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    script = (
        "import { readFileSync } from 'node:fs';"
        "const mod = await import(process.argv[1]);"
        "const payload = JSON.parse(readFileSync(process.argv[2], 'utf8'));"
        "try { const a = await mod.loadFormatAuthority({ getFormatContracts: async () => payload });"
        " if (a.engines === null) throw new Error('engine list not served');"
        " console.log('ACCEPTED ' + a.contentEnginesVersion); }"
        " catch (error) { console.error(`REJECTED ${error?.code} - ${error?.message}`);"
        " process.exitCode = 1; }"
    )
    result = subprocess.run(
        ["node", "--input-type=module", "-e", script,
         str(work / "src/scheduler/formatAuthority.js"), str(work / "payload.json")],
        capture_output=True, text=True,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert f"ACCEPTED {payload['contentEnginesVersion']}" in result.stdout, output


# ── 1. Both registries load it and the format-contracts read lists it ────────
def test_both_registries_load_the_format_and_the_profile_binds_the_contract_hash():
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    contract, profile = contracts[FORMAT], profiles[FORMAT]

    raw = json.loads(CONTRACTS_PATH.read_bytes())["contracts"][FORMAT]
    canonical = json.dumps(
        raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()
    assert contract.contract_hash == hashlib.sha256(canonical).hexdigest()
    assert profile.format_contract_version == f"sha256:{contract.contract_hash}"

    assert (contract.content_niche, contract.content_engine) == (NICHE, ENGINE)
    assert (profile.content_niche, profile.content_engine) == (NICHE, ENGINE)
    assert contract.material_source == profile.material_source == "image_library"
    assert contract.asset_type == profile.asset_type == "video/mp4"
    assert contract.output == {
        "aspectRatio": "9:16", "container": "video/mp4",
        "durationPolicy": "source_bound",
        "audioPolicy": "campaign_sound_bound_downstream",
    }
    assert contract.distribution == {
        "captions": "page_binding_required", "sounds": "page_binding_required",
    }
    assert contract.definition_status == "complete" and contract.definition_gaps == ()
    assert profile.execution_status == "commissioned" and profile.max_quantity == 1

    assert set(contract.dimensions) == DIMENSIONS
    for name, dimension in contract.dimensions.items():
        assert dimension["status"] == "defined", name
        assert 0 < len(dimension["rule"]) <= 600, name
        assert dimension["authority"], name
    assert "tour dates" in contract.dimensions["subject"]["rule"]
    assert "never uploaded" in contract.dimensions["duration"]["rule"]
    assert "Never post the carrier clip as a video" in contract.dimensions["negativeRules"]["rule"]
    assert contract.review_authority == "poolItem.sidecar_and_slides"
    assert {"technical_video", "duplicate_and_never_reuse", "slides_match_sidecar"} <= set(
        contract.review_gates
    )


def test_the_executor_version_is_the_sha256_of_its_own_file_and_says_what_an_item_is():
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    version = "sha256:" + hashlib.sha256(EXECUTOR_PATH.read_bytes()).hexdigest()
    profile = profiles[FORMAT]
    authority = contracts[FORMAT].creative_authority
    assert (profile.executor_kind, profile.executor_id, profile.executor_version) == (
        "slideshow_renderer", EXECUTOR_ID, version,
    )
    assert (authority.kind, authority.authority_id, authority.version) == (
        "slideshow_renderer", EXECUTOR_ID, version,
    )

    executor = json.loads(EXECUTOR_PATH.read_bytes())
    assert executor["schema"] == "content-lab.pool-photo-carousel-executor.v1"
    assert executor["executorId"] == EXECUTOR_ID
    assert executor["formats"] == [FORMAT]
    assert executor["production"] == "none"
    assert executor["source"] == "page_vault_pool"
    assert executor["item"]["slides"] == {
        "minimumCount": 2, "maximumCount": 3,
        "mediaTypes": ["image/jpeg", "image/png"],
        "maximumBytesEach": 8 * 1024 * 1024,
        "maximumBytesTotal": 24 * 1024 * 1024,
        "order": "as_listed_in_the_sidecar",
        "changes": "none",
    }
    carrier = executor["item"]["carrier"]
    assert (carrier["container"], carrier["width"], carrier["height"]) == ("video/mp4", 1080, 1920)
    assert carrier["audio"] == "none" and carrier["uploaded"] is False
    assert executor["poster"]["capability"] == "photo_carousel_v1"
    assert executor["poster"]["slidePicker"] == "tiktok_photo_picker"
    # The Syzygy renderer's executor files are not this format's authority.
    assert profile.executor_id != "syzygy-slideshow"
    assert executor["schema"] != slides.EXECUTOR_SCHEMA


def test_format_contracts_read_lists_it_complete_and_commissioned(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    response = TestClient(app).get("/api/control-plane/v1/format-contracts", headers={
        "X-RT-Lane": recipes.LANE, "Authorization": f"Bearer {TOKEN}",
    })
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload == cp._format_contract_snapshot()
    slugs = [row["formatSlug"] for row in payload["formats"]]
    assert slugs == sorted(set(slugs))
    row = next(row for row in payload["formats"] if row["formatSlug"] == FORMAT)
    assert row["definitionStatus"] == "complete" and row["definitionGaps"] == []
    assert row["executionStatus"] == "commissioned"
    assert row["contentNiche"] == NICHE and row["contentEngine"] == ENGINE
    assert row["assetType"] == "video/mp4"
    assert row["creativeAuthority"] == {
        "kind": "slideshow_renderer", "id": EXECUTOR_ID,
        "version": "sha256:" + hashlib.sha256(EXECUTOR_PATH.read_bytes()).hexdigest(),
    }
    assert row["executor"] == {**row["creativeAuthority"], "maxQuantity": 1}
    profiles, _ = load_engine_registry()
    assert row["formatContractVersion"] == profiles[FORMAT].format_contract_version
    # One bad entry fails this read for every format, so the whole response is
    # checked against the Worker's own validator. A photo asset type is what
    # that validator refuses, which is why the carrier clip is declared.
    # The unmodified response, engine list included: the pinned Worker's
    # envelope validator accepts it and its format authority recomputes the
    # engine-list hash.
    _worker_accepts(tmp_path, "formatContracts", payload)
    _worker_loads_format_authority(tmp_path, payload)
    photo = json.loads(json.dumps(payload))
    next(r for r in photo["formats"] if r["formatSlug"] == FORMAT)["assetType"] = "image/jpeg"
    accepted, output = _worker_verdict(tmp_path, "formatContracts", photo)
    assert not accepted and "CONTENT_LAB_SCHEMA_MISMATCH" in output, output


# ── 2. Page admission ───────────────────────────────────────────────────────
@pytest.mark.parametrize("listed", [True, False], ids=["listed", "unlisted"])
def test_an_artist_carousel_page_gets_this_format_as_its_only_candidate(
    monkeypatch, tmp_path, listed,
):
    page_id = LISTED if listed else UNLISTED
    if listed:
        _list_pages(monkeypatch, tmp_path, LISTED)
    intent, revision = _intent(page_id)
    catalog = build_dossier_ingredient_catalog(page_id, intent, revision)
    assert catalog["currentFormatCandidates"] == [FORMAT]
    entry = _format(catalog)
    assert entry["recipeId"] == RECIPE_ID
    assert entry["executor"]["id"] == EXECUTOR_ID


def test_no_other_page_pairing_gains_the_format_and_the_niche_opens_no_other_format():
    contracts, _ = load_format_contracts()
    assert [
        slug for slug, contract in contracts.items()
        if (contract.content_niche, contract.content_engine) == (NICHE, ENGINE)
    ] == [FORMAT]

    def candidates(niche, engine):
        page = _intent(UNLISTED, niche=niche, engine=engine)[0]
        return sorted(
            slug for slug, contract in contracts.items()
            if contract.content_engine == engine
            and format_page_admits(slug, contract.content_niche, page)
        )

    # Every pairing the registry already served keeps the list it had.
    for other in contracts.values():
        if other.format_slug == FORMAT:
            continue
        assert FORMAT not in candidates(other.content_niche, other.content_engine)
    # The engine alone is not enough, and neither is the niche alone.
    assert candidates("POV", ENGINE) == []  # single-image-video stays Twin only
    for engine in ("sourced_slideshow", "lyrics_slideshows", "sourced_video", "ai_video"):
        assert candidates(NICHE, engine) == [], engine
    assert candidates(NICHE, ENGINE) == [FORMAT]


# ── 3. The Lab never makes it ───────────────────────────────────────────────
def test_router_pool_only_formats_are_exactly_the_pool_photo_carousel_profiles():
    profiles, _ = load_engine_registry()
    assert cp._POOL_ONLY_FORMATS == {
        slug for slug, profile in profiles.items() if profile.executor_id == EXECUTOR_ID
    } == {FORMAT}
    assert reasons.reason_for(reasons.POOL_SUPPLIED)[:2] == ("pool", True)


@pytest.mark.parametrize("page_id", [LISTED, UNLISTED], ids=["listed", "unlisted"])
def test_first_capability_names_the_format_at_zero_with_the_pool_reason(lab, page_id):
    client, _ = lab
    profiles, _ = load_engine_registry()
    assert profiles[FORMAT].max_quantity == 1  # the registry ceiling is not advertised
    assert _capabilities(client, page_id) == {
        "schema": cp.RESPONSE_SCHEMA,
        "capabilities": [{
            "recipeId": RECIPE_ID, "engine": ENGINE,
            "recipeVersion": profiles[FORMAT].format_contract_version,
            "maxQuantity": 0, "zeroReason": reasons.POOL_SUPPLIED,
        }],
    }


def test_registered_listed_page_capability_is_zero_with_the_pool_reason(lab):
    client, _ = lab
    body, registered = _register(client, LISTED)
    assert registered.status_code == 200, registered.text
    assert _capabilities(client, LISTED) == {
        "schema": cp.RESPONSE_SCHEMA,
        "capabilities": [{
            "recipeId": RECIPE_ID, "engine": ENGINE,
            "recipeVersion": body["recipeVersion"],
            "maxQuantity": 0, "zeroReason": reasons.POOL_SUPPLIED,
        }],
    }


def test_a_page_taken_off_the_list_keeps_a_named_zero_not_an_empty_answer(
    lab, monkeypatch, tmp_path,
):
    client, _ = lab
    # The page saved its recipe while it was listed.
    _list_pages(monkeypatch, tmp_path, LISTED, UNLISTED)
    body, registered = _register(client, UNLISTED)
    assert registered.status_code == 200, registered.text
    _list_pages(monkeypatch, tmp_path, LISTED)
    assert not psp.is_pool_supplied(UNLISTED)

    answer = _capabilities(client, UNLISTED)
    assert answer["capabilities"] == [{
        "recipeId": RECIPE_ID, "engine": ENGINE,
        "recipeVersion": body["recipeVersion"],
        "maxQuantity": 0, "zeroReason": reasons.POOL_SUPPLIED,
    }]
    assert "zeroPlanRecipes" not in answer


@pytest.mark.parametrize("page_id", [LISTED, UNLISTED], ids=["listed", "unlisted"])
def test_the_zero_row_is_still_sent_when_reasons_are_not_advertised(
    lab, monkeypatch, page_id,
):
    client, _ = lab
    monkeypatch.delenv("CONTENT_LAB_ADVERTISE_ZERO_REASONS")
    rows = _capabilities(client, page_id)["capabilities"]
    assert [(row["recipeId"], row["maxQuantity"]) for row in rows] == [(RECIPE_ID, 0)]
    assert "zeroReason" not in rows[0]


def test_an_unlisted_page_cannot_save_the_recipe(lab):
    client, _ = lab
    _, response = _register(client, UNLISTED)
    assert response.status_code == 409, response.text
    assert recipes.list_registered_recipes(UNLISTED) == []


def test_a_saved_recipe_never_resolves_to_a_syzygy_slideshow(lab):
    client, _ = lab
    body, registered = _register(client, LISTED)
    assert registered.status_code == 200, registered.text
    publication = recipes.list_registered_recipes(LISTED)[0]
    assert publication["recipeId"] == RECIPE_ID
    # The recipe is whole and its profile resolves; only the renderer does not.
    spec = typed_recipe_spec(publication)
    assert resolve_material_profile(publication, spec).format_slug == FORMAT
    assert slides.resolve_slideshow_recipe(publication) is None
    assert slides.resolve_slideshow_recipe(publication, require_runtime=False) is None
    profiles, _ = load_engine_registry()
    assert slides.slideshow_library_address(profiles[FORMAT], spec["masterPages"]) is None


def test_job_creation_is_refused_and_nothing_is_stored_or_rendered(lab, monkeypatch, tmp_path):
    client, jobs_path = lab
    # Both pages hold a saved recipe; one was taken off the list afterwards.
    _list_pages(monkeypatch, tmp_path, LISTED, UNLISTED)
    bodies = {}
    for page_id in (LISTED, UNLISTED):
        bodies[page_id], registered = _register(client, page_id)
        assert registered.status_code == 200, registered.text
    _list_pages(monkeypatch, tmp_path, LISTED)
    before = jobs_path.read_bytes()
    for page_id in (LISTED, UNLISTED):
        spec = json.loads(bodies[page_id]["recipeSpecCanonical"])
        assert spec["demand"]["formatMix"] == {FORMAT: 1}
        response = client.post("/api/control-plane/v1/jobs", headers=_headers(page_id), json={
            "pageId": page_id, "lane": recipes.LANE, "engine": ENGINE,
            "lockedRecipeId": RECIPE_ID, "recipeVersion": bodies[page_id]["recipeVersion"],
            "quantity": 1, "constraints": {},
            "sourceIsolation": {"partitionKey": f"page:{page_id}"},
            "policyHash": "sha256:policy",
            "masterPages": spec["masterPages"], "masterPagesHash": spec["masterPagesHash"],
        })
        assert response.status_code == 409, (page_id, response.text)
        assert response.json()["detail"] == "recipe_executor_unavailable", page_id
    assert jobs_path.read_bytes() == before
    assert json.loads(before)["jobs"] == {}


# ── 4. A listed page's Dossier needs no Lab image library ────────────────────
def test_a_listed_page_saves_without_a_lab_image_library(lab, tmp_path):
    client, _ = lab
    intent, revision = _intent(LISTED)
    catalog = build_dossier_ingredient_catalog(LISTED, intent, revision)
    entry = _format(catalog)
    assert entry["definitionStatus"] == "complete"
    assert entry["executionStatus"] == "commissioned"
    for ingredient_id in ("image-library", "slideshow-treatment"):
        ingredient = _ingredient(entry, ingredient_id)
        assert ingredient["status"] == "pool_supplied", ingredient
        assert ingredient["required"] is False, ingredient
        assert ingredient["binding"] is None and ingredient["options"] == [], ingredient
    # The slides are posted as supplied, so no grade dials are offered.
    assert [item["ingredientId"] for item in entry["ingredients"]] == [
        "image-library", "slideshow-treatment", "caption-bank", "sound-collection",
    ]
    assert entry["blockers"] == []
    assert [
        (s["sourceLibraryId"], s["providerId"], s["modelId"])
        for s in entry["productionSelections"]
    ] == [(None, None, None)]
    body, registered = _register(client, LISTED)
    assert registered.status_code == 200, registered.text
    assert registered.json()["status"] == "registered"
    assert json.loads(body["recipeSpecCanonical"])["production"]["catalogVersion"] == (
        entry["productionSelections"][0]["catalogVersion"]
    )
    _worker_accepts(tmp_path, "dossierIngredients", catalog)


def test_an_unlisted_page_gets_no_pool_exemption(lab, tmp_path):
    intent, revision = _intent(UNLISTED)
    catalog = build_dossier_ingredient_catalog(UNLISTED, intent, revision)
    entry = _format(catalog)
    library = _ingredient(entry, "image-library")
    assert library["status"] == "missing" and library["required"] is True
    assert "image-library:missing" in entry["blockers"]
    assert entry["productionSelections"] == []
    _worker_accepts(tmp_path, "dossierIngredients", catalog)
