"""Pure contracts for the new-media dossier recipe executor."""

import hashlib
import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from providers import PROVIDERS
from providers.base import API_KEYS, _strip_video_audio
from providers.replicate import _build_flux_2_pro_input, _build_h3_highspeed_input
from services.control_plane_generation import (
    GenerationRecipe,
    compose_prompt,
    dossier_clip_crop,
    dossier_clip_speed,
    dossier_filters_to_color_correction,
    generation_options,
    generation_recipe_unavailable_reason,
    new_generation_options,
    load_generation_anchor,
    load_prompt_catalog,
    plan_prompt_combinations,
    prompt_combination_space,
    resolve_generation_recipe,
)
from services.dossier_ingredients import (
    PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS_BY_PUBLICATION,
    build_dossier_ingredient_catalog,
    catalog_selection_version,
)
from services.generation_budget import per_gen_cost_usd
from tests.master_pages_fixtures import master_pages


@pytest.fixture(autouse=True)
def _advertise_zero_reasons(monkeypatch):
    """These tests check the zero-plan reason fields, which the Lab sends
    only when CONTENT_LAB_ADVERTISE_ZERO_REASONS is on."""
    monkeypatch.setenv("CONTENT_LAB_ADVERTISE_ZERO_REASONS", "1")


def publication(**overrides):
    intent, revision = master_pages("tt-tucker-reeves", handle="tucker.reeves")
    spec = {
        "schema": "dossier.recipe-spec.v2",
        "masterPages": intent,
        "masterPagesHash": revision,
        "renderTreatment": {
            "stylePreset": "Dramatic Cool",
            "filters": {
                "brightness": 0.94,
                "contrast": 1.08,
                "saturation": 0.9,
                "warmth": -0.2,
                "fade": 0.1,
            },
            "captionStyle": {},
            "clipSpeed": 1.25,
            "clipCrop": {"zoom": 1.6, "focusX": 0.25, "focusY": 0.7},
        },
        "demand": {"formatMix": {"truck-scenic": 1.0}},
    }
    result = {
        "pageId": "tt-tucker-reeves",
        "recipeId": "truck-scenic:master",
        "engine": "ai_video",
        "recipeVersion": "dossier-0123456789abcdef",
        "dossierRevision": "rev-generation",
        "recipeSpecCanonical": json.dumps(spec, sort_keys=True, separators=(",", ":")),
    }
    result.update(overrides)
    return result


@pytest.fixture(autouse=True)
def ready_runtime(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_GENERATION_MODE", "ready")
    monkeypatch.setitem(API_KEYS, "replicate", "test-key")


def test_truck_recipe_resolves_from_the_master_pages_engine_and_server_owned_provider():
    recipe = resolve_generation_recipe(publication())
    assert recipe is not None
    assert recipe.family_name == "truck"
    assert recipe.provider_model == "minimax/hailuo-2.3"
    assert recipe.engine == "hailuo"
    # truck-scenic's own catalog (recipes/generation/truck_scenic.v1.json).
    assert recipe.prompt_catalog_hash == "e7c2a13a818da636bb32ea3027cd3d2be1a88fd8c9c74e87cf67206f3188ceff"
    assert recipe.family["extra"]["crop_mode"] == "both"
    assert recipe.clips_per_generation == 5
    assert recipe.planned_provider_calls(1) == 1
    assert recipe.planned_provider_calls(5) == 1
    assert recipe.planned_provider_calls(6) == 2
    assert recipe.planned_provider_calls(10) == 2
    assert resolve_generation_recipe(publication(engine="wan-i2v-fast")) is None


def test_typed_v3_truck_recipe_uses_the_exact_advertised_dossier_catalog_version():
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    catalog = build_dossier_ingredient_catalog(
        payload["pageId"], spec["masterPages"], spec["masterPagesHash"],
    )
    spec["schema"] = "dossier.recipe-spec.v3"
    production = {
        "catalogVersion": "",
        "providerId": "hailuo",
        "modelId": "minimax/hailuo-2.3",
        "promptModuleId": "truck",
        "referenceSetId": None,
        "sourceLibraryId": None,
        "variationValues": {},
        "controls": {
            "crop_mode": "both", "duration": 6,
            "optimize_prompt": False, "resolution": "1080p",
        },
    }
    production["catalogVersion"] = catalog_selection_version(
        catalog, "truck-scenic", production,
    )
    spec["production"] = production
    payload["recipeSpecCanonical"] = json.dumps(
        spec, sort_keys=True, separators=(",", ":"),
    )

    recipe = resolve_generation_recipe(payload)
    assert recipe is not None
    assert recipe.recipe_spec["production"]["catalogVersion"] == production["catalogVersion"]
    assert recipe.recipe_spec["production"]["controls"]["crop_mode"] == "both"


def test_christmas_dossier_routes_to_native_vertical_generation_without_a_source_library():
    payload = publication(pageId="acct:christmas-test", recipeId="pov-seasonal:master")
    spec = json.loads(payload["recipeSpecCanonical"])
    intent, revision = master_pages(payload["pageId"], content_niche="XMAS")
    catalog = build_dossier_ingredient_catalog(payload["pageId"], intent, revision)
    assert catalog["currentFormatCandidates"] == ["pov-seasonal"]
    christmas = next(entry for entry in catalog["formats"] if entry["formatId"] == "pov-seasonal")
    model = next(entry for entry in christmas["ingredients"] if entry["ingredientId"] == "visual-model")
    assert model["options"][0]["controls"] == {}
    selection, = (
        entry for entry in christmas["productionSelections"]
        if entry["providerId"] == "h3-highspeed"
    )
    assert selection["sourceLibraryId"] is None
    assert selection["referenceSetId"] is None
    spec.update(
        schema="dossier.recipe-spec.v3",
        masterPages=intent,
        masterPagesHash=revision,
        demand={"formatMix": {"pov-seasonal": 1.0}},
        production={**selection, "variationValues": {}, "controls": {}},
    )
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))

    recipe = resolve_generation_recipe(payload)
    assert recipe is not None
    assert recipe.planned_provider_calls(3) == 3
    assert recipe.provider_model == "minimax/h3-highspeed"
    assert recipe.provider_config["cost_per_gen_usd"] == 0.24
    assert per_gen_cost_usd(recipe.engine, 8, resolution="768p") == 0.24
    assert prompt_combination_space(recipe) == 1232
    prompt, _ = compose_prompt(recipe, "christmas-test", 0)
    options = new_generation_options(recipe)
    assert "crop_mode" not in options
    assert options == {"aspect_ratio": "9:16", "duration": 8, "resolution": "768p"}
    assert _build_h3_highspeed_input(prompt, options) == {
        "prompt": prompt, "ratio": "9:16", "duration": 8,
    }
    assert PROVIDERS[recipe.engine]["strip_audio"] is True


