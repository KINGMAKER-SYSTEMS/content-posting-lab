"""Visual ingredient catalog for the page Dossier editor.

The existing registries correctly fail closed, but they expose independent
views of the same creative system: format DNA, commissioned executors, prompt
modules, model capabilities, reference anchors, and approved source libraries.
This module joins those authorities into one read-only, versioned catalog.

It does not resolve a page policy and it does not mutate a recipe. The control
plane overlays the page's saved bindings and active policy on this catalog.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from providers import PROVIDERS
from routers.video import PROVIDER_SCHEMAS
from services.content_engine_registry import MaterialProfile, engine_family, load_engine_registry
from services.control_plane_image_video import IMAGE_VIDEO_FORMATS, image_video_plan_for_format
from services.content_format_contracts import FormatContract, format_page_admits, load_format_contracts
from services.control_plane_generation import (
    TRUCK_SCENIC_FORMAT,
    load_prompt_catalog,
    render_treatment_capability,
)
from services.control_plane_sources import source_treatment_capability
from services.control_plane_slideshows import (
    SyzygyError,
    load_syzygy_library,
    slideshow_library_address,
    slideshow_treatment_capability,
)
from services.control_plane_source_libraries import (
    MANIFEST_DIR,
    SourceLibraryError,
    load_source_library_manifest,
)
from services.dossier_catalog_version import dossier_catalog_version
from services.master_pages_contract import exact_intent
from services.pool_supplied_pages import is_pool_supplied
from services.source_dna_registry import (
    HELD_MASTER_SHAS,
    MANIFEST_DIR as SOURCE_DNA_MANIFEST_DIR,
    RETIRED_MASTER_SHAS,
    SourceDnaLibrary,
    SourceDnaError,
    parse_source_dna_manifest,
)
from services.shipstream_source_manifest import (
    ShipStreamApprovedCutLibrary,
    ShipStreamSourceProjection,
    ShipStreamSourceError,
    ShipStreamSourceMissing,
    ShipStreamSourceUnavailable,
    load_shipstream_source_dna_library,
    load_shipstream_source_projection,
)


SCHEMA = "content-lab.dossier-ingredient-catalog.v1"
SELECTION_AUTHORITY_SCHEMA = "content-lab.dossier-selection-authority.v1"
# Lab-supply-only ingredients the Worker's vault pool replaces for listed pages.
POOL_SUPPLIED_INGREDIENT_IDS = frozenset(
    {"image-library", "slideshow-treatment", "lyric-timing"}
)
# Formats on LISTED pool-supplied pages that advertise the Look-only grade
# dials (Worker Dossier draws the 7 dials only for kind render_treatment).
# Speed and crop are not offered: the binding carries filters only, every
# default is the identity, so a page that never touches a dial keeps posting
# the clip exactly as the pool supplies it.
POOL_LOOK_TREATMENT_FORMATS = frozenset({
    "lyric-edits", "coffee-slideshow", "image-video", "meme-slideshow",
    "single-image-video", "ugc-slideshow",
})
DOSSIER_LIBRARY_TIMEOUT_SECONDS = 2.0
PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS_BY_PUBLICATION = {
    # Exact active v3 publications inventoried through the live dossier
    # gateway on 2026-09-01 before this migration. The tuple binding prevents
    # a legacy fleet hash from authorizing any newly registered publication.
    (
        "tt-chase-miles-4l",
        "pov-dirt-bike:master",
        "dossier-07c9d7bde75fe1d3",
        "437-3c0955cd95d9235f",
        "sha256:07c9d7bde75fe1d3603c74737b96e2ef9ad02b97f87e218b97b1e05ce1251781",
    ): "sha256:217efb75a3f98ba1ea96dc7dc57a5e012b3f87891b59cbc42ea5ca1db8d66da1",
    (
        "acct:rail:bacc74107b722f39adfc0347",
        "truck-scenic:master",
        "dossier-bc754ff466dcd88a",
        "458-71742be29acbf84a",
        "sha256:bc754ff466dcd88accbde7961c2e3d4b3ada890302e151839189ab768451e60b",
    ): "sha256:217efb75a3f98ba1ea96dc7dc57a5e012b3f87891b59cbc42ea5ca1db8d66da1",
    (
        "tt-warner-beaujenkins",
        "truck-scenic:master",
        "dossier-9374e7859261ba0c",
        "646-fd890ef54d6ae5b8",
        "sha256:9374e7859261ba0c7945a8652a30d5c5a0023e5cf2c8ef0cbad98719969721ca",
    ): "sha256:00910ba76b3ba4cba312670fa734e6ac769fd7cfe42ea946d8599b318feb2b69",
    (
        "tt-warner-codyjames6-7",
        "truck-scenic:master",
        "dossier-d70e3f73aa097590",
        "648-f5e84a9fb80874b9",
        "sha256:d70e3f73aa097590f8e6bbb61025e76f186dc94aa49a521ef5de85366f031adf",
    ): "sha256:00910ba76b3ba4cba312670fa734e6ac769fd7cfe42ea946d8599b318feb2b69",
    (
        "tt-warner-between-the-lines66",
        "pov-night-core:master",
        "dossier-5e096b7c00e4e84c",
        "528-ccf647c8c28362b9",
        "sha256:5e096b7c00e4e84c1958a24c773e5a37d7362f64332b28096fe9c0d4fd138f74",
    ): "sha256:00910ba76b3ba4cba312670fa734e6ac769fd7cfe42ea946d8599b318feb2b69",
    (
        "tt-warner-drivetoclearmymind001",
        "pov-night-core:master",
        "dossier-7192f9772f30999b",
        "534-8243fac0434f0890",
        "sha256:7192f9772f30999bd06b4938b17549e39de224066096c5daef1294b30d24c21c",
    ): "sha256:00910ba76b3ba4cba312670fa734e6ac769fd7cfe42ea946d8599b318feb2b69",
    # 2026-09-14 silhouette anchor pool v2 re-versioned the prompt catalog
    # (2da2ce13… -> e7c2a13a…). These active non-silhouette ai_video publications
    # are materially unchanged (same model, prompt family, reference set,
    # treatment); their pre-re-version selection hash stays executable so the
    # fleet does not need a re-lock. Silhouette pages are re-locked instead.
    (
        "acct:6amthoughts-nyc",
        "coffee-tok:master",
        "dossier-89f1d037106ee8d9",
        "895-12f753c82b516ce8",
        "sha256:89f1d037106ee8d9ed2b795acb00825abb4082679a737381cc876bfe62efc3e1",
    ): "sha256:bc1d8ce2777b6e38d5260fdc01c1215900de39ecd64098e0f34a307365b2ae5a",
    (
        "acct:backroaddriver",
        "truck-scenic:master",
        "dossier-48a4f1ad895b3ce7",
        "818-208fc80b20f6d1e5",
        "sha256:48a4f1ad895b3ce75951b2c18d4fc4557d526fde35145b2885c481aa648b1de7",
    ): "sha256:a1c3dac3f75430e96fbb70507c0c4a15ffa3161bdaf707e0f00bc20b40763dbc",
    (
        "acct:coffee-tunes",
        "coffee-tok:master",
        "dossier-c4ee305f0058af21",
        "845-a9a69f8d1cbae9ce",
        "sha256:c4ee305f0058af21a5df935ef4d36c81f1321230c53df1fd95496258db7fe161",
    ): "sha256:bc1d8ce2777b6e38d5260fdc01c1215900de39ecd64098e0f34a307365b2ae5a",
    (
        "acct:earl-boone1",
        "truck-scenic:master",
        "dossier-8ca9b11fc21c8080",
        "791-1f53fb699568edb3",
        "sha256:8ca9b11fc21c808096a9137a68061d0b5d8624f395f5fca815de3785ce7fcac9",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "acct:matt-jenkins56",
        "truck-scenic:master",
        "dossier-87b3c6d8eb4f9895",
        "797-8e1b4124a90b6e42",
        "sha256:87b3c6d8eb4f9895d8a4d17509f69fdad4e691525a09605b911fb01a46f488a9",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "acct:rail:5ad66e4b4b735115ae660111",
        "coffee-tok:master",
        "dossier-bd96b2459d4c69d3",
        "676-147d5a52a6793f3b",
        "sha256:bd96b2459d4c69d38225eabff9073698d90b78b963293a76f89754793d5c3043",
    ): "sha256:bc1d8ce2777b6e38d5260fdc01c1215900de39ecd64098e0f34a307365b2ae5a",
    (
        "acct:rail:bacc74107b722f39adfc0347",
        "truck-scenic:master",
        "dossier-5cde661ce314bb23",
        "811-6acdc4e0996e1b3a",
        "sha256:5cde661ce314bb23c1abfaf4e1423fd7d8ad5c65595ae71dfcd9210f2e153963",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "acct:rail:e4fedfe529058ecbf023e7f5",
        "truck-scenic:master",
        "dossier-d37fe862737ff844",
        "810-2a4a05325b7b7b25",
        "sha256:d37fe862737ff844fbe01bd793277912341607438a39972da56deaaf548f2671",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "acct:rhett0153",
        "truck-scenic:master",
        "dossier-9c1f7861ab7e1198",
        "787-749e6f1b143204d5",
        "sha256:9c1f7861ab7e1198bd87d282491ed8c0e5fc5e10e4a30adb9b746cc59b5b659c",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "acct:train-of-thought11",
        "truck-scenic:master",
        "dossier-83228afb6ba5197f",
        "806-01eeaa6c1785e600",
        "sha256:83228afb6ba5197f36a6285aa5b2f9156512e546ac58d22972889c13622d5b88",
    ): "sha256:a1c3dac3f75430e96fbb70507c0c4a15ffa3161bdaf707e0f00bc20b40763dbc",
    (
        "tt-boone-reynolds",
        "truck-scenic:master",
        "dossier-803fe66e0c6269f8",
        "354-f85cec96e812ddfa",
        "sha256:803fe66e0c6269f80ef2444f719b6b790c3e0a88621ebd8278f4508b9848e049",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "tt-cash-culpepper",
        "truck-scenic:master",
        "dossier-b30f41765a6f6a30",
        "354-f4a2fda1de3053d7",
        "sha256:b30f41765a6f6a309924d076d0c93420841d89c56bb2ad09302e2a54398dad79",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "tt-dallasramsey53",
        "truck-scenic:master",
        "dossier-eb6fef04d037aa12",
        "355-0d8ac834a0877181",
        "sha256:eb6fef04d037aa12d8cedd416b74409809544360813927f23a70de8d0e68480a",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "tt-deucebailey0",
        "boat-lake:master",
        "dossier-c42c91dcd73e1391",
        "854-6094863b71eb0396",
        "sha256:c42c91dcd73e13912529d12a2ee3656980754e1592a67c9b3f6b6a5710f73128",
    ): "sha256:a4e104ac3d5faab80e042b37355226200d276d84efbe6697071f5e7c26ec1aca",
    (
        "tt-dieselmechanic4life",
        "truck-scenic:master",
        "dossier-fa13f3a4a7f60473",
        "805-5ebf77dcd0beba94",
        "sha256:fa13f3a4a7f6047392e982d553c47b684a66cb7fd8dd56011f1b96cc34e3988a",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "tt-geoff-gordon24",
        "truck-scenic:master",
        "dossier-adb1ad84ff7e14ee",
        "354-fe8a2e24c1d36d9c",
        "sha256:adb1ad84ff7e14eea8837a48e3c271d151997be30503214338126796d5b40ae2",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "tt-hookedupfishing61",
        "truck-scenic:master",
        "dossier-284a19d4c67cfa9e",
        "801-9d7d61ed8d27860a",
        "sha256:284a19d4c67cfa9e87d848705a587d635b8a07e30f9edda97bfef2a020c9c371",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "tt-jetsirrskii",
        "boat-lake:master",
        "dossier-a0c8ab2b34264614",
        "852-3c17e7b838c4bcc4",
        "sha256:a0c8ab2b34264614cb4f657e61106cdacff54126fa500610fa37fa7c2e046d45",
    ): "sha256:a4e104ac3d5faab80e042b37355226200d276d84efbe6697071f5e7c26ec1aca",
    (
        "tt-southpawoutlaw1",
        "truck-scenic:master",
        "dossier-5229e5d18650f5bc",
        "797-f31d5991d19b11b1",
        "sha256:5229e5d18650f5bc70f682430b1592e372f8418241b40c5b6f04b81bfbc1737e",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
    (
        "tt-tucker-reeves",
        "truck-scenic:master",
        "dossier-9baa9418a41ccba6",
        "826-0342de9791911734",
        "sha256:9baa9418a41ccba6ea8114f6fea1440d8352624dc905b9589dc8c68ff308acd2",
    ): "sha256:a1c3dac3f75430e96fbb70507c0c4a15ffa3161bdaf707e0f00bc20b40763dbc",
    (
        "tt-waylon-berry",
        "truck-scenic:master",
        "dossier-722f7ef365cb21d2",
        "791-7fa719af478c2b76",
        "sha256:722f7ef365cb21d2018cdb28faff4bba6d389627215c6e3f11ac43070d45269e",
    ): "sha256:2f811d0e5e479b6fdef0cb3c6839ab63cc512aaa52a6bf38762ae762550f63e4",
}
PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS = frozenset(
    PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS_BY_PUBLICATION.values()
)


def is_pinned_legacy_catalog_version(
    value: Any,
    *,
    page_id: str,
    recipe_id: str,
    recipe_version: str,
    dossier_revision: str,
    recipe_spec_hash: str,
) -> bool:
    """Accept a pre-migration hash only for its inventoried publication."""
    if not isinstance(value, str):
        return False
    return value == PINNED_LEGACY_DOSSIER_CATALOG_VERSIONS_BY_PUBLICATION.get(
        (page_id, recipe_id, recipe_version, dossier_revision, recipe_spec_hash)
    )


def _selected_model_authority(option: dict[str, Any]) -> dict[str, Any]:
    def execution_shape(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: execution_shape(item)
                for key, item in value.items()
                if key not in {"label", "note", "placeholder"}
            }
        if isinstance(value, list):
            return [execution_shape(item) for item in value]
        return value

    return {
        "providerId": option.get("providerId"),
        "modelId": option.get("modelId"),
        "defaults": option.get("defaults"),
        "inputContract": option.get("inputContract"),
        "controls": execution_shape(option.get("controls")),
    }


def _selection_catalog_version(
    format_entry: dict[str, Any],
    production: dict[str, Any],
) -> str | None:
    """Version the exact selected format and ingredients, not alternatives."""
    ingredients = {
        entry["ingredientId"]: entry for entry in format_entry.get("ingredients", [])
    }
    model = ingredients.get("visual-model")
    selected_model = None
    provider_id = production.get("providerId")
    model_id = production.get("modelId")
    if (provider_id is None) != (model_id is None):
        return None
    if provider_id is not None:
        selected_model = next((
            option for option in (model or {}).get("options", [])
            if option.get("providerId") == provider_id
            and option.get("modelId") == model_id
        ), None)
        if selected_model is None:
            return None

    prompt = (ingredients.get("prompt-module") or {}).get("binding")
    if production.get("promptModuleId") != (
        prompt.get("familyId") if isinstance(prompt, dict) else None
    ):
        return None
    reference = (ingredients.get("reference-media") or {}).get("binding")
    if production.get("referenceSetId") != (
        reference.get("referenceSetId") if isinstance(reference, dict) else None
    ):
        return None
    source = (
        ingredients.get("master-source-video")
        or ingredients.get("image-library")
    )
    source_id = production.get("sourceLibraryId")
    selected_source = None
    if source_id is not None:
        selected_source = next((
            option for option in (source or {}).get("options", [])
            if option.get("libraryId") == source_id
        ), None)
        if selected_source is None:
            return None
    elif source is not None and source.get("status") != "pool_supplied":
        return None

    treatment = next((
        entry.get("binding") for entry in format_entry.get("ingredients", [])
        if entry.get("ingredientId") in {"clip-treatment", "slideshow-treatment"}
    ), None)
    timing = ingredients.get("lyric-timing")
    timing_binding = (timing or {}).get("binding")
    if timing is not None:
        if not isinstance(timing_binding, dict):
            return None
        controls = production.get("controls", {})
        if controls != {"lyricTimingSetId": timing_binding["id"]}:
            return None
    model_binding = (model or {}).get("binding")
    projection = {
        "schema": SELECTION_AUTHORITY_SCHEMA,
        "format": {
            key: format_entry.get(key) for key in (
                "formatId", "recipeId", "contentEngine", "materialSource",
                "definitionStatus", "executionStatus", "formatContractVersion",
                "executor", "review",
            )
        },
        "selection": {
            "model": None if selected_model is None else _selected_model_authority(selected_model),
            "familyOverrides": (
                model_binding.get("familyOverrides")
                if isinstance(model_binding, dict) else None
            ),
            "prompt": prompt,
            "reference": reference,
            "source": (
                {
                    key: selected_source.get(key)
                    for key in (
                        "libraryId", "lane", "subject", "role",
                        "minimumLibraryItems",
                    )
                }
                if isinstance(selected_source, dict)
                and selected_source.get("role") == "syzygy_r2_library"
                else _without_backups(selected_source)
            ),
            "treatment": treatment,
            **({"lyricTiming": timing_binding} if timing is not None else {}),
        },
    }
    canonical = json.dumps(
        projection, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return dossier_catalog_version(canonical)


def _without_backups(option):
    """The catalog version names a library by its primaries (pinned version)."""
    if isinstance(option, dict) and "backupMasters" in option:
        return {key: value for key, value in option.items() if key != "backupMasters"}
    return option


def _production_selections(format_entry: dict[str, Any]) -> list[dict[str, Any]]:
    ingredients = {
        entry["ingredientId"]: entry for entry in format_entry.get("ingredients", [])
    }
    prompt = (ingredients.get("prompt-module") or {}).get("binding")
    reference = (ingredients.get("reference-media") or {}).get("binding")
    base = {
        "promptModuleId": prompt.get("familyId") if isinstance(prompt, dict) else None,
        "referenceSetId": reference.get("referenceSetId") if isinstance(reference, dict) else None,
    }
    model = ingredients.get("visual-model")
    source = (
        ingredients.get("master-source-video")
        or ingredients.get("image-library")
    )
    if model is not None:
        identities = [{
            **base,
            "providerId": option.get("providerId"),
            "modelId": option.get("modelId"),
            "sourceLibraryId": None,
        } for option in model.get("options", [])]
    elif source is not None:
        identities = [{
            **base,
            "providerId": None,
            "modelId": None,
            "sourceLibraryId": option.get("libraryId"),
        } for option in source.get("options", [])]
        if source.get("status") == "pool_supplied":
            # A pool-supplied page registers with no Lab library id; keep any
            # explicit library options beside it so an explicit id still has
            # to match an advertised option at registration.
            identities.append({
                **base,
                "providerId": None,
                "modelId": None,
                "sourceLibraryId": None,
            })
    else:
        identities = []
    timing_ingredient = ingredients.get("lyric-timing")
    timing = (timing_ingredient or {}).get("binding")
    if isinstance(timing, dict):
        identities = [{**identity, "controls": {"lyricTimingSetId": timing["id"]}} for identity in identities]
    # No bound lyricTimingSetId means no lyric-video selection (base behavior):
    # the Worker requires a timed selection's controls to be exactly
    # {lyricTimingSetId: <bounded string>}, so a timing-less selection can never
    # be expressed and must not be emitted for listed or unlisted pages alike.
    selections: list[dict[str, Any]] = []
    for identity in identities:
        version = _selection_catalog_version(format_entry, identity)
        if version is not None:
            selections.append({"catalogVersion": version, **identity})
    return selections


def _advertised_defaults(provider_config: dict[str, Any]) -> dict[str, Any]:
    defaults = dict(provider_config.get("base_input") or {})
    if "prompt_optimizer" in defaults:
        defaults["optimize_prompt"] = bool(defaults.pop("prompt_optimizer"))
    return defaults


def _model_options(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    configured = catalog.get("providers", {})
    for provider_id, provider_config in sorted(configured.items()):
        provider = PROVIDERS.get(provider_id)
        if not isinstance(provider, dict) or not isinstance(provider_config, dict):
            continue
        controls = PROVIDER_SCHEMAS.get(provider_id)
        if not isinstance(controls, dict):
            controls = {}
        for model_id in provider.get("models", []):
            if not isinstance(model_id, str) or not model_id:
                continue
            options.append({
                "providerId": provider_id,
                "providerLabel": str(provider.get("name") or provider_id),
                "modelId": model_id,
                "defaults": _advertised_defaults(provider_config),
                "inputContract": {
                    "referenceImage": "required" if controls.get("image_required") is True else "not_advertised",
                    "lastImage": controls.get("last_image_supported") is True,
                },
                "controls": controls,
            })
    return options


def _model_binding(family: dict[str, Any], catalog: dict[str, Any]) -> dict[str, Any] | None:
    provider_id = family.get("provider")
    provider = catalog.get("providers", {}).get(provider_id)
    runtime = PROVIDERS.get(provider_id)
    if not isinstance(provider_id, str) or not isinstance(provider, dict) or not isinstance(runtime, dict):
        return None
    model_id = provider.get("model") or provider.get("replicate_model")
    if not isinstance(model_id, str) or model_id not in runtime.get("models", []):
        return None
    controls = PROVIDER_SCHEMAS.get(provider_id)
    controls = controls if isinstance(controls, dict) else {}
    return {
        "providerId": provider_id,
        "modelId": model_id,
        "inputContract": {
            "referenceImage": "required" if controls.get("image_required") is True else "not_advertised",
            "lastImage": controls.get("last_image_supported") is True,
        },
        "defaults": _advertised_defaults(provider),
        "familyOverrides": dict(family.get("extra") or {}),
    }


def _prompt_binding(family_id: str, family: dict[str, Any]) -> dict[str, Any]:
    slots = family.get("slots")
    return {
        "familyId": family_id,
        "method": family.get("method"),
        "fixedSubject": family.get("fixed_subject"),
        "template": family.get("template"),
        "motion": family.get("motion_prompt"),
        "qualityGuards": family.get("quality_guards"),
        "variationGroups": dict(slots) if isinstance(slots, dict) else {},
    }


def _reference_binding(family: dict[str, Any]) -> dict[str, Any] | None:
    manifest_sha = family.get("anchor_manifest_sha256")
    if isinstance(manifest_sha, str) and len(manifest_sha) == 64:
        return {
            "referenceSetId": f"anchor-manifest:{manifest_sha}",
            "kind": "image_set",
            "manifestSha256": manifest_sha,
            "count": family.get("anchor_count"),
            "rotation": family.get("anchor_rotation"),
        }
    base_sha = family.get("base_anchor_sha256")
    if isinstance(base_sha, str) and len(base_sha) == 64:
        return {
            "referenceSetId": f"anchor:{base_sha}",
            "kind": "image",
            "sha256": base_sha,
            "bytes": family.get("base_anchor_bytes"),
            "path": family.get("base_anchor"),
        }
    return None


def _approved_cut_library_options(format_slug: str) -> list[dict[str, Any]]:
    """Project existing v1 manifests as approved cuts, never as source DNA.

    The v1 manifest proves the selected clip bytes and their QA authority. It
    carries no master-media SHA, source duration, or cut-window lineage, so it
    cannot truthfully advertise those already-cut files as recuttable masters.
    """
    options: list[dict[str, Any]] = []
    for path in sorted(Path(MANIFEST_DIR).glob("*.json")):
        try:
            manifest = load_source_library_manifest(path.stem)
        except SourceLibraryError:
            continue
        if manifest.format_slug != format_slug:
            continue
        options.append({
            "libraryId": manifest.library_id,
            "version": f"sha256:{manifest.sha256}",
            "clipCount": len(manifest.clips),
            "totalBytes": manifest.total_bytes,
            "selectionAuthority": manifest.authority.get("selection"),
            "role": "approved_derivative_clips",
            "recutEligible": False,
            "lineageStatus": "parent_source_and_cut_window_missing",
            "clips": [{
                "sha256": clip.sha256,
                "bytes": clip.bytes,
                "filename": clip.filename,
                "railPath": clip.rail_path,
                "parentSource": None,
                "cutWindow": None,
            } for clip in manifest.clips],
        })
    return options


def _shipstream_approved_cut_option(
    library: ShipStreamApprovedCutLibrary,
) -> dict[str, Any]:
    return {
        "libraryId": library.library_id,
        "version": f"sha256:{library.sha256}",
        "pageId": library.page_id,
        "clipCount": len(library.cuts),
        "totalBytes": sum(cut.bytes for cut in library.cuts),
        "selectionAuthority": "shipstream.source-manifest.v1",
        "role": "approved_derivative_clips",
        "recutEligible": False,
        "lineageStatus": "complete",
        "clips": [{
            "ordinal": cut.ordinal,
            "sha256": cut.sha256,
            "bytes": cut.bytes,
            "filename": f"{cut.sha256}.mp4",
            "storageKey": cut.storage_key,
            "thumbnailStorageKey": (
                f"{cut.storage_key.rsplit('/', 1)[0]}/thumbs/{cut.sha256}.jpg"
            ),
            "parentSource": {
                "sha256": cut.parent_sha256,
                "type": cut.parent_type,
            },
            "cutWindow": {
                "sourceStartSeconds": cut.source_start_ms / 1_000,
                "sourceDurationSeconds": cut.source_duration_ms / 1_000,
                "outputDurationSeconds": cut.output_duration_ms / 1_000,
                "playbackSpeed": cut.playback_speed,
            },
            "media": cut.media,
            "review": cut.review,
            "uploadedAt": cut.uploaded_at,
        } for cut in library.cuts],
    }


def _master_entry(master) -> dict[str, Any]:
    return {
        "sourceId": master.source_id,
        "sha256": master.sha256,
        "bytes": master.bytes,
        "filename": master.filename,
        "mimeType": master.mime_type,
        "storageKey": master.storage_key,
        "durationMs": master.duration_ms,
        "sourceOffsetMs": master.source_offset_ms,
        "provenance": master.provenance,
    }


def _source_library_option(library: SourceDnaLibrary) -> dict[str, Any]:
    """A library as a catalog option. ``masters`` and ``masterCount`` are the
    primaries only, so the selected catalog version (which hashes this option)
    does not move when a backup is added; backups ride beside them in
    ``backupMasters`` (with their declared grade), which the version leaves out
    (_selection_catalog_version) and the Worker's media route still serves."""
    primaries = [master for master in library.masters if master.role != "backup"]
    backups = [master for master in library.masters if master.role == "backup"]
    return {
        "libraryId": library.library_id,
        "version": f"sha256:{library.sha256}",
        "pageId": library.page_id,
        "masterCount": len(primaries),
        "masters": [_master_entry(master) for master in primaries],
        **({"backupMasters": [
            {**_master_entry(master), **({"gradeOverride": master.grade_override} if master.grade_override else {})}
            for master in backups
        ]} if backups else {}),
    }


