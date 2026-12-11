"""The ontology cannot advertise a label without its exact creative contract."""

import hashlib
import json
import asyncio
import threading

import anyio
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.control_plane as control_plane
import routers.control_plane_recipes as recipes
from services.content_engine_registry import (
    REGISTRY_PATH,
    job_profile_authority_matches,
    load_engine_registry,
    profile_authority_hash,
)
from services.content_format_contracts import (
    CONTRACTS_PATH,
    CreativeAuthority,
    load_format_contracts,
)


def _entry_hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()


@pytest.mark.asyncio
async def test_format_http_read_bypasses_saturated_shared_endpoint_pool(monkeypatch):
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "format-contract-test-token")
    app = FastAPI()
    app.include_router(control_plane.router, prefix="/api/control-plane")
    started = threading.Event()
    release = threading.Event()
    limiter = anyio.to_thread.current_default_thread_limiter()
    previous = limiter.total_tokens
    limiter.total_tokens = 1

    def blocked_sync_work():
        started.set()
        release.wait(10)

    blocker = asyncio.create_task(anyio.to_thread.run_sync(blocked_sync_work))
    try:
        async with asyncio.timeout(3):
            while not started.is_set():
                await asyncio.sleep(0.001)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            response = await asyncio.wait_for(client.get(
                "/api/control-plane/v1/format-contracts", headers={
                    "X-RT-Lane": recipes.LANE,
                    "Authorization": "Bearer format-contract-test-token",
                },
            ), timeout=2)
        assert response.status_code == 200
        assert response.json() == control_plane._format_contract_snapshot()
        assert not release.is_set()
    finally:
        release.set()
        await blocker
        limiter.total_tokens = previous


def test_format_http_read_observes_changed_registry_and_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "format-contract-test-token")
    path = tmp_path / "contracts.json"
    path.write_bytes(CONTRACTS_PATH.read_bytes())
    monkeypatch.setenv("CONTENT_LAB_FORMAT_CONTRACTS", str(path))
    app = FastAPI()
    app.include_router(control_plane.router, prefix="/api/control-plane")
    with TestClient(app) as client:
        headers = {"X-RT-Lane": recipes.LANE,
                   "Authorization": "Bearer format-contract-test-token"}
        endpoint = "/api/control-plane/v1/format-contracts"
        assert client.get(endpoint, headers=headers).status_code == 200
        path.write_text("{}")
        assert client.get(endpoint, headers=headers).status_code == 503
        path.write_bytes(CONTRACTS_PATH.read_bytes())
        assert client.get(endpoint, headers=headers).status_code == 200


def test_every_known_format_has_a_strict_contract_and_registry_binding():
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    assert set(contracts) == set(profiles) == {
        "boat-lake", "pov-seasonal", "coffee-tok", "coffee-slideshow", "construction-scenic", "lyric-edits", "lyric-video",
        "meme", "meme-slideshow", "flower-morph", "glass-architecture", "outfit-faceless", "pov-dirt-bike", "pov-dusk-core",
        "pov-club", "pov-night-core", "pov-night-core-ai", "pov-scenic",
        "silhouette-truck", "truck-scenic", "truck-ugc", "ugc-slideshow", "image-video", "single-image-video",
        "artist-carousel",
    }
    for slug, profile in profiles.items():
        assert profile.format_contract_version == (
            "sha256:" + contracts[slug].contract_hash
        )


def test_only_complete_hash_bound_formats_are_commissioned():
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    assert {
        slug for slug, profile in profiles.items()
        if profile.execution_status == "commissioned"
    } == {
        "boat-lake", "pov-seasonal", "coffee-tok", "coffee-slideshow", "lyric-edits", "lyric-video", "meme", "meme-slideshow",
        "flower-morph", "glass-architecture", "outfit-faceless", "pov-club", "pov-dirt-bike", "pov-night-core", "pov-scenic", "silhouette-truck",
        "truck-scenic", "ugc-slideshow", "image-video", "single-image-video",
        "artist-carousel",
    }
    assert all(
        contracts[slug].definition_status == "complete"
        for slug, profile in profiles.items()
        if profile.execution_status == "commissioned"
    )
    assert contracts["truck-ugc"].definition_status == "complete"
    assert profiles["truck-ugc"].execution_status == "uncommissioned"