def test_christmas_inventory_refills_after_every_original_combination_is_reserved():
    from services.control_plane_inventory import _generated_capability_quantity

    page_id = "acct:joy.to.the.world709"
    intent, revision = master_pages(
        page_id, handle="joy.to.the.world709", content_niche="XMAS",
    )
    payload = publication(pageId=page_id, recipeId="pov-seasonal:master")
    spec = json.loads(payload["recipeSpecCanonical"])
    spec.update(
        masterPages=intent, masterPagesHash=revision,
        demand={"formatMix": {"pov-seasonal": 1.0}},
    )
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    recipe = resolve_generation_recipe(payload)
    assert recipe is not None

    # Freeze the exhausted 16 x 4 x 5 bank, not slices of the expanded bank:
    # deleting/replacing old lines must not manufacture supposedly fresh supply.
    raw = (Path(__file__).parent / "fixtures/christmas_pov.exhausted.v1.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == (
        "7084e5b04d2a07493811dcc37c50459803876eabc9a596da3f91f31f76296255"
    )
    original_family = json.loads(raw)["families"]["christmas-pov"]
    original = replace(
        recipe, family=original_family,
        prompt_catalog_hash=hashlib.sha256(raw).hexdigest(),
    )
    assert prompt_combination_space(original) == 320
    for slot, values in original_family["slots"].items():
        current = recipe.family["slots"][slot]
        assert current[:len(values)] == values
        assert len(current) == len(set(current)), slot
        assert len(current) - len(values) >= (6 if slot == "scene" else 3)

    used = plan_prompt_combinations(original, "exhausted-christmas-bank", 320, set())
    used_hashes = {item["promptHash"] for item in used}
    assert len(used_hashes) == 320
    # Main releases completed reservations. Keeping the entire old bank active
    # is stricter: prove the new supply does not merely reuse completed prompts.
    store = {"jobs": {"original-bank": {
        "pageId": page_id, "sourceKind": "generated", "status": "queued",
        "promptCatalogHash": original.prompt_catalog_hash,
        "family": original.family_name, "providerModel": original.provider_model,
        "promptPlan": used, "clips": [],
    }}}
    assert _generated_capability_quantity(store, original, page_id, intent) == 0
    assert _generated_capability_quantity(store, recipe, page_id, intent) == 10
    fresh = plan_prompt_combinations(recipe, "christmas-refill", 30, used_hashes)
    assert len(fresh) == 30
    assert len({item["promptHash"] for item in fresh}) == 30
    assert not used_hashes.intersection(item["promptHash"] for item in fresh)