def _master_source_options(
    format_slug: str,
    page_id: str,
    shipstream_library: SourceDnaLibrary | None = None,
) -> list[dict[str, Any]]:
    options: list[dict[str, Any]] = []
    for path in sorted(Path(SOURCE_DNA_MANIFEST_DIR).glob("*.json")):
        try:
            library = parse_source_dna_manifest(path.read_bytes(), path.stem)
        except (OSError, SourceDnaError):
            continue
        if library.format_slug != format_slug or library.page_id != page_id:
            continue
        options.append(_source_library_option(library))
    if (
        shipstream_library is not None
        and shipstream_library.format_slug == format_slug
        and shipstream_library.page_id == page_id
        and all(option["libraryId"] != shipstream_library.library_id for option in options)
    ):
        options.append(_source_library_option(shipstream_library))
    return options


def _pooled_library_ids(format_slug: str, page_id: str) -> set[str]:
    """Registered libraries of this page that hold a backup master."""
    pooled: set[str] = set()
    for path in sorted(Path(SOURCE_DNA_MANIFEST_DIR).glob("*.json")):
        try:
            library = parse_source_dna_manifest(path.read_bytes(), path.stem)
        except (OSError, SourceDnaError):
            continue
        if (library.format_slug == format_slug and library.page_id == page_id
                and any(master.role == "backup" for master in library.masters)):
            pooled.add(library.library_id)
    return pooled