def test_pov_club_is_a_source_bound_format_on_the_existing_recut_executor():
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    contract = contracts["pov-club"]
    profile = profiles["pov-club"]
    assert contract.content_niche == "POV-Club"
    assert profile.content_niche == "POV-Club"
    assert profile.content_engine == "sourced_video"
    assert profile.execution_status == "commissioned"
    assert profile.executor_id == "source-dna-recut"
    assert profile.format_contract_version == f"sha256:{contract.contract_hash}"
    assert contract.output["audioPolicy"] == "campaign_sound_bound_downstream"
    assert contract.review_gates == (
        "byte_exact_provenance", "cut_window_lineage", "technical_video",
        "duplicate_and_never_reuse",
    )
    assert "operator_visual_qa" not in contract.review_gates
    text_policy = contract.dimensions["textPolicy"]
    assert text_policy["authority"] == "sourceDna.masters"
    assert "without waiting for a separate vision scan" in text_policy["rule"]
    assert "preserve existing scan evidence" in text_policy["rule"]


def test_profile_authority_is_stable_when_an_unrelated_profile_is_added():
    registry = json.loads(REGISTRY_PATH.read_text())
    selected = registry["profiles"]["pov-club"]
    original_hash = profile_authority_hash("pov-club", selected)
    registry["profiles"]["unrelated-test-profile"] = {
        **registry["profiles"]["truck-ugc"],
    }
    assert profile_authority_hash(
        "pov-club", registry["profiles"]["pov-club"],
    ) == original_hash


def test_profile_authority_ignores_admission_cap_but_rejects_material_drift():
    registry = json.loads(REGISTRY_PATH.read_text())
    selected = registry["profiles"]["pov-club"]
    original_hash = profile_authority_hash("pov-club", selected)
    assert profile_authority_hash(
        "pov-club", {**selected, "maxQuantity": selected["maxQuantity"] - 1},
    ) == original_hash
    assert profile_authority_hash(
        "pov-club", {**selected, "executorVersion": "sha256:" + "0" * 64},
    ) != original_hash
    legacy_pins = {"formatContractVersion": selected["formatContractVersion"]}
    assert not job_profile_authority_matches({}, original_hash)
    assert not job_profile_authority_matches({}, original_hash, legacy_pins)
    assert job_profile_authority_matches(legacy_pins, original_hash, legacy_pins)
    assert job_profile_authority_matches(
        {"engineProfileHash": original_hash}, original_hash,
    )
    assert not job_profile_authority_matches(
        {"engineProfileHash": "sha256:" + "0" * 64}, original_hash,
    )


def test_boat_contract_is_commissioned_after_operator_lifted_quarantine():
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    boat = contracts["boat-lake"]
    assert boat.definition_status == "complete"
    assert boat.definition_gaps == ()
    # The 8249ba1 quarantine was lifted by operator decision (2026-09-11):
    # the contract was restored verbatim and the executor re-binds to the
    # live boat prompt family.
    profile = profiles["boat-lake"]
    assert profile.execution_status == "commissioned"
    assert profile.max_quantity >= 1
    # The restored rules are hash-bound to the live boat prompt family.
    from services.control_plane_generation import load_prompt_catalog

    _, catalog_hash = load_prompt_catalog("boat-lake")
    assert boat.creative_authority == CreativeAuthority(
        "prompt_family", "boat", f"sha256:{catalog_hash}",
    )
    assert (profile.executor_kind, profile.executor_id, profile.executor_version) == (
        boat.creative_authority.kind,
        boat.creative_authority.authority_id,
        boat.creative_authority.version,
    )
    assert boat.review_authority == (
        "promptCatalog.families.boat.quality_guards"
    )