def _christmas_local_publication():
    payload = publication(pageId="acct:christmas-test", recipeId="pov-seasonal:master")
    spec = json.loads(payload["recipeSpecCanonical"])
    intent, revision = master_pages(payload["pageId"], content_niche="XMAS")
    catalog = build_dossier_ingredient_catalog(payload["pageId"], intent, revision)
    christmas = next(entry for entry in catalog["formats"] if entry["formatId"] == "pov-seasonal")
    selection, = (
        entry for entry in christmas["productionSelections"]
        if entry["providerId"] == "local-h3-vertical"
    )
    spec.update(
        schema="dossier.recipe-spec.v3",
        masterPages=intent,
        masterPagesHash=revision,
        demand={"formatMix": {"pov-seasonal": 1.0}},
        production={**selection, "variationValues": {}, "controls": {}},
    )
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return christmas, selection, payload


def test_christmas_offers_the_studio_h3_as_an_opt_in_free_engine(monkeypatch):
    from providers import comfyui

    monkeypatch.setitem(API_KEYS, "comfyui", "http://comfy.test:8188")
    christmas, selection, payload = _christmas_local_publication()
    model = next(entry for entry in christmas["ingredients"] if entry["ingredientId"] == "visual-model")
    # The paid Replicate engine stays the default; the local one is an alternative.
    assert model["binding"]["providerId"] == "h3-highspeed"
    assert {option["providerId"] for option in model["options"]} == {
        "h3-highspeed", "local-h3-vertical",
    }
    assert selection["modelId"] == comfyui.H3_FL2VA

    recipe = resolve_generation_recipe(payload)
    assert recipe is not None
    assert recipe.engine == "local-h3-vertical"
    assert recipe.provider_model == comfyui.H3_FL2VA
    assert recipe.provider_config["cost_per_gen_usd"] == 0
    assert recipe.planned_provider_calls(3) == 3
    assert new_generation_options(recipe) == {
        "aspect_ratio": "9:16", "duration": 8, "resolution": "768p",
    }
    # Same native portrait frame and 8 s length as the paid H3 Highspeed clips.
    graph = comfyui.build_workflow("snowy street", {
        **new_generation_options(recipe),
        "variant": PROVIDERS[recipe.engine]["variant"],
        "model_id": recipe.provider_model,
    })
    assert (graph["h3"]["inputs"]["width"], graph["h3"]["inputs"]["height"]) == (768, 1344)
    assert graph["h3"]["inputs"]["length"] == 192


def test_christmas_local_engine_is_unavailable_without_a_comfyui_server(monkeypatch):
    monkeypatch.setitem(API_KEYS, "comfyui", "")
    _, _, payload = _christmas_local_publication()
    assert resolve_generation_recipe(payload) is None
    assert resolve_generation_recipe(payload, require_runtime=False) is not None


def test_christmas_local_engine_is_not_offered_to_other_formats():
    intent, revision = master_pages("tt-tucker-reeves", handle="tucker.reeves")
    catalog = build_dossier_ingredient_catalog("tt-tucker-reeves", intent, revision)
    for entry in catalog["formats"]:
        if entry["formatId"] == "pov-seasonal":
            continue
        for ingredient in entry["ingredients"]:
            assert all(
                option.get("providerId") != "local-h3-vertical"
                for option in ingredient.get("options", [])
            ), entry["formatId"]
    assert "local-h3-vertical" not in load_prompt_catalog()[0]["providers"]


def _truck_local_publication():
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    catalog = build_dossier_ingredient_catalog(
        payload["pageId"], spec["masterPages"], spec["masterPagesHash"],
    )
    truck = next(entry for entry in catalog["formats"] if entry["formatId"] == "truck-scenic")
    selection, = (
        entry for entry in truck["productionSelections"]
        if entry["providerId"] == "local-h3"
    )
    spec.update(
        schema="dossier.recipe-spec.v3",
        production={**selection, "variationValues": {}, "controls": {}},
    )
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return truck, selection, payload


