"""Immutable dossier recipe publications accepted from ShipStream.

Registration is not execution. Publications remain absent from the capability
catalog until a new-media executor can consume the exact typed treatment.
Every accepted publication is page-scoped and its recipe bytes are immutable.
A later Dossier lock of byte-identical recipe bytes may advance the stored
dossier revision and idempotency key; the superseded pair is kept as history.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import threading
import time
from copy import deepcopy
from pathlib import Path
from threading import Lock
from typing import Any

from fastapi import APIRouter, Header, HTTPException

from services.content_engine_registry import engine_family
from services.json_store import lock_for
from services.roster import ROSTER_PATH
from services.master_pages_contract import exact_intent, intent_hash
from services.dossier_ingredients import (
    POOL_LOOK_TREATMENT_FORMATS,
    POOL_SUPPLIED_INGREDIENT_IDS,
    build_dossier_ingredient_catalog,
    catalog_selection_version,
    is_pinned_legacy_catalog_version,
)
from services.pool_supplied_pages import is_pool_supplied
from services.caption_discipline import validate_caption_discipline
from services.control_plane_generation import FILTER_RANGES, SUPPORTED_FILTERS
from services.source_controls import source_start_ms
from services.page_frame import frame_fit


LANE = "content-bucket-control-plane"
REQUEST_SCHEMA = "content-lab.recipe-publication.v1"
RESPONSE_SCHEMA = "content-lab.response.v1"
BODY_FIELDS = {
    "schema", "pageId", "lane", "recipeId", "engine", "recipeVersion",
    "dossierRevision", "recipeSpecHash", "recipeSpecCanonical",
}
SPEC_FIELDS_V2 = {"schema", "masterPages", "masterPagesHash", "renderTreatment", "demand"}
SPEC_FIELDS_V3 = SPEC_FIELDS_V2 | {"production"}
SPEC_FIELDS_V4 = SPEC_FIELDS_V3 | {"captionDiscipline"}
PRODUCTION_FIELDS = {
    "catalogVersion", "providerId", "modelId", "promptModuleId",
    "referenceSetId", "sourceLibraryId", "variationValues", "controls",
}
RENDER_REQUIRED_FIELDS = {"stylePreset", "filters", "captionStyle"}
# frame is the page picture frame (the band the picture occupies on the
# 1080x1920 canvas); frameFit (fill | fit) is legal only with a non-9:16 frame.
RENDER_OPTIONAL_FIELDS = {"clipSpeed", "clipCrop", "frame", "frameFit"}
CLIP_CROP_FIELDS = {"zoom", "focusX", "focusY"}
DEMAND_FIELDS = {"formatMix"}
TOKEN_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-"
)
MAX_SPEC_BYTES = 131_072
# Which Dossier lock registered a tuple; may advance while the bytes stay fixed.
REGISTRATION_FIELDS = frozenset({"dossierRevision", "idempotencyKey"})
PRIOR_REGISTRATIONS_FIELD = "priorRegistrations"
MAX_PRIOR_REGISTRATIONS = 64

logger = logging.getLogger(__name__)
router = APIRouter()

_recipe_cache_lock = Lock()
_recipe_cache: dict[Path, tuple[tuple[int, ...], dict[str, Any]]] = {}


def _file_signature(stat: os.stat_result) -> tuple[int, ...]:
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def _registered_records() -> tuple[dict[str, Any], ...]:
    """Reuse unchanged publication bytes, never an old directory snapshot.

    Capability polls used to reread every page's publications twice, filling
    the API thread pool. Stat each current file and read only changed bytes.
    The lock coalesces concurrent cold scans; callers copy only matching rows.
    """
    with _recipe_cache_lock:
        current = {}
        for path in sorted(_root().glob("*.json")):
            try:
                signature = _file_signature(path.stat())
                cached = _recipe_cache.get(path)
                if cached is None or cached[0] != signature:
                    with path.open("r", encoding="utf-8") as handle:
                        before = _file_signature(os.fstat(handle.fileno()))
                        record = json.load(handle)
                        after = _file_signature(os.fstat(handle.fileno()))
                    # Publication creation writes its new inode in place. A
                    # concurrent write must not become a reusable snapshot.
                    if before != after or not isinstance(record, dict):
                        continue
                    cached = (after, record)
                current[path] = cached
            except (OSError, ValueError):
                continue
        _recipe_cache.clear()
        _recipe_cache.update(current)
        return tuple(record for _, record in current.values())


def _root() -> Path:
    configured = os.environ.get("CONTENT_LAB_RECIPE_ROOT", "").strip()
    root = Path(configured) if configured else ROSTER_PATH.parent / "control_plane_recipes"
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def require_control_plane_bearer(authorization: str | None) -> None:
    expected = os.environ.get("CONTROL_PLANE_TOKEN", "")
    if not expected:
        raise HTTPException(503, "Content Lab control-plane credential is not configured")
    prefix = "Bearer "
    if not authorization or not authorization.startswith(prefix):
        raise HTTPException(401, "invalid control-plane credential")
    supplied = authorization[len(prefix):]
    if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(401, "invalid control-plane credential")


def _token(value: Any, name: str, maximum: int = 200) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > maximum
        or any(char not in TOKEN_CHARS for char in value)
    ):
        raise HTTPException(400, f"{name} must be a safe bounded token")
    return value


def _hash(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _record_path(root: Path, body: dict[str, Any]) -> Path:
    identity = json.dumps(
        [body["pageId"], body["recipeId"], body["engine"], body["recipeVersion"]],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return root / f"{hashlib.sha256(identity.encode('utf-8')).hexdigest()}.json"


def _validate_spec(
    canonical: str,
    *,
    page_id: str,
    recipe_id: str,
    recipe_version: str,
    dossier_revision: str,
    recipe_spec_hash: str,
) -> dict[str, Any]:
    if not isinstance(canonical, str) or len(canonical.encode("utf-8")) > MAX_SPEC_BYTES:
        raise HTTPException(400, "recipeSpecCanonical is invalid or too large")
    try:
        spec = json.loads(canonical)
    except (TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(400, "recipeSpecCanonical is not valid JSON") from exc
    schema = spec.get("schema") if isinstance(spec, dict) else None
    expected_fields = {
        "dossier.recipe-spec.v2": SPEC_FIELDS_V2,
        "dossier.recipe-spec.v3": SPEC_FIELDS_V3,
        "dossier.recipe-spec.v4": SPEC_FIELDS_V4,
    }.get(schema)
    if not isinstance(spec, dict) or set(spec) != expected_fields or schema not in {
        "dossier.recipe-spec.v2", "dossier.recipe-spec.v3", "dossier.recipe-spec.v4",
    }:
        raise HTTPException(400, "recipe spec schema mismatch")
    master_pages = exact_intent(
        spec.get("masterPages"), spec.get("masterPagesHash"),
        expected_page_id=str(spec.get("masterPages", {}).get("pageId") or ""),
    )
    if master_pages is None:
        raise HTTPException(400, "recipe spec Master Pages intent is invalid")
    render = spec.get("renderTreatment")
    demand = spec.get("demand")
    if (
        not isinstance(render, dict)
        or not RENDER_REQUIRED_FIELDS <= set(render)
        or set(render) - RENDER_REQUIRED_FIELDS - RENDER_OPTIONAL_FIELDS
    ):
        raise HTTPException(400, "render treatment schema mismatch")
    if not isinstance(demand, dict) or set(demand) != DEMAND_FIELDS:
        raise HTTPException(400, "recipe demand schema mismatch")
    if not isinstance(render.get("filters"), dict) or not isinstance(render.get("captionStyle"), dict):
        raise HTTPException(400, "render treatment objects are required")
    # The strict recipe decoder (services.control_plane_generation) already
    # refuses an out-of-range or unknown grade channel at execution time; the
    # publish door must agree, or a draft the Dossier saved (e.g. brightness
    # 0.7 from the new pool-page Look dials) registers fine and then can never
    # execute. Same source of truth: SUPPORTED_FILTERS / FILTER_RANGES.
    for name, value in render["filters"].items():
        if name not in SUPPORTED_FILTERS:
            raise HTTPException(400, f"render treatment filter {name} is not advertised")
        if value is None:
            # The strict decoder treats an explicit null as unset/neutral.
            continue
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise HTTPException(400, f"render treatment filter {name} must be a finite number")
        lower, upper = FILTER_RANGES[name]
        if not lower <= float(value) <= upper:
            raise HTTPException(
                400, f"render treatment filter {name} must be from {lower} through {upper}",
            )
    if not isinstance(demand.get("formatMix"), dict):
        raise HTTPException(400, "formatMix must be an object")
    preset = render.get("stylePreset")
    if preset is not None and (not isinstance(preset, str) or not preset.strip()):
        raise HTTPException(400, "stylePreset must be a non-empty string or null")
    try:
        frame_fit(render)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    clip_speed = render.get("clipSpeed", 1.0)
    if (
        isinstance(clip_speed, bool)
        or not isinstance(clip_speed, (int, float))
        or not math.isfinite(float(clip_speed))
        or not 0.5 <= float(clip_speed) <= 2.0
    ):
        raise HTTPException(400, "clipSpeed must be a finite number from 0.5 through 2.0")
    clip_crop = render.get("clipCrop")
    if clip_crop is not None:
        if not isinstance(clip_crop, dict) or set(clip_crop) != CLIP_CROP_FIELDS:
            raise HTTPException(400, "clipCrop schema mismatch")
        zoom = clip_crop.get("zoom")
        focus_x = clip_crop.get("focusX")
        focus_y = clip_crop.get("focusY")
        if (
            isinstance(zoom, bool)
            or not isinstance(zoom, (int, float))
            or not math.isfinite(float(zoom))
            or not 1.0 <= float(zoom) <= 3.0
            or isinstance(focus_x, bool)
            or not isinstance(focus_x, (int, float))
            or not math.isfinite(float(focus_x))
            or not 0.0 <= float(focus_x) <= 1.0
            or isinstance(focus_y, bool)
            or not isinstance(focus_y, (int, float))
            or not math.isfinite(float(focus_y))
            or not 0.0 <= float(focus_y) <= 1.0
        ):
            raise HTTPException(
                400,
                "clipCrop must use 1-3x zoom and normalized 0-1 focal points",
            )
    if is_pool_supplied(page_id):
        # Pool pages never apply speed or framing (the Worker posts finished
        # clips); the Look-only render_treatment advertises both controls pinned
        # to the identity, so a Dossier that still posts a non-identity value
        # must be refused here rather than registered and never executed.
        look_format = _single_pool_look_format(demand["formatMix"])
        if look_format is not None and (
            float(clip_speed) != 1.0
            or (
                clip_crop is not None
                and (
                    float(clip_crop["zoom"]) != 1.0
                    or float(clip_crop["focusX"]) != 0.5
                    or float(clip_crop["focusY"]) != 0.5
                )
            )
        ):
            raise HTTPException(400, "speed and framing are not used on pool pages")
    if any(key.lower() in {"prompt", "instruction", "instructions", "message", "messages"}
           for key in _walk_keys(spec)):
        raise HTTPException(400, "free-form instruction fields are not accepted")
    if schema in {"dossier.recipe-spec.v3", "dossier.recipe-spec.v4"}:
        _validate_production_selection(
            spec,
            page_id=page_id,
            recipe_id=recipe_id,
            recipe_version=recipe_version,
            dossier_revision=dossier_revision,
            recipe_spec_hash=recipe_spec_hash,
        )
    if schema == "dossier.recipe-spec.v4":
        try:
            validate_caption_discipline(
                spec.get("captionDiscipline"), page_id=page_id, format_mix=demand["formatMix"],
            )
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
    return spec


def _ingredient(format_entry: dict[str, Any], ingredient_id: str) -> dict[str, Any] | None:
    return next((entry for entry in format_entry.get("ingredients", [])
                 if entry.get("ingredientId") == ingredient_id), None)


def _single_format(spec: dict[str, Any]) -> str:
    selected = [(key, value) for key, value in spec["demand"]["formatMix"].items()
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0]
    if len(selected) != 1 or float(selected[0][1]) != 1.0:
        raise HTTPException(409, "recipe must select one Content Lab format at weight 1")
    return selected[0][0]


def _single_pool_look_format(format_mix: dict[str, Any]) -> str | None:
    """The selected format slug when it is one weight-1 pool-page Look format."""
    selected = [
        key for key, value in format_mix.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
    ]
    if len(selected) != 1 or float(format_mix[selected[0]]) != 1.0:
        return None
    return selected[0] if selected[0] in POOL_LOOK_TREATMENT_FORMATS else None


def _valid_control_value(value: Any, control: dict[str, Any]) -> bool:
    kind = control.get("type")
    if kind == "toggle":
        return isinstance(value, bool)
    if kind == "select":
        return value in control.get("options", [])
    if kind == "range":
        valid = (
            not isinstance(value, bool)
            and isinstance(value, (int, float))
            and (not isinstance(value, float) or math.isfinite(value))
            and control.get("min") <= value <= control.get("max")
        )
        step = control.get("step")
        if not valid or step is None:
            return valid
        return (
            not isinstance(step, bool)
            and isinstance(step, (int, float))
            and float(step) > 0
            and abs(
                (float(value) - float(control["min"])) / float(step)
                - round((float(value) - float(control["min"])) / float(step))
            ) < 1e-9
        )
    return False


def _valid_source_start_control(value: Any, intent: dict[str, Any]) -> bool:
    """Validate the reserved page-specific upstream source floor.

    This control deliberately stays outside the shared executor catalog: adding
    it there would change the catalog hash and invalidate every already-locked
    sourced-video publication. It is accepted only for sourced-video pages and
    only as a bounded whole-second timestamp.
    """
    return (
        engine_family(intent.get("contentEngine")) == "sourced"
        and source_start_ms(value) is not None
    )


def _validate_production_selection(
    spec: dict[str, Any],
    *,
    page_id: str,
    recipe_id: str,
    recipe_version: str,
    dossier_revision: str,
    recipe_spec_hash: str,
) -> None:
    production = spec.get("production")
    if not isinstance(production, dict) or set(production) - PRODUCTION_FIELDS:
        raise HTTPException(400, "production selection schema mismatch")
    intent = spec["masterPages"]
    catalog = build_dossier_ingredient_catalog(
        intent["pageId"], intent, spec["masterPagesHash"],
    )
    format_id = _single_format(spec)
    if format_id not in catalog["currentFormatCandidates"]:
        raise HTTPException(409, "selected format does not match Master Pages intent")
    supplied_catalog_version = production.get("catalogVersion")
    if not isinstance(supplied_catalog_version, str):
        raise HTTPException(400, "production catalogVersion must be a string")
    if (
        not is_pinned_legacy_catalog_version(
            supplied_catalog_version,
            page_id=page_id,
            recipe_id=recipe_id,
            recipe_version=recipe_version,
            dossier_revision=dossier_revision,
            recipe_spec_hash=recipe_spec_hash,
        )
        and supplied_catalog_version
        != catalog_selection_version(catalog, format_id, production)
    ):
        raise HTTPException(409, "production selection uses a stale Content Lab catalog")
    format_entry = next((entry for entry in catalog["formats"]
                         if entry["formatId"] == format_id), None)
    if format_entry is None:
        raise HTTPException(409, "selected format is absent from Content Lab")

    model = _ingredient(format_entry, "visual-model")
    provider_id = production.get("providerId")
    model_id = production.get("modelId")
    if (provider_id is None) != (model_id is None):
        raise HTTPException(409, "providerId and modelId must be selected together")
    selected_model = None
    if provider_id is not None:
        selected_model = next((option for option in (model or {}).get("options", [])
                               if option.get("providerId") == provider_id
                               and option.get("modelId") == model_id), None)
        if selected_model is None:
            raise HTTPException(409, "selected model is not advertised by Content Lab")

    prompt_id = production.get("promptModuleId")
    prompt = _ingredient(format_entry, "prompt-module")
    if prompt_id is not None and prompt_id != (prompt or {}).get("binding", {}).get("familyId"):
        raise HTTPException(409, "selected prompt module is not bound to the format")
    reference_id = production.get("referenceSetId")
    reference = _ingredient(format_entry, "reference-media")
    if reference_id is not None and reference_id != (reference or {}).get("binding", {}).get("referenceSetId"):
        raise HTTPException(409, "selected reference set is not bound to the format")
    source_id = production.get("sourceLibraryId")
    source = _ingredient(format_entry, "master-source-video")
    image_library = _ingredient(format_entry, "image-library")
    source_options = [
        *(source or {}).get("options", []),
        *(image_library or {}).get("options", []),
    ]
    if source_id is not None and not any(option.get("libraryId") == source_id
                                         for option in source_options):
        raise HTTPException(409, "selected source library is not registered as master source DNA")
    required_source = next(
        (entry for entry in (source, image_library)
         if entry is not None and entry.get("required") is True),
        None,
    )
    if required_source is not None and source_id is None:
        # Pool-supplied pages post finished clips from the Worker's vault pool,
        # so their Lab image library (and its treatment/timing) is never a
        # required source. This list check is defence in depth: the dossier
        # catalog already emits those ingredients as required=False /
        # pool_supplied, so required_source is normally None here. An explicit
        # sourceLibraryId still has to match an advertised option above.
        if not (
            is_pool_supplied(page_id)
            and required_source.get("ingredientId") in POOL_SUPPLIED_INGREDIENT_IDS
        ):
            raise HTTPException(409, "sourceLibraryId is required for sourced master DNA")

    variations = production.get("variationValues", {})
    groups = (prompt or {}).get("binding", {}).get("variationGroups", {})
    if not isinstance(variations, dict) or any(
        not isinstance(value, str) or value not in groups.get(key, [])
        for key, value in variations.items()
    ):
        raise HTTPException(409, "prompt variation selection is not advertised by Content Lab")
    controls = production.get("controls", {})
    if not isinstance(controls, dict):
        raise HTTPException(400, "production controls must be an object")
    advertised = dict((selected_model or {}).get("controls", {}))
    treatment = _ingredient(format_entry, "clip-treatment")
    treatment_controls = (treatment or {}).get("binding", {}).get("controls", {})
    if isinstance(treatment_controls, dict):
        advertised.update(treatment_controls)
    # Closed lyric-timing selection: the timed-lyrics ingredient advertises its
    # own selectionControl (lyricTimingSetId) whose legal values are exactly the
    # registered timing option ids. The
    # catalog version builder already accepts this control; registration must
    # too, or the timed lyric recipe cannot be registered at all.
    lyric_timing = _ingredient(format_entry, "lyric-timing")
    if isinstance(lyric_timing, dict) and lyric_timing.get("selectionControl"):
        advertised[lyric_timing["selectionControl"]] = {
            "type": "select",
            "options": [
                option.get("id")
                for option in (lyric_timing.get("options") or [])
                if isinstance(option, dict) and option.get("id")
            ],
        }
    advanced = advertised.get("_advanced", {}) if isinstance(advertised, dict) else {}
    for key, value in controls.items():
        if key == "sourceStartMs" and _valid_source_start_control(value, intent):
            continue
        control = advertised.get(key) if isinstance(advertised, dict) else None
        if control is None and isinstance(advanced, dict):
            control = advanced.get(key)
        if not isinstance(control, dict) or not _valid_control_value(value, control):
            raise HTTPException(409, f"production control {key} is not advertised or valid")


def register_recipe(
    body: dict[str, Any], *, lane: str, page_id: str, idempotency_key: str,
) -> dict[str, Any]:
    if not isinstance(body, dict) or set(body) != BODY_FIELDS:
        raise HTTPException(400, "recipe publication fields do not match the contract")
    if body["schema"] != REQUEST_SCHEMA or body["lane"] != LANE or lane != LANE:
        raise HTTPException(400, "recipe publication lane or schema mismatch")
    if body["pageId"] != page_id:
        raise HTTPException(400, "page header does not match body")
    for field in ("pageId", "recipeId", "engine", "recipeVersion", "dossierRevision"):
        _token(body[field], field)
    _token(idempotency_key, "Idempotency-Key")

    canonical = body["recipeSpecCanonical"]
    spec = _validate_spec(
        canonical,
        page_id=body["pageId"],
        recipe_id=body["recipeId"],
        recipe_version=body["recipeVersion"],
        dossier_revision=body["dossierRevision"],
        recipe_spec_hash=body["recipeSpecHash"],
    )
    master_pages = spec["masterPages"]
    if master_pages["pageId"] != body["pageId"] or master_pages["contentEngine"] != body["engine"]:
        raise HTTPException(409, "recipe publication does not match Master Pages identity and engine")
    if _hash(canonical) != body["recipeSpecHash"]:
        raise HTTPException(409, "recipeSpecHash does not bind the supplied canonical bytes")

    record = {**body, "idempotencyKey": idempotency_key, "status": "registered"}
    path = _record_path(_root(), body)
    with lock_for(path):
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise HTTPException(
                    503, "existing recipe publication record is unreadable",
                ) from exc
            if not _same_recipe_bytes(existing, record):
                raise HTTPException(409, "recipe tuple is already registered with different bytes")
            registration = _registration_of(record)
            prior = existing.get(PRIOR_REGISTRATIONS_FIELD, [])
            if registration != _registration_of(existing) and registration not in prior:
                # A content-neutral dossier relock: identical recipe bytes under
                # a new dossier revision/key. Advance the registration and keep
                # the superseded one; replays of any known registration are
                # answered below without rewriting (or rewinding) the record.
                _replace_record(path, {
                    **record,
                    PRIOR_REGISTRATIONS_FIELD: [
                        *prior, _registration_of(existing),
                    ][-MAX_PRIOR_REGISTRATIONS:],
                })
        else:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(_encode_record(record))
                handle.flush()
                os.fsync(handle.fileno())
    return _registration_response(record)


def _encode_record(record: dict[str, Any]) -> bytes:
    return json.dumps(
        record, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")


def _registration_of(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "dossierRevision": record.get("dossierRevision"),
        "idempotencyKey": record.get("idempotencyKey"),
    }


def _same_recipe_bytes(existing: Any, record: dict[str, Any]) -> bool:
    """True when a stored tuple holds exactly the recipe being registered.

    The dossier revision and idempotency key say which Dossier lock asked for
    the recipe; they are not recipe bytes. Everything else, including the
    canonical spec and its hash, must be byte-identical. Unknown stored fields
    fail closed.
    """
    if not isinstance(existing, dict):
        return False
    prior = existing.get(PRIOR_REGISTRATIONS_FIELD, [])
    if not isinstance(prior, list) or set(existing) - {PRIOR_REGISTRATIONS_FIELD} != set(record):
        return False
    return all(
        existing[field] == value
        for field, value in record.items()
        if field not in REGISTRATION_FIELDS
    )


def _replace_record(path: Path, record: dict[str, Any]) -> None:
    """Atomically replace one publication, keeping fresh-record mode and bytes."""
    temporary = path.with_name(
        f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    try:
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600,
        )
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(_encode_record(record))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _walk_keys(value: Any):
    if isinstance(value, dict):
        for key, child in value.items():
            yield str(key)
            yield from _walk_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_keys(child)


def _registration_response(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": RESPONSE_SCHEMA,
        "recipeId": record["recipeId"],
        "engine": record["engine"],
        "recipeVersion": record["recipeVersion"],
        "dossierRevision": record["dossierRevision"],
        "recipeSpecHash": record["recipeSpecHash"],
        "status": "registered",
    }


def load_registered_recipe(
    page_id: str, recipe_id: str, engine: str, recipe_version: str,
) -> dict[str, Any] | None:
    identity = {
        "pageId": page_id,
        "recipeId": recipe_id,
        "engine": engine,
        "recipeVersion": recipe_version,
    }
    path = _record_path(_root(), identity)
    if not path.exists():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    expected = {
        "pageId": page_id,
        "recipeId": recipe_id,
        "engine": engine,
        "recipeVersion": recipe_version,
    }
    if record.get("status") != "registered" or any(record.get(key) != value for key, value in expected.items()):
        return None
    return record


def publication_matches_master_pages(
    publication: dict[str, Any],
    master_pages: dict[str, Any],
    master_pages_hash: str,
) -> bool:
    """Verify one publication against current intent, allowing only an ID rebind.

    The control plane historically minted operational page ids before the
    Master Pages projection had stable canonical ids.  The immutable Notion
    identity and every ontology field remain authoritative; only ``pageId``
    may differ.  This keeps old, reviewed recipe publications usable after an
    identity migration without allowing a changed page to inherit stale
    creative authority.
    """
    target = exact_intent(
        master_pages, master_pages_hash,
        expected_page_id=str(master_pages.get("pageId") or ""),
    )
    if target is None:
        return False
    try:
        spec = json.loads(publication["recipeSpecCanonical"])
    except (KeyError, TypeError, json.JSONDecodeError):
        return False
    if not isinstance(spec, dict):
        return False
    stored_value = spec.get("masterPages")
    stored_hash = spec.get("masterPagesHash")
    stored_page_id = str((stored_value or {}).get("pageId") or "")
    stored = exact_intent(
        stored_value, stored_hash, expected_page_id=stored_page_id,
    )
    if stored is None or publication.get("pageId") != stored_page_id:
        return False
    if stored == target and stored_hash == master_pages_hash:
        return True
    if (
        stored_page_id == target["pageId"]
        or stored.get("source") != "notion"
        or target.get("source") != "notion"
        or not stored.get("notionPageId")
    ):
        return False
    rebound = {**stored, "pageId": target["pageId"]}
    return rebound == target and intent_hash(target) == master_pages_hash


def load_registered_recipe_binding(
    page_id: str,
    recipe_id: str,
    engine: str,
    recipe_version: str,
    master_pages: dict[str, Any],
    master_pages_hash: str,
) -> tuple[str, dict[str, Any]] | None:
    """Resolve one exact or Notion-identity-bound publication.

    Ambiguous aliases fail closed.  Exact page-scoped publications always win
    when they still match the current Master Pages intent.
    """
    exact = load_registered_recipe(page_id, recipe_id, engine, recipe_version)
    if exact is not None and publication_matches_master_pages(
        exact, master_pages, master_pages_hash,
    ):
        return page_id, exact

    matches: list[tuple[str, dict[str, Any]]] = []
    for record in _registered_records():
        publication_page_id = str(record.get("pageId") or "")
        if (
            publication_page_id == page_id
            or record.get("status") != "registered"
            or record.get("recipeId") != recipe_id
            or record.get("engine") != engine
            or record.get("recipeVersion") != recipe_version
            or not publication_matches_master_pages(
                record, master_pages, master_pages_hash,
            )
        ):
            continue
        matches.append((publication_page_id, deepcopy(record)))
    return matches[0] if len(matches) == 1 else None


def list_registered_recipe_bindings(
    page_id: str,
    master_pages: dict[str, Any],
    master_pages_hash: str,
) -> list[tuple[str, dict[str, Any]]]:
    """List current exact/aliased publications, preferring exact tuples."""
    candidates: dict[tuple[str, str, str], list[tuple[str, dict[str, Any]]]] = {}
    for record in _registered_records():
        if (
            record.get("status") != "registered"
            or not publication_matches_master_pages(
                record, master_pages, master_pages_hash,
            )
        ):
            continue
        key = (
            str(record.get("recipeId") or ""),
            str(record.get("engine") or ""),
            str(record.get("recipeVersion") or ""),
        )
        candidates.setdefault(key, []).append((str(record.get("pageId") or ""), record))

    resolved: list[tuple[str, dict[str, Any]]] = []
    for key in sorted(candidates):
        rows = candidates[key]
        exact = [row for row in rows if row[0] == page_id]
        if len(exact) == 1:
            resolved.append(deepcopy(exact[0]))
        elif len(rows) == 1:
            resolved.append(deepcopy(rows[0]))
    return resolved


# A copy or restore rewrites many records within minutes, and their file times then say nothing about publish order.
_RECIPE_ORDER_GAP_NS = 10 * 60 * 10**9
_recipe_order_warned: set[tuple[str, str]] = set()


def newest_registered_source_library(page_id: str, format_slug: str) -> str | None:
    """The source library named by this page's newest registered recipe.

    The Worker registers a recipe here each time it publishes one, and a relock
    rewrites the record. No field in a record gives that order (dossierRevision
    goes down as well as up), so the file time is the only sign of it. None, so
    the caller changes nothing, when the page has no recipe for the format, the
    newest names no library, or the order cannot be trusted: the records cannot
    all be read, a time is missing or in the future, two records share the
    newest time, or a record naming another library was written within
    ``_RECIPE_ORDER_GAP_NS`` of the newest. Records that close together which
    name the same library need no order. An untrusted order is logged once per
    page and format until it can be trusted again.
    """
    reason = None
    rows: list[tuple[int, dict[str, Any]]] = []
    try:
        _registered_records()  # refresh the cache; each signature carries the file's mtime
        root = _root()
        # Not glob: it hides a directory that cannot be listed and looks empty.
        present = {root / name for name in os.listdir(root) if name.endswith(".json")}
    except OSError:
        reason = "the recipe store cannot be read"
    else:
        with _recipe_cache_lock:
            cached = dict(_recipe_cache)
        # An unreadable record may be this page's newest one.
        if present - cached.keys():
            reason = "a recipe record cannot be read"
        rows = [
            (signature[3], record)
            for signature, record in cached.values()
            if record.get("status") == "registered"
            and record.get("pageId") == page_id
            and str(record.get("recipeId") or "").partition(":")[0] == format_slug
        ]
    if reason is None and not rows:
        return None
    named: set[str | None] = set()
    if reason is None:
        times = [written for written, _ in rows]
        newest = max(times)
        for written, record in rows:
            if newest - written > _RECIPE_ORDER_GAP_NS:
                continue
            try:
                library_id = json.loads(record["recipeSpecCanonical"])["production"]["sourceLibraryId"]
            except (KeyError, TypeError, ValueError):
                library_id = None
            named.add(library_id if isinstance(library_id, str) and library_id else None)
        if min(times) <= 0 or newest > time.time_ns() or times.count(newest) > 1 or len(named) > 1:
            reason = "the recipe file times give no publish order"
    key = (page_id, format_slug)
    if reason is not None:
        if key not in _recipe_order_warned:
            _recipe_order_warned.add(key)
            logger.warning("%s for %s %s; its source library binding is left as it was", reason, page_id, format_slug)
        return None
    _recipe_order_warned.discard(key)
    return named.pop()


def list_registered_recipes(page_id: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for record in _registered_records():
        if record.get("status") == "registered" and record.get("pageId") == page_id:
            records.append(deepcopy(record))
    return records


@router.post("/v1/recipes")
def publish_recipe(
    body: dict[str, Any],
    authorization: str | None = Header(default=None),
    x_rt_lane: str = Header(alias="X-RT-Lane"),
    x_rt_page_id: str = Header(alias="X-RT-Page-Id"),
    idempotency_key: str = Header(alias="Idempotency-Key"),
):
    require_control_plane_bearer(authorization)
    return register_recipe(
        body, lane=x_rt_lane, page_id=x_rt_page_id, idempotency_key=idempotency_key,
    )