def test_silhouette_contract_is_commissioned_after_operator_lifted_quarantine():
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    silhouette = contracts["silhouette-truck"]
    assert silhouette.definition_status == "complete"
    assert silhouette.definition_gaps == ()
    # The 8249ba1 quarantine was lifted by operator decision (2026-09-11).
    profile = profiles["silhouette-truck"]
    assert profile.execution_status == "commissioned"
    assert profile.max_quantity >= 1
    # The restored rules are hash-bound to the live silhouette prompt family.
    from services.control_plane_generation import load_prompt_catalog
    _, catalog_hash = load_prompt_catalog("silhouette-truck")
    assert silhouette.creative_authority == CreativeAuthority(
        "prompt_family", "silhouette", f"sha256:{catalog_hash}",
    )
    assert (profile.executor_kind, profile.executor_id, profile.executor_version) == (
        silhouette.creative_authority.kind,
        silhouette.creative_authority.authority_id,
        silhouette.creative_authority.version,
    )
    assert silhouette.review_authority == (
        "promptCatalog.families.silhouette.quality_guards"
    )


def test_silhouette_stills_do_not_reversion_unrelated_prompt_families():
    from services.control_plane_generation import load_prompt_catalog

    shared, shared_hash = load_prompt_catalog()
    still, still_hash = load_prompt_catalog("silhouette-truck")
    assert shared_hash == "e7c2a13a818da636bb32ea3027cd3d2be1a88fd8c9c74e87cf67206f3188ceff"
    assert still_hash != shared_hash
    assert still == shared
    assert still["families"]["silhouette"]["method"] == "t2i"
    assert still["families"]["silhouette"]["provider"] == "flux-image"
    profiles, _ = load_engine_registry()
    assert profiles["coffee-tok"].executor_version == f"sha256:{shared_hash}"
    assert profiles["silhouette-truck"].executor_version == f"sha256:{still_hash}"
    # truck-scenic moved to its own catalog (truck_scenic.v1.json).
    _, truck_hash = load_prompt_catalog("truck-scenic")
    assert profiles["truck-scenic"].executor_version == f"sha256:{truck_hash}"


def test_truck_scenic_is_pinned_to_its_own_catalog_without_reversioning_others():
    from services.control_plane_generation import CATALOG_PATH, load_prompt_catalog

    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    shared, shared_hash = load_prompt_catalog()
    truck, truck_hash = load_prompt_catalog("truck-scenic")
    truck_file = CATALOG_PATH.with_name("truck_scenic.v1.json")
    assert truck_hash == hashlib.sha256(truck_file.read_bytes()).hexdigest()
    assert truck_hash != shared_hash
    assert contracts["truck-scenic"].creative_authority == CreativeAuthority(
        "prompt_family", "truck", f"sha256:{truck_hash}",
    )
    profile = profiles["truck-scenic"]
    assert (profile.executor_kind, profile.executor_id, profile.executor_version) == (
        "prompt_family", "truck", f"sha256:{truck_hash}",
    )
    assert profile.format_contract_version == f"sha256:{contracts['truck-scenic'].contract_hash}"
    # Loading truck-scenic changes nothing outside its own entries, and only
    # truck-scenic's catalog lists the local engine.
    own = {"formats": {"truck-scenic"}, "families": {"truck"}, "providers": {"hailuo", "local-h3"}}
    for field, names in own.items():
        assert set(truck[field]) == set(shared[field]) | names, field
        for key, value in shared[field].items():
            if key not in names:
                assert truck[field][key] == value, (field, key)
    assert "local-h3" not in shared["providers"]
    assert truck["families"]["truck"]["provider"] == "hailuo"


def test_failed_legacy_archives_are_not_registered_recipes():
    recipes_dir = CONTRACTS_PATH.parent
    for marker in ("jetski-boat-20260722.json", "silhoutte.json"):
        value = json.loads((recipes_dir / marker).read_text())
        assert value["registered"] is False
        assert value["quarantinedReason"] == "failed_visual_dna_review"