def test_truck_scenic_offers_the_studio_h3_as_an_opt_in_free_engine(monkeypatch):
    from providers import base, comfyui

    monkeypatch.setitem(API_KEYS, "comfyui", "http://comfy.test:8188")
    truck, selection, payload = _truck_local_publication()
    model = next(entry for entry in truck["ingredients"] if entry["ingredientId"] == "visual-model")
    # Paid Hailuo stays the bound default; the local engine is one more option
    # beside the two truck-scenic already offered.
    assert model["binding"]["providerId"] == "hailuo"
    assert {option["providerId"] for option in model["options"]} == {
        "flux-image", "hailuo", "local-h3",
    }
    assert selection["modelId"] == comfyui.H3_FL2VA
    # A configured ComfyUI moves no page by itself: without a local selection
    # the truck recipe still resolves to Hailuo.
    assert resolve_generation_recipe(publication()).engine == "hailuo"

    recipe = resolve_generation_recipe(payload)
    assert recipe is not None
    assert recipe.engine == "local-h3"
    assert recipe.family_name == "truck"
    assert recipe.provider_model == comfyui.H3_FL2VA
    assert recipe.provider_config["cost_per_gen_usd"] == 0
    assert per_gen_cost_usd(recipe.engine, 6, resolution="768p") == 0
    # One 16:9 master still feeds the family's five-way crop, like Hailuo.
    assert recipe.clips_per_generation == 5
    assert recipe.planned_provider_calls(5) == 1
    assert recipe.planned_provider_calls(10) == 2
    assert recipe.engine in base.FORCE_LANDSCAPE
    assert new_generation_options(recipe) == {
        "crop_mode": "both", "duration": 6, "optimize_prompt": False, "resolution": "768p",
    }
    graph = comfyui.build_workflow("parked truck by a lake", {
        **new_generation_options(recipe),
        "variant": PROVIDERS[recipe.engine]["variant"],
        "model_id": recipe.provider_model,
    })
    assert (graph["h3"]["inputs"]["width"], graph["h3"]["inputs"]["height"]) == (1344, 768)
    # Six seconds on H3's 17n + 5 frame grid at 24 fps.
    assert graph["h3"]["inputs"]["length"] == 158


def test_truck_scenic_local_engine_is_unavailable_without_a_comfyui_server(monkeypatch):
    monkeypatch.setitem(API_KEYS, "comfyui", "")
    _, _, payload = _truck_local_publication()
    assert resolve_generation_recipe(payload) is None
    assert generation_recipe_unavailable_reason(payload) == "provider_runtime"
    assert resolve_generation_recipe(payload, require_runtime=False) is not None


def test_truck_scenic_local_engine_is_not_offered_to_other_formats():
    from services.content_engine_registry import load_engine_registry

    for page_id, kwargs in (
        ("tt-tucker-reeves", {"handle": "tucker.reeves"}),
        ("acct:christmas-test", {"content_niche": "XMAS"}),
    ):
        intent, revision = master_pages(page_id, **kwargs)
        catalog = build_dossier_ingredient_catalog(page_id, intent, revision)
        for entry in catalog["formats"]:
            if entry["formatId"] == "truck-scenic":
                continue
            for ingredient in entry["ingredients"]:
                assert all(
                    option.get("providerId") != "local-h3"
                    for option in ingredient.get("options", [])
                ), entry["formatId"]
            assert all(
                selection.get("providerId") != "local-h3"
                for selection in entry.get("productionSelections", [])
            ), entry["formatId"]
    assert "local-h3" not in load_prompt_catalog()[0]["providers"]
    profiles, _ = load_engine_registry()
    for slug, profile in profiles.items():
        if slug != "truck-scenic" and profile.executor_kind == "prompt_family":
            assert "local-h3" not in load_prompt_catalog(slug)[0]["providers"], slug


def test_h3_audio_removal_preserves_video_packets(tmp_path):
    path = tmp_path / "h3.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=64x112:rate=24",
         "-f", "lavfi", "-i", "sine", "-t", "1", "-c:v", "libx264", "-c:a", "aac", str(path)],
        check=True,
    )

    def probe():
        return json.loads(subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-show_packets",
             "-show_data_hash", "sha256", "-of", "json", str(path)],
        ))

    before = probe()
    _strip_video_audio(path)
    after = probe()
    assert [s["codec_type"] for s in before["streams"]] == ["video", "audio"]
    assert [s["codec_type"] for s in after["streams"]] == ["video"]
    assert [p["data_hash"] for p in after["packets"]] == [
        p["data_hash"] for p in before["packets"] if p["codec_type"] == "video"
    ]


def test_typed_v4_truck_recipe_preserves_the_control_plane_caption_selection():
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    catalog = build_dossier_ingredient_catalog(
        payload["pageId"], spec["masterPages"], spec["masterPagesHash"],
    )
    production = {
        "catalogVersion": "",
        "providerId": "hailuo",
        "modelId": "minimax/hailuo-2.3",
        "promptModuleId": "truck",
        "referenceSetId": None,
        "sourceLibraryId": None,
        "variationValues": {},
        "controls": {
            "crop_mode": "both", "duration": 6,
            "optimize_prompt": False, "resolution": "1080p",
        },
    }
    production["catalogVersion"] = catalog_selection_version(
        catalog, "truck-scenic", production,
    )
    spec.update({
        "schema": "dossier.recipe-spec.v4",
        "production": production,
        "captionDiscipline": {
            "captionSet": "truck-tok",
            "register": ["heartbreak_relationship", "relationship_sincere"],
            "slingshotShare": None,
        },
    })
    payload["recipeSpecCanonical"] = json.dumps(
        spec, sort_keys=True, separators=(",", ":"),
    )

    recipe = resolve_generation_recipe(payload)
    assert recipe is not None
    assert recipe.recipe_spec["captionDiscipline"] == spec["captionDiscipline"]