def _ingredient(
    ingredient_id: str,
    kind: str,
    *,
    required: bool,
    status: str,
    binding: dict[str, Any] | None = None,
    options: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "ingredientId": ingredient_id,
        "kind": kind,
        "required": required,
        "status": status,
        "binding": binding,
        "options": options or [],
    }


def _generated_ingredients(
    format_slug: str,
    catalog: dict[str, Any],
    model_options: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    format_config = catalog.get("formats", {}).get(format_slug)
    family_id = format_config.get("family") if isinstance(format_config, dict) else None
    family = catalog.get("families", {}).get(family_id)
    family = family if isinstance(family, dict) else None
    model = _model_binding(family, catalog) if family is not None else None
    prompt = _prompt_binding(family_id, family) if isinstance(family_id, str) and family is not None else None
    reference = _reference_binding(family) if family is not None else None
    model_options = [
        option for option in model_options
        # An option from a provider this build does not know is not selectable
        # at all (``_model_options`` already skips such providers); it must
        # be dropped here too, never raise.
        if option["providerId"] in PROVIDERS
        and (
            (family or {}).get("method") in PROVIDERS[option["providerId"]]["generation_methods"]
            if "generation_methods" in PROVIDERS[option["providerId"]]
            else (option["inputContract"]["referenceImage"] == "required") == (reference is not None)
        )
    ]
    reference_requirement = (
        model.get("inputContract", {}).get("referenceImage") if model is not None else None
    )
    reference_required = reference_requirement == "required"
    return [
        _ingredient(
            "visual-model", "model", required=True,
            status="bound" if model is not None else "missing",
            binding=model, options=model_options,
        ),
        _ingredient(
            "prompt-module", "prompt_module", required=True,
            status="bound" if prompt is not None else "missing",
            binding=prompt,
        ),
        _ingredient(
            "reference-media", "reference_media", required=reference_required,
            status="bound" if reference is not None else ("missing" if reference_required else "optional"),
            binding=reference,
        ),
        _ingredient(
            "clip-treatment", "render_treatment", required=True,
            status="bound", binding=render_treatment_capability(),
        ),
    ]


def _sourced_ingredients(
    format_slug: str,
    profile: MaterialProfile,
    page_id: str,
    shipstream_library: SourceDnaLibrary | None,
    shipstream_status: str | None,
    shipstream_projection: ShipStreamSourceProjection | None = None,
) -> list[dict[str, Any]]:
    options = _approved_cut_library_options(format_slug)
    projected_cuts = None
    projection_matches = (
        shipstream_projection is not None
        and shipstream_projection.source_library.format_slug == format_slug
        and shipstream_projection.source_library.page_id == page_id
    )
    if projection_matches and shipstream_projection.approved_cut_library is not None:
        projected_cuts = _shipstream_approved_cut_option(
            shipstream_projection.approved_cut_library,
        )
        options.append(projected_cuts)
    master_options = _master_source_options(format_slug, page_id, shipstream_library)
    # Retired masters (Rule #1) and held masters are never cut. A library
    # with NO clean master left is never offered as a Dossier option, even
    # though the low-level _master_source_options still enumerates it for
    # history/provenance tests, so the editor can never Save & apply it again.
    # A library that still has a clean master stays offered: the planner skips
    # its retired and held masters (resolve_source_recipe) and cuts the rest.
    def _no_clean_master(option: dict[str, Any]) -> bool:
        rows = [*option.get("masters", []), *option.get("backupMasters", [])]
        return bool(rows) and all(
            row["sha256"] in RETIRED_MASTER_SHAS or row["sha256"] in HELD_MASTER_SHAS
            for row in rows
        )

    master_options = [option for option in master_options if not _no_clean_master(option)]
    # A valid page manifest is ShipStream's current source authority. When it
    # supersedes a legacy source-dna registration, keep both choices visible but
    # bind the ShipStream library so replacement can proceed without an
    # impossible selection_required state. The one exception is a page POOL:
    # a registered library that lists a backup master (source_dna_registry
    # MASTER_ROLES) was curated by a reviewed commit, and its primary is never
    # replaced by an imported or vault-followed master. That holds only while
    # the page still publishes its pool: once its newest recipe names another
    # library, the page has left the pool and follows ShipStream like the rest.
    pooled = _pooled_library_ids(format_slug, page_id)
    if pooled:
        # routers.control_plane_recipes imports this module at load time.
        from routers.control_plane_recipes import newest_registered_source_library

        published = newest_registered_source_library(page_id, format_slug)
        if published is not None and published not in pooled:
            pooled = set()
    bound_master = next((option for option in master_options if option["libraryId"] in pooled), None)
    bound_master = bound_master or next((
        option for option in master_options
        if shipstream_library is not None
        and option["libraryId"] == shipstream_library.library_id
    ), None)
    if bound_master is None and len(master_options) == 1:
        bound_master = master_options[0]
    if projection_matches:
        selected = projected_cuts
        approved_cut_status = shipstream_projection.approved_cut_status
    else:
        selected = next(
            (option for option in options if option["libraryId"] == profile.executor_id),
            None,
        )
        if selected is None and len(options) == 1:
            selected = options[0]
        approved_cut_status = "reference" if selected is not None else "missing"
    return [
        _ingredient(
            "master-source-video", "master_video_library", required=True,
            status="bound" if bound_master is not None else (
                "selection_required" if master_options else (
                    shipstream_status or "missing"
                )
            ),
            binding=bound_master,
            options=master_options,
        ),
        _ingredient(
            "approved-cut-library", "approved_derivative_video_library", required=False,
            status=approved_cut_status,
            binding=selected, options=options,
        ),
        _ingredient(
            "clip-treatment", "render_treatment", required=True,
            status="bound",
            binding=source_treatment_capability(),
        ),
    ]


def _slideshow_ingredients(
    profile: MaterialProfile,
    master_pages: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    # The profile's own material source (registry-validated per engine).
    kind = profile.material_source
    address = (
        slideshow_library_address(profile, master_pages)
        if isinstance(master_pages, dict) else None
    )
    library_option = None
    library_status = "missing"
    if address is not None:
        try:
            library = load_syzygy_library(
                profile, master_pages, timeout=DOSSIER_LIBRARY_TIMEOUT_SECONDS,
            )
            treatment = slideshow_treatment_capability(profile.format_slug)
            minimum = treatment["minimumLibraryItems"]
            photo_ready = True
            if profile.format_slug in IMAGE_VIDEO_FORMATS:
                photo = image_video_plan_for_format(profile.format_slug, master_pages)
                minimum = len(photo["media"]) if photo is not None else 1
                inventory = {obj.key: obj.bytes for obj in library.objects}
                photo_ready = photo is not None and all(inventory.get(row["key"]) == row["bytes"] for row in photo["media"])
            library_option = {
                "libraryId": library.library_id,
                "lane": library.lane,
                "subject": library.subject,
                "role": "syzygy_r2_library",
                "minimumLibraryItems": minimum,
                "mediaCount": len(library.objects),
                "mediaKinds": sorted({item.media_type for item in library.objects}),
                "snapshotHash": f"sha256:{library.snapshot_hash}",
            }
            library_status = (
                "bound" if photo_ready and len(library.objects) >= minimum else "missing"
            )
        except SyzygyError:
            library_status = "unavailable"
        try:
            treatment_binding = slideshow_treatment_capability(profile.format_slug)
            if profile.format_slug in IMAGE_VIDEO_FORMATS:
                photo = image_video_plan_for_format(profile.format_slug, master_pages)
                if photo is not None:
                    count = len(photo["media"])
                    treatment_binding = {**treatment_binding, "minimumLibraryItems": count,
                        "templates": [{"slug": "page-photo-hold", "mediaCount": count}]}
        except ValueError:
            treatment_binding = None
    else:
        treatment_binding = None
    return [
        _ingredient(
            "image-library", kind, required=True, status=library_status,
            binding=library_option if library_status == "bound" else None,
            options=[library_option] if library_option is not None else [],
        ),
        _ingredient(
            "slideshow-treatment", "slideshow_treatment", required=True,
            status="bound" if treatment_binding is not None else "missing",
            binding=treatment_binding,
        ),
    ]


def _format_entry(
    contract: FormatContract,
    profile: MaterialProfile,
    catalog: dict[str, Any],
    model_options: list[dict[str, Any]],
    page_id: str,
    shipstream_library: SourceDnaLibrary | None = None,
    shipstream_status: str | None = None,
    shipstream_projection: ShipStreamSourceProjection | None = None,
    master_pages: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if profile.family == "generated":
        if contract.format_slug == "pov-seasonal":
            catalog, _ = load_prompt_catalog(contract.format_slug)
            # The selected H3 portrait preset defines this route's provider settings.
            model_options = [dict(option, controls={}) for option in _model_options(catalog)]
        elif contract.format_slug == TRUCK_SCENIC_FORMAT:
            # truck-scenic reads its own catalog on top of the shared one, so
            # only this format is offered its opt-in local engine.
            catalog, _ = load_prompt_catalog(contract.format_slug)
            model_options = _model_options(catalog)
        ingredients = _generated_ingredients(contract.format_slug, catalog, model_options)
    elif profile.family == "sourced":
        ingredients = _sourced_ingredients(
            contract.format_slug, profile, page_id, shipstream_library,
            shipstream_status, shipstream_projection,
        )
    else:
        # A catalog contains every registered format, but the page can select
        # only formats matching its Master Pages niche and engine. Querying the
        # live Syzygy library for every unrelated slideshow format made one
        # stalled slideshow service consume the whole Dossier request budget
        # for every page in the fleet.
        current_slideshow_page = (
            master_pages
            if isinstance(master_pages, dict)
            and format_page_admits(contract.format_slug, contract.content_niche, master_pages)
            and contract.content_engine == master_pages.get("contentEngine")
            else None
        )
        ingredients = _slideshow_ingredients(profile, current_slideshow_page)
    if contract.format_slug == "lyric-video":
        from services.control_plane_lyric_video import lyric_ingredient
        ingredients.append(lyric_ingredient(page_id=page_id, master_pages=master_pages))
    if is_pool_supplied(page_id):
        # The Worker's vault pool supplies finished clips for this page, so a
        # Lab image library and slideshow treatment must not block Save & apply.
        # Lyric-video still needs a bound timing set to produce a valid selection.
        for ingredient in ingredients:
            if (
                ingredient["ingredientId"] == "master-source-video"
                and ingredient["status"] == "missing"
                and ingredient.get("binding") is None
                and not ingredient.get("options")
            ):
                # A listed page whose finished clips are rendered OUTSIDE the
                # Lab (Good Boy Drop Line POV) has no master at all. The pool
                # supplies the clips, so the missing master must not block
                # Save & apply. Only a master with no library and no option is
                # covered: a listed page that has masters keeps its binding.
                ingredient["required"] = False
                ingredient["status"] = "pool_supplied"
                continue
            if ingredient["ingredientId"] not in POOL_SUPPLIED_INGREDIENT_IDS:
                continue
            if (
                contract.format_slug == "lyric-video"
                and ingredient["ingredientId"] == "lyric-timing"
                and ingredient.get("binding") is None
            ):
                continue
            ingredient["required"] = False
            ingredient["status"] = "pool_supplied"
        # Look-only grade dials for the pool pages (F-LAB-POOL-LOOK-DIALS-1103):
        # the Worker's pool cutter (pixel89) applies the saved grade, so the
        # channels are exactly the shared render_treatment filters with their
        # advertised ranges and identity defaults — never an auto-darkened
        # clip. clipSpeed and clipCrop are advertised but pinned to the identity
        # (the same key shapes the full capability uses, with min == max ==
        # default), so the Worker Dossier does not draw speed/framing/crop dials
        # the Lab never applies on pool pages.
        if contract.format_slug in POOL_LOOK_TREATMENT_FORMATS:
            capability = render_treatment_capability()
            ingredients.append(_ingredient(
                "clip-treatment", "render_treatment", required=False,
                status="bound",
                binding={
                    "filters": capability["filters"],
                    "clipSpeed": {
                        **capability["clipSpeed"],
                        "minimum": 1.0, "maximum": 1.0, "default": 1.0,
                    },
                    "clipCrop": {
                        "zoom": {
                            **capability["clipCrop"]["zoom"],
                            "minimum": 1.0, "maximum": 1.0, "default": 1.0,
                        },
                        "focusX": {
                            **capability["clipCrop"]["focusX"],
                            "minimum": 0.5, "maximum": 0.5, "default": 0.5,
                        },
                        "focusY": {
                            **capability["clipCrop"]["focusY"],
                            "minimum": 0.5, "maximum": 0.5, "default": 0.5,
                        },
                    },
                },
            ))
    ingredients.extend([
        _ingredient("caption-bank", "caption_bank", required=True, status="page_binding_required"),
        _ingredient("sound-collection", "sound_collection", required=True, status="page_binding_required"),
    ])
    blockers = list(contract.definition_gaps)
    blockers.extend(
        f'{ingredient["ingredientId"]}:{ingredient["status"]}'
        for ingredient in ingredients
        if ingredient["required"] and ingredient["status"] in {
            "missing", "selection_required", "unavailable", "invalid",
        }
    )
    return {
        "formatId": contract.format_slug,
        "recipeId": f"{contract.format_slug}:master",
        "contentNiche": contract.content_niche,
        "contentEngine": contract.content_engine,
        "materialSource": contract.material_source,
        "definitionStatus": contract.definition_status,
        "executionStatus": profile.execution_status,
        "formatContractVersion": profile.format_contract_version,
        "executor": None if profile.executor_id is None else {
            "kind": profile.executor_kind,
            "id": profile.executor_id,
            "version": profile.executor_version,
            "maxQuantity": profile.max_quantity,
        },
        "ingredients": ingredients,
        "review": {
            "authority": contract.review_authority,
            "gates": list(contract.review_gates),
        },
        "blockers": sorted(set(blockers)),
    }


def build_dossier_ingredient_catalog(
    page_id: str,
    master_pages: dict[str, Any],
    master_pages_hash: str,
) -> dict[str, Any]:
    intent = exact_intent(
        master_pages,
        master_pages_hash,
        expected_page_id=page_id,
    )
    if intent is None:
        raise ValueError("Master Pages intent is invalid")
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    prompt_catalog, _ = load_prompt_catalog()
    model_options = _model_options(prompt_catalog)
    shipstream_library = None
    shipstream_projection = None
    shipstream_status = None
    current_source_formats = [
        format_slug
        for format_slug, contract in contracts.items()
        if format_page_admits(format_slug, contract.content_niche, intent)
        and contract.content_engine == intent["contentEngine"]
    ]
    expected_source_format = (
        current_source_formats[0] if len(current_source_formats) == 1 else None
    )
    if engine_family(intent["contentEngine"]) == "sourced":
        try:
            shipstream_projection = load_shipstream_source_projection(
                intent, page_id=page_id, expected_format=expected_source_format,
            )
            shipstream_library = shipstream_projection.source_library
        except ShipStreamSourceMissing:
            shipstream_status = "missing"
        except ShipStreamSourceUnavailable:
            shipstream_status = "unavailable"
        except ShipStreamSourceError:
            shipstream_status = "invalid"
    formats = [
        _format_entry(
            contracts[format_slug], profiles[format_slug], prompt_catalog,
            model_options, page_id, shipstream_library,
            shipstream_status if format_slug == expected_source_format else None,
            shipstream_projection, intent,
        )
        for format_slug in sorted(contracts)
    ]
    current_format_candidates = [
        entry["formatId"]
        for entry in formats
        if format_page_admits(entry["formatId"], entry["contentNiche"], intent)
        and entry["contentEngine"] == intent["contentEngine"]
    ]
    for entry in formats:
        entry["productionSelections"] = _production_selections(entry)
    catalog_canonical = json.dumps(
        {"schema": SCHEMA, "formats": formats},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return {
        "schema": SCHEMA,
        "pageId": page_id,
        "masterPages": intent,
        "masterPagesHash": master_pages_hash,
        # This versions the complete editor snapshot only. Executable recipes
        # bind a productionSelections[].catalogVersion instead.
        "catalogVersion": dossier_catalog_version(catalog_canonical),
        "currentFormatCandidates": current_format_candidates,
        "formats": formats,
    }


def selected_dossier_catalog_version(
    page_id: str,
    master_pages: dict[str, Any],
    master_pages_hash: str,
    format_id: str,
    production: dict[str, Any],
    *,
    shipstream_library: SourceDnaLibrary | None = None,
    load_shipstream: bool = True,
) -> str | None:
    """Resolve the exact selected authority without building every format."""
    intent = exact_intent(
        master_pages, master_pages_hash, expected_page_id=page_id,
    )
    if intent is None:
        return None
    contracts, _ = load_format_contracts()
    profiles, _ = load_engine_registry()
    contract = contracts.get(format_id)
    profile = profiles.get(format_id)
    if (
        contract is None
        or profile is None
        or not format_page_admits(format_id, contract.content_niche, intent)
        or contract.content_engine != intent["contentEngine"]
    ):
        return None
    prompt_catalog, _ = load_prompt_catalog()
    if engine_family(intent["contentEngine"]) == "sourced" and load_shipstream:
        try:
            shipstream_library = load_shipstream_source_dna_library(
                intent, page_id=page_id, expected_format=format_id,
            )
        except ShipStreamSourceError:
            return None
    entry = _format_entry(
        contract, profile, prompt_catalog, _model_options(prompt_catalog), page_id,
        shipstream_library, master_pages=intent,
    )
    return _selection_catalog_version(entry, production)


def catalog_selection_version(
    catalog: dict[str, Any],
    format_id: str,
    production: dict[str, Any],
) -> str | None:
    """Read the exact precomputed selection version from an editor catalog."""
    identity_fields = (
        "providerId", "modelId", "promptModuleId", "referenceSetId", "sourceLibraryId",
    )
    if format_id == "lyric-video":
        identity_fields += ("controls",)
    entry = next((
        item for item in catalog.get("formats", []) if item.get("formatId") == format_id
    ), None)
    if entry is None:
        return None
    selection = next((
        item for item in entry.get("productionSelections", [])
        if all(item.get(field) == production.get(field) for field in identity_fields)
    ), None)
    return selection.get("catalogVersion") if isinstance(selection, dict) else None


def canonical_catalog_bytes(
    page_id: str,
    master_pages: dict[str, Any],
    master_pages_hash: str,
) -> bytes:
    """Stable bytes used by tests and future ETag generation."""
    return json.dumps(
        build_dossier_ingredient_catalog(page_id, master_pages, master_pages_hash),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