def test_night_core_is_source_only_and_explicitly_rejects_trucks_and_ai():
    value = json.loads(CONTRACTS_PATH.read_text())["contracts"]["pov-night-core"]
    assert value["contentNiche"] == "POV — Night Core"
    assert value["contentEngine"] == "sourced_video"
    assert value["materialSource"] == "source_library"
    assert "not a truck page" in value["dimensions"]["subject"]["rule"]
    rejects = value["dimensions"]["negativeRules"]["rule"]
    assert "trucks" in rejects
    assert "AI-generated visuals" in rejects
    assert value["definitionStatus"] == "complete"
    assert value["definitionGaps"] == []
    assert value["creativeAuthority"]["kind"] == "source_dna_recut"
    assert value["reviewAuthority"] == "sourceDna.provenance"
    assert "cut_window_lineage" in value["reviewGates"]


def test_scenic_is_page_bound_source_recut_not_a_generated_substitute():
    value = json.loads(CONTRACTS_PATH.read_text())["contracts"]["pov-scenic"]
    assert value["contentNiche"] == "POV — Scenic"
    assert value["contentEngine"] == "sourced_video"
    assert value["materialSource"] == "source_library"
    assert value["definitionStatus"] == "complete"
    assert value["definitionGaps"] == []
    assert value["creativeAuthority"]["kind"] == "source_dna_recut"
    assert value["reviewAuthority"] == "sourceDna.provenance"
    assert "cut_window_lineage" in value["reviewGates"]
    assert "exact page" in value["dimensions"]["subject"]["rule"]
    rejects = value["dimensions"]["negativeRules"]["rule"]
    assert "cross-page" in rejects
    assert "not synthesized" in value["dimensions"]["setting"]["rule"]


def test_meme_is_a_commissioned_source_recut_format_like_scenic():
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    meme, scenic = contracts["meme"], contracts["pov-scenic"]
    profile, scenic_profile = profiles["meme"], profiles["pov-scenic"]
    assert meme.content_niche == profile.content_niche == "meme"
    assert meme.content_engine == profile.content_engine == "sourced_video"
    assert meme.material_source == "source_library"
    assert meme.definition_status == "complete"
    assert meme.definition_gaps == ()
    assert profile.execution_status == "commissioned"
    assert profile.max_quantity >= 1
    assert profile.format_contract_version == f"sha256:{meme.contract_hash}"
    # Same recut executor, review gates, output and length rules as Scenic.
    assert meme.creative_authority == scenic.creative_authority
    assert (profile.executor_kind, profile.executor_id, profile.executor_version) == (
        scenic_profile.executor_kind,
        scenic_profile.executor_id,
        scenic_profile.executor_version,
    )
    assert profile.executor_id == "source-dna-recut"
    assert meme.review_authority == scenic.review_authority
    assert meme.review_gates == scenic.review_gates
    assert meme.output == scenic.output
    assert meme.distribution == scenic.distribution
    assert meme.dimensions["duration"] == scenic.dimensions["duration"]
    assert "exact page" in meme.dimensions["subject"]["rule"]
    assert "cross-page" in meme.dimensions["negativeRules"]["rule"]
    assert "not synthesized" in meme.dimensions["setting"]["rule"]
    # The meme slideshow lane keeps its own engine, so a page's niche plus
    # engine still picks exactly one format.
    assert contracts["meme-slideshow"].content_engine == "sourced_slideshow"
    assert [
        slug for slug, contract in contracts.items()
        if (contract.content_niche, contract.content_engine) == ("meme", "sourced_video")
    ] == ["meme"]


def test_contract_drift_with_a_stale_registry_hash_fails_closed(
    monkeypatch, tmp_path,
):
    contracts = json.loads(CONTRACTS_PATH.read_text())
    contracts["contracts"]["truck-scenic"]["dimensions"]["subject"]["rule"] += " Changed."
    path = tmp_path / "format-contracts.json"
    path.write_text(json.dumps(contracts, sort_keys=True, separators=(",", ":")))
    monkeypatch.setenv("CONTENT_LAB_FORMAT_CONTRACTS", str(path))
    with pytest.raises(ValueError, match="diverges from its format contract"):
        load_engine_registry()