def test_typed_v3_truck_recipe_accepts_only_a_full_pinned_publication(monkeypatch):
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["schema"] = "dossier.recipe-spec.v3"
    legacy_catalog_version = next(iter(
        PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS_BY_PUBLICATION.values()
    ))
    spec["production"] = {
        "catalogVersion": legacy_catalog_version,
        "providerId": "hailuo",
        "modelId": "minimax/hailuo-2.3",
        "promptModuleId": "truck",
        "referenceSetId": None,
        "sourceLibraryId": None,
        "variationValues": {},
        "controls": {
            "crop_mode": "both", "duration": 6,
            "optimize_prompt": False, "resolution": "1080p",
        },
    }
    payload["recipeSpecCanonical"] = json.dumps(
        spec, sort_keys=True, separators=(",", ":"),
    )
    payload["recipeSpecHash"] = "sha256:" + hashlib.sha256(
        payload["recipeSpecCanonical"].encode(),
    ).hexdigest()
    key = (
        payload["pageId"], payload["recipeId"], payload["recipeVersion"],
        payload["dossierRevision"], payload["recipeSpecHash"],
    )
    monkeypatch.setitem(
        PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS_BY_PUBLICATION,
        key,
        legacy_catalog_version,
    )
    assert resolve_generation_recipe(payload) is not None

    changed_revision = {**payload, "dossierRevision": "rev-other"}
    assert resolve_generation_recipe(changed_revision) is None
    changed_hash = {**payload, "recipeSpecHash": "sha256:" + "e" * 64}
    assert resolve_generation_recipe(changed_hash) is None


def test_typed_v3_truck_recipe_rejects_a_pinned_hash_on_another_publication():
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["schema"] = "dossier.recipe-spec.v3"
    spec["production"] = {
        "catalogVersion": next(iter(
            PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS_BY_PUBLICATION.values()
        )),
        "providerId": "hailuo",
        "modelId": "minimax/hailuo-2.3",
        "promptModuleId": "truck",
        "referenceSetId": None,
        "sourceLibraryId": None,
        "variationValues": {},
        "controls": {},
    }
    payload["recipeSpecCanonical"] = json.dumps(
        spec, sort_keys=True, separators=(",", ":"),
    )
    assert resolve_generation_recipe(payload) is None


def test_typed_v3_truck_recipe_rejects_an_arbitrary_stale_catalog_version():
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["schema"] = "dossier.recipe-spec.v3"
    spec["production"] = {
        "catalogVersion": "sha256:" + "f" * 64,
        "providerId": "hailuo",
        "modelId": "minimax/hailuo-2.3",
        "promptModuleId": "truck",
        "referenceSetId": None,
        "sourceLibraryId": None,
        "variationValues": {},
        "controls": {},
    }
    payload["recipeSpecCanonical"] = json.dumps(
        spec, sort_keys=True, separators=(",", ":"),
    )
    assert resolve_generation_recipe(payload) is None


def test_master_pages_niche_cannot_borrow_another_niches_generator():
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    intent, revision = master_pages(
        "tt-tucker-reeves", handle="tucker.reeves",
        content_niche="Coffee", content_engine="ai_video",
    )
    spec["masterPages"] = intent
    spec["masterPagesHash"] = revision
    payload["recipeSpecCanonical"] = json.dumps(
        spec, sort_keys=True, separators=(",", ":"),
    )
    assert resolve_generation_recipe(payload) is None

    coffee = _format_publication(
        "construction-scenic", "construction-scenic:master", "ai_video",
    )
    assert resolve_generation_recipe(coffee) is None


def test_generation_mode_and_provider_credential_fail_closed(monkeypatch):
    monkeypatch.setenv("CONTENT_LAB_GENERATION_MODE", "off")
    assert resolve_generation_recipe(publication()) is None
    monkeypatch.setenv("CONTENT_LAB_GENERATION_MODE", "ready")
    monkeypatch.setitem(API_KEYS, "replicate", None)
    assert resolve_generation_recipe(publication()) is None


def _format_publication(format_slug, recipe_id, engine):
    payload = publication(recipeId=recipe_id, engine=engine)
    spec = json.loads(payload["recipeSpecCanonical"])
    niche = {"boat-lake": "BOAT", "silhouette-truck": "silhouette", "pov-scenic": "POV — Scenic"}.get(format_slug, "TRUCK")
    intent, revision = master_pages("tt-tucker-reeves", handle="tucker.reeves", content_niche=niche, content_engine=engine)
    spec["masterPages"] = intent
    spec["masterPagesHash"] = revision
    spec["demand"]["formatMix"] = {format_slug: 1.0}
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    return payload


def test_recommissioned_boat_and_silhouette_are_advertised_after_operator_lift():
    # The 8249ba1 quarantine was lifted by operator decision (2026-09-11):
    # both formats are commissioned again and their recipes resolve.
    boat = resolve_generation_recipe(_format_publication(
        "boat-lake", "boat-lake:master", "ai_video",
    ))
    assert boat is not None
    assert boat.engine == "hailuo"
    assert boat.provider_model == "minimax/hailuo-2.3"
    assert boat.family["method"] == "t2v"
    assert boat.family.get("base_anchor") is None
    assert boat.family["extra"]["crop_mode"] == "both"
    assert boat.clips_per_generation == 5
    assert boat.planned_provider_calls(10) == 2
    prompts = {compose_prompt(boat, "boat-variety", i)[0] for i in range(6)}
    assert len(prompts) > 1
    assert all("identical to the reference" not in prompt for prompt in prompts)
    silhouette = resolve_generation_recipe(_format_publication(
        "silhouette-truck", "silhouette-truck:master", "ai_video",
    ))
    assert silhouette is not None
    assert silhouette.family["method"] == "t2i"
    assert silhouette.engine == "flux-image"
    assert silhouette.provider_model == "black-forest-labs/flux-2-pro"
    assert silhouette.family.get("base_anchor") is None
    prompt, _ = compose_prompt(silhouette, "static-silhouette", 0)
    assert "pickup truck parked in an open field" in prompt
    assert "single still photograph" in prompt
    assert "Motion:" not in prompt


def test_only_the_silhouette_flux_recipe_sends_a_raised_safety_tolerance():
    # 2026-09-25: at Replicate's default tolerance (2) the silhouette stills
    # were flagged E005 "sensitive" on 23 of 83 FLUX calls. Only that recipe
    # opts in, at the lowest step above the default.
    silhouette = resolve_generation_recipe(_format_publication(
        "silhouette-truck", "silhouette-truck:master", "ai_video",
    ))
    options = generation_options(silhouette)
    assert options["safety_tolerance"] == 3
    prompt, _ = compose_prompt(silhouette, "static-silhouette", 0)
    assert _build_flux_2_pro_input(prompt, options)["safety_tolerance"] == 3

    for format_slug in ("truck-scenic", "boat-lake"):
        other = resolve_generation_recipe(_format_publication(
            format_slug, f"{format_slug}:master", "ai_video",
        ))
        assert other is not None
        assert "safety_tolerance" not in generation_options(other)


@pytest.mark.parametrize("format_slug", ["truck-scenic", "boat-lake"])
def test_new_hailuo_jobs_use_768p_six_seconds_even_with_saved_premium_controls(format_slug):
    recipe = resolve_generation_recipe(_format_publication(
        format_slug, f"{format_slug}:master", "ai_video",
    ))
    recipe.recipe_spec["production"] = {"controls": {"resolution": "1080p", "duration": 10}}
    original = generation_options(recipe)
    economical = new_generation_options(recipe)
    assert economical == {**original, "resolution": "768p", "duration": 6}
    assert economical["crop_mode"] == "both"
    # Old paid predictions can still reconstruct the identical original input.
    assert generation_options(recipe) == original
    assert original["resolution"] == "1080p" and original["duration"] == 10


def test_new_job_economy_options_leave_other_models_unchanged():
    recipe = resolve_generation_recipe(_format_publication(
        "silhouette-truck", "silhouette-truck:master", "ai_video",
    ))
    assert new_generation_options(recipe) == generation_options(recipe)


def test_safety_tolerance_leaves_the_silhouette_catalog_and_prompt_plan_unchanged():
    # The silhouette catalog bytes are its version and the prompt-plan
    # authority; the moderation level must not re-version saved recipes.
    _, version = load_prompt_catalog("silhouette-truck")
    assert version == "2ba10a69a2a25eb0c60ed238b9badb5b7531a994a364e0f06ef4acfcc7bda3a0"
    silhouette = resolve_generation_recipe(_format_publication(
        "silhouette-truck", "silhouette-truck:master", "ai_video",
    ))
    assert silhouette.executor_version == f"sha256:{version}"
    assert "safety_tolerance" not in silhouette.provider_config["base_input"]
    assert plan_prompt_combinations(silhouette, "flux-safety-pin", 3, set()) == [
        {"combinationId": 325, "promptHash": "02729f7c6fc68c9747f67cc7e38413a679c65d119e5dbddeab3dfca8c11dced0"},
        {"combinationId": 114, "promptHash": "a39b61f0f356e44af8f6fb786a5f60ed97ed8ae409c644d79b67b802ba4301ef"},
        {"combinationId": 443, "promptHash": "dfbc78c02af227f048c76266aa8458fc569ef72fa2a6d7f091e7eb86482da8ca"},
    ]