def test_an_incomplete_format_cannot_be_commissioned_by_adding_an_executor(
    monkeypatch, tmp_path,
):
    contracts = json.loads(CONTRACTS_PATH.read_text())
    construction = contracts["contracts"]["construction-scenic"]
    construction["creativeAuthority"] = {
        "kind": "prompt_family",
        "id": "coffee",
        "version": "sha256:" + "a" * 64,
    }
    construction["definitionGaps"].remove("creativeAuthority")
    contracts_path = tmp_path / "format-contracts.json"
    contracts_path.write_text(json.dumps(
        contracts, sort_keys=True, separators=(",", ":"),
    ))

    registry = json.loads(REGISTRY_PATH.read_text())
    profile = registry["profiles"]["construction-scenic"]
    profile.update({
        "executionStatus": "commissioned",
        "executorKind": "prompt_family",
        "executorId": "coffee",
        "executorVersion": "sha256:" + "a" * 64,
        "formatContractVersion": "sha256:" + _entry_hash(construction),
        "maxQuantity": 10,
    })
    registry_path = tmp_path / "engine-registry.json"
    registry_path.write_text(json.dumps(
        registry, sort_keys=True, separators=(",", ":"),
    ))
    monkeypatch.setenv("CONTENT_LAB_FORMAT_CONTRACTS", str(contracts_path))
    monkeypatch.setenv("CONTENT_LAB_ENGINE_REGISTRY", str(registry_path))
    with pytest.raises(ValueError, match="executor is invalid"):
        load_engine_registry()


def test_commissioned_slideshow_engines_are_hash_bound_and_executable():
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    assert contracts["lyric-edits"].content_engine == "lyrics_slideshows"
    assert contracts["meme-slideshow"].content_engine == "sourced_slideshow"
    # Commissioning is a hash binding, not a label: the registry must pin the
    # exact sha256 of the executor contract bytes on disk, and each
    # commissioned format must be defined inside that same contract.
    from services.control_plane_slideshows import EXECUTOR_PATH

    executor_digest = hashlib.sha256(EXECUTOR_PATH.read_bytes()).hexdigest()
    executor = json.loads(EXECUTOR_PATH.read_bytes())
    for slug in ("lyric-edits", "meme-slideshow"):
        contract = contracts[slug]
        profile = profiles[slug]
        assert contract.definition_status == "complete"
        assert contract.definition_gaps == ()
        assert profile.execution_status == "commissioned"
        assert profile.executor_kind == "slideshow_renderer"
        assert profile.executor_id == "syzygy-slideshow"
        assert profile.executor_version == f"sha256:{executor_digest}"
        assert profile.max_quantity > 0
        config = executor["formats"][slug]
        assert config["templates"]
        assert config["minimumLibraryItems"] >= 1


def test_service_read_model_exposes_rules_and_gaps_without_promoting_them(
    monkeypatch,
):
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "format-contract-test-token")
    app = FastAPI()
    app.include_router(control_plane.router, prefix="/api/control-plane")
    client = TestClient(app)
    endpoint = "/api/control-plane/v1/format-contracts"
    assert client.get(endpoint).status_code == 400
    assert client.get(endpoint, headers={
        "X-RT-Lane": recipes.LANE,
    }).status_code == 401
    response = client.get(endpoint, headers={
        "X-RT-Lane": recipes.LANE,
        "Authorization": "Bearer format-contract-test-token",
    })
    assert response.status_code == 200
    payload = response.json()
    assert payload["schema"] == "content-lab.format-contract-status.v1"
    assert payload["contractsRegistryVersion"].startswith("sha256:")
    by_slug = {row["formatSlug"]: row for row in payload["formats"]}
    assert by_slug["truck-scenic"]["executor"]["id"] == "truck"
    assert by_slug["construction-scenic"]["executor"] is None
    assert by_slug["construction-scenic"]["definitionStatus"] == "incomplete"
    assert by_slug["coffee-tok"]["executor"]["id"] == "coffee"
    assert by_slug["coffee-tok"]["definitionStatus"] == "complete"
    assert "subject" in by_slug["construction-scenic"]["definitionGaps"]
    assert "not a truck page" in (
        by_slug["pov-night-core"]["dimensions"]["subject"]["rule"]
    )