def test_scenic_is_not_misrouted_through_the_ai_video_resolver():
    assert resolve_generation_recipe(_format_publication(
        "pov-scenic", "pov-scenic:master", "sourced_video",
    )) is None


def test_malformed_or_out_of_range_treatment_is_not_advertised():
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["renderTreatment"]["filters"]["vignette"] = 1.5
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    assert resolve_generation_recipe(payload) is None

    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["renderTreatment"]["clipSpeed"] = 2.01
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    assert resolve_generation_recipe(payload) is None

    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["renderTreatment"]["clipCrop"]["focusX"] = -0.01
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    assert resolve_generation_recipe(payload) is None

    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["renderTreatment"]["filters"]["brightness"] = "bright"
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    assert resolve_generation_recipe(payload) is None


@pytest.mark.asyncio
async def test_manifest_anchors_are_hash_verified_and_rotate_without_replacement():
    first = b"first-anchor"
    second = b"second-anchor"
    first_sha = hashlib.sha256(first).hexdigest()
    second_sha = hashlib.sha256(second).hexdigest()
    manifest = json.dumps({
        "schema": "rail.anchor-pool.v1",
        "recipeId": "silhouette-truck:master",
        "format": "silhouette-truck",
        "rotation": "deterministic_without_replacement",
        "anchors": [
            {"path": "anchors/first.png", "sha256": first_sha, "bytes": len(first)},
            {"path": "anchors/second.png", "sha256": second_sha, "bytes": len(second)},
        ],
    }, sort_keys=True, separators=(",", ":")).encode()
    manifest_sha = hashlib.sha256(manifest).hexdigest()
    recipe = GenerationRecipe(
        recipe_id="silhouette-truck:master",
        format_slug="silhouette-truck",
        family_name="silhouette",
        engine="wan-i2v-fast",
        provider_model="wan-video/wan-2.2-i2v-fast",
        engine_registry_hash="registry",
        format_contract_version="contract",
        material_source="generated_video",
        asset_type="video/mp4",
        executor_version="executor",
        prompt_catalog_hash="catalog",
        family={
            "method": "i2v",
            "anchor_manifest_sha256": manifest_sha,
            "anchor_count": 2,
        },
        provider_config={},
        recipe_spec={},
    )

    objects = {
        (manifest_sha, "json"): manifest,
        (first_sha, "png"): first,
        (second_sha, "png"): second,
    }

    async def fetcher(sha256, extension, max_bytes):
        value = objects[(sha256, extension)]
        assert len(value) <= max_bytes
        return value

    anchor0 = await load_generation_anchor(recipe, "stable-run", 0, fetcher=fetcher)
    anchor1 = await load_generation_anchor(recipe, "stable-run", 1, fetcher=fetcher)
    assert anchor0[1]["sha256"] != anchor1[1]["sha256"]
    assert anchor0[1]["manifestSha256"] == manifest_sha
    assert anchor0[0].startswith("data:image/png;base64,")

    async def tampered(sha256, extension, max_bytes):
        value = await fetcher(sha256, extension, max_bytes)
        return value if extension == "json" else value + b"tampered"

    with pytest.raises(RuntimeError, match="byte length"):
        await load_generation_anchor(recipe, "stable-run", 0, fetcher=tampered)


def test_prompt_rotation_is_deterministic_and_non_repeating():
    recipe = resolve_generation_recipe(publication())
    prompts = [compose_prompt(recipe, "page:policy:job", index)[0] for index in range(20)]
    assert prompts == [compose_prompt(recipe, "page:policy:job", index)[0] for index in range(20)]
    assert len(set(prompts)) == 20
    assert all("{" not in prompt and "}" not in prompt for prompt in prompts)


def test_prompt_planner_counts_only_effective_variations_and_fails_closed_at_exhaustion():
    recipe = resolve_generation_recipe(publication())
    selected = recipe.recipe_spec.setdefault("production", {}).setdefault(
        "variationValues", {},
    )
    for name, values in recipe.family["slots"].items():
        selected[name] = values[0]

    assert prompt_combination_space(recipe) == 1
    first = plan_prompt_combinations(recipe, "first-job", 1, set())
    assert len(first) == 1
    assert plan_prompt_combinations(
        recipe, "second-job", 1, {first[0]["promptHash"]},
    ) == []


def test_dossier_filter_units_map_to_the_existing_ffmpeg_slider_contract():
    recipe = resolve_generation_recipe(publication())
    recipe.recipe_spec["renderTreatment"]["filters"].update({"grain": 0.2, "vignette": 0.3})
    assert dossier_filters_to_color_correction(recipe) == {
        "brightness": pytest.approx(-6.0),
        "contrast": pytest.approx(8.0),
        "saturation": pytest.approx(-10.0),
        "temperature": pytest.approx(-20.0),
        "fade": pytest.approx(10.0),
        "grain": pytest.approx(20.0),
        "vignette": pytest.approx(30.0),
    }
    assert dossier_clip_speed(recipe) == pytest.approx(1.25)
    assert dossier_clip_crop(recipe) == {
        "zoom": pytest.approx(1.6),
        "focusX": pytest.approx(0.25),
        "focusY": pytest.approx(0.7),
    }

    old = publication()
    spec = json.loads(old["recipeSpecCanonical"])
    spec["renderTreatment"].pop("clipSpeed")
    spec["renderTreatment"].pop("clipCrop")
    old["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    legacy = resolve_generation_recipe(old)
    assert dossier_clip_speed(legacy) == pytest.approx(1.0)
    assert dossier_clip_crop(legacy) is None


@pytest.mark.parametrize("frame", ["9:16", "16:9", "1:1", "3:4", "4:3"])
def test_page_frame_resolves_without_changing_source_treatment(frame):
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["renderTreatment"]["frame"] = frame
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    framed = resolve_generation_recipe(payload)
    plain = resolve_generation_recipe(publication())
    assert framed is not None and plain is not None
    assert framed.recipe_spec["renderTreatment"]["frame"] == frame
    assert dossier_clip_speed(framed) == dossier_clip_speed(plain)
    assert dossier_clip_crop(framed) == dossier_clip_crop(plain)


@pytest.mark.parametrize("frame", ["2:3", "", None, 1.0, ["16:9"]])
def test_unknown_page_frame_is_not_executable(frame):
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["renderTreatment"]["frame"] = frame
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    assert resolve_generation_recipe(payload) is None


@pytest.mark.parametrize("frame", ["16:9", "1:1", "3:4", "4:3"])
@pytest.mark.parametrize("fit", ["fill", "fit"])
def test_frame_fit_resolves_without_changing_source_treatment(frame, fit):
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["renderTreatment"].update(frame=frame, frameFit=fit)
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    framed = resolve_generation_recipe(payload)
    plain = resolve_generation_recipe(publication())
    assert framed is not None and plain is not None
    assert framed.recipe_spec["renderTreatment"]["frameFit"] == fit
    assert dossier_clip_speed(framed) == dossier_clip_speed(plain)
    assert dossier_clip_crop(framed) == dossier_clip_crop(plain)


@pytest.mark.parametrize("render", [
    {"frameFit": "fit"}, {"frame": "9:16", "frameFit": "fill"},
    {"frame": "16:9", "frameFit": "stretch"}, {"frame": "16:9", "frameFit": None},
])
def test_frame_fit_without_a_frame_or_unknown_is_not_executable(render):
    payload = publication()
    spec = json.loads(payload["recipeSpecCanonical"])
    spec["renderTreatment"].update(render)
    payload["recipeSpecCanonical"] = json.dumps(spec, sort_keys=True, separators=(",", ":"))
    assert resolve_generation_recipe(payload) is None


def _logged_reason(caplog):
    lines = [r.getMessage() for r in caplog.records if "registered dossier recipe unavailable" in r.getMessage()]
    assert len(lines) == 1, lines
    return lines[0].rsplit("reason=", 1)[1]


def test_unavailable_reason_returns_the_exact_logged_reason(monkeypatch, caplog):
    """zeroPlanRecipes ``detail`` is the resolver's own logged reason= string,
    exercised through the REAL function (no stub), for three failure cases;
    each case must equal its own logged reason, and the two causes the test
    compares as distinct (engine mismatch vs generation mode off) are asserted
    non-equal."""
    from services.control_plane_generation import generation_recipe_unavailable_reason
    import logging

    # A recipe that resolves has no reason.
    assert resolve_generation_recipe(publication()) is not None
    assert generation_recipe_unavailable_reason(publication()) is None

    cases = []
    cases.append(("engine", lambda: publication(engine="wan-i2v-fast")))

    def mode_off():
        monkeypatch.setenv("CONTENT_LAB_GENERATION_MODE", "off")
        return publication()

    def no_key():
        monkeypatch.setenv("CONTENT_LAB_GENERATION_MODE", "ready")
        monkeypatch.setitem(API_KEYS, "replicate", None)
        return publication()

    cases.append(("mode_off", mode_off))
    cases.append(("no_key", no_key))
    seen = {}
    for name, make in cases:
        payload = make()
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            assert resolve_generation_recipe(payload) is None
        logged = _logged_reason(caplog)
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            got = generation_recipe_unavailable_reason(payload)
        assert got is not None and got == logged, (name, got, logged)
        seen[name] = got
    # The reasons are real, distinct causes, not one collapsed label.
    assert seen["engine"] != seen["mode_off"], seen
