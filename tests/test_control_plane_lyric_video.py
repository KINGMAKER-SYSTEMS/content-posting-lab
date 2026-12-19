"""Burnt's retired lyric lane must not regain access to footage."""
import hashlib
import json
from pathlib import Path

import pytest

from services import control_plane_slideshows as slides
from services.content_engine_registry import load_engine_registry
from services.control_plane_lyric_video import validate_lyric_recipe, validate_lyric_wire_plan

PAGE = "acct:burnt-mill-rd"
ACCOUNT = "burnt.mill.rd"


def spec():
    return {
        "masterPages": {"pageId": PAGE, "handle": ACCOUNT,
                        "notionPageId": "3451465b-b829-80a8-b9d1-fb7e34b98ff5",
                        "automationMode": "Automation", "archived": False},
        "production": {"controls": {"lyricTimingSetId": "burnt-heavy-foot-chorus-v1"}},
        "renderTreatment": {"filters": {"brightness": .85}, "clipSpeed": 1},
    }


def recipe_and_library():
    """Compatibility fixture for curated-plan tests after lyric retirement.

    The callers exercise the generic curated planner and runner mechanics.
    They need Burnt's reviewed footage, but must not make the retired lyric
    executor reachable.  Model that footage through the live UGC authority.
    """
    raw = slides.UGC_EXECUTOR_PATH.read_bytes()
    config = json.loads(raw)["pageTreatments"][PAGE]["curatedVideoPlan"]
    objects = tuple(
        slides.SyzygyObject(
            f"slideshow-webweaving/burnt-mill-rd/clips/{source['file']}",
            source["bytes"], "https://example.invalid/unused",
        )
        for source in config["sources"]
    )
    library = slides.SyzygyLibrary(
        "syzygy:slideshow-webweaving:burnt-mill-rd",
        "slideshow-webweaving", "burnt-mill-rd", objects, "e" * 64,
    )
    recipe = slides.SlideshowRecipe(
        "ugc-slideshow:master", "ugc-slideshow", "sourced_slideshow",
        "a" * 64, "sha256:" + "b" * 64, "image_library", "video/mp4",
        "sha256:" + hashlib.sha256(raw).hexdigest(), library.library_id,
        library.lane, library.subject, 20,
        (slides.SyzygyTemplate("curated-video-montage", 20),), 1, 1080, 1920,
        "tiktok_delivery_v1", {
            "masterPages": {"pageId": PAGE},
            "renderTreatment": {
                "filters": {"brightness": .85, "contrast": 1, "saturation": 1,
                            "warmth": 0, "fade": 0, "grain": 0, "vignette": 0},
                "clipSpeed": 1, "clipCrop": {"zoom": 1, "focusX": .5, "focusY": .5},
            },
        },
    )
    return recipe, library


def test_burnt_lyric_recipe_has_named_static_caption_refusal():
    with pytest.raises(ValueError, match="burnt lyric video disabled: static captions only"):
        validate_lyric_recipe(spec())


def test_burnt_lyric_planner_and_wire_cannot_reach_legacy_footage():
    raw = json.loads(slides.LYRIC_VIDEO_EXECUTOR_PATH.read_text())
    assert PAGE not in raw["pageTreatments"]
    assert slides.ugc_page_treatment(PAGE, "lyric-video") is None
    with pytest.raises(ValueError, match="burnt lyric video disabled: static captions only"):
        validate_lyric_wire_plan({}, PAGE)


def test_lyric_executor_and_timing_authority_remain_loadable_after_retirement():
    profiles, _ = load_engine_registry()
    _, digest = slides._executor_contract("lyric-video")
    assert profiles["lyric-video"].executor_version == f"sha256:{digest}"
    from services.lyric_timing import lyric_timing_catalog
    timing = lyric_timing_catalog(page_id=PAGE, account=ACCOUNT)[0]
    assert timing["sourceProgramSha256"] == hashlib.sha256(slides.LYRIC_VIDEO_EXECUTOR_PATH.read_bytes()).hexdigest()


@pytest.mark.parametrize("filename,key,expected", [
    ("content-engine-registry.v1.json", "profiles",
     "2e5a7774b4a28573eb38f293b14cf267ad27be7b26bb6a9405c2f0630864ad6a"),
    ("content-format-contracts.v1.json", "contracts",
     "1191a06ea1d075ee85a77e81929f0013b72d566ffeb06b0cc5afa6bc59447ad7"),
])
def test_legacy_authority_maps_match_reviewed_burnt_retirement(filename, key, expected):
    # The legacy pins include #351's reviewed Burnt and Culture UGC executor.
    # The additive formats have their own contract tests.
    root = Path(__file__).resolve().parents[1]
    current = json.loads((root / "recipes" / filename).read_bytes())[key]
    for slug in (
        "lyric-video", "image-video", "single-image-video", "meme",
        "coffee-slideshow", "pov-seasonal",
        "outfit-faceless", "flower-morph", "glass-architecture",
        "artist-carousel",
    ):
        current.pop(slug)
    encoded = json.dumps(current, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False).encode()
    assert hashlib.sha256(encoded).hexdigest() == expected


PAGE2 = "acct:second-page"
NOTION2 = "00000000-0000-0000-0000-000000000002"
TIMING_SET = "second-page-chorus-v1"


def _executor_sha256():
    from services.control_plane_lyric_video import EXECUTOR_PATH
    return hashlib.sha256(EXECUTOR_PATH.read_bytes()).hexdigest()


@pytest.fixture
def lyric_artifacts(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import routers.control_plane as cp
    from services import lyric_timing as timing
    from services.control_plane_lyric_video import managed_lyric_binding
    from services.json_store import atomic_save

    base = json.loads(timing._TIMING_PATH.read_bytes())
    timing_dir = tmp_path / "timing"
    timing_dir.mkdir()
    (timing_dir / "second-page-chorus.v1.json").write_text(json.dumps({
        **base, "id": TIMING_SET, "pageId": PAGE2, "account": "second.page",
        "soundId": "9999999999999999999", "notionPageId": NOTION2,
        "sourceProgramId": "synthetic-program-v1",
        "sourceProgramSha256": _executor_sha256(),
        "referenceAudioSha256": "b" * 64,
    }))
    monkeypatch.setattr(timing, "_TIMING_DIR", timing_dir)
    timing._reset_catalog()

    recipe_spec = {
        "schema": "dossier.recipe-spec.v3",
        "masterPages": {"pageId": PAGE2, "handle": "second.page",
                        "notionPageId": NOTION2,
                        "automationMode": "Automation", "archived": False},
        "production": {"controls": {"lyricTimingSetId": TIMING_SET}},
        "renderTreatment": {"filters": {"brightness": .85}, "captionStyle": {},
                            "clipSpeed": 1},
        "demand": {"formatMix": {}},
    }
    raw = json.dumps(recipe_spec, separators=(",", ":"))
    publication = {
        "pageId": PAGE2, "recipeId": "lyric-video:master",
        "engine": "lyrics_slideshows", "recipeVersion": "fixture-reviewed-version",
        "recipeSpecCanonical": raw,
        "recipeSpecHash": hashlib.sha256(raw.encode()).hexdigest(),
        "status": "registered",
    }
    job_id = "cpl-" + "b" * 16
    job = {key: publication[key] for key in
           ("pageId", "recipeId", "engine", "recipeVersion", "recipeSpecHash")}
    source_sha = "c" * 64
    clip = {
        "path": "clip.mp4", "name": "clip.mp4",
        "sha256": source_sha, "bytes": 4321,
        "clipSpeed": 1, "clipCrop": {"zoom": 1, "focusX": .5, "focusY": .5},
        "source": {"kind": "syzygy"},
        "thumbnail": {"path": "thumb.jpg", "name": "thumb.jpg",
                      "sha256": "d" * 64, "bytes": 99},
    }
    job.update(jobId=job_id, sourceKind="syzygy_slideshow", status="completed",
               token="fixture-artifact-token", clips=[clip])
    expected = managed_lyric_binding(job, publication, recipe_spec, source_sha)
    clip["lyricTiming"] = expected

    store = tmp_path / "jobs.json"
    monkeypatch.setattr(cp, "_jobs_path", lambda: store)
    monkeypatch.setattr(cp, "_jobs_snapshot", None)
    monkeypatch.setattr(cp, "load_registered_recipe", lambda *args: publication)
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", "test-control-plane-token")

    def save():
        atomic_save(store, {"version": 1, "jobs": {job_id: job},
                            "byIdempotency": {}, "served": {}})

    save()
    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    headers = {"Authorization": "Bearer test-control-plane-token",
               "X-RT-Page-Id": PAGE2}
    url = f"/api/control-plane/v1/jobs/{job_id}/artifacts"
    with TestClient(app) as client:
        yield client, url, headers, job, publication, expected, save


def test_artifacts_serve_the_bound_lyric_timing(lyric_artifacts):
    client, url, headers, _job, _publication, expected, _save = lyric_artifacts
    response = client.get(url, headers=headers)
    assert response.status_code == 200
    assert response.json()["artifacts"][0]["lyricTiming"] == expected


@pytest.mark.parametrize("mutation", ["clip_timing", "publication", "incomplete"])
def test_invalid_lyric_timing_binding_answers_409(lyric_artifacts, mutation):
    client, url, headers, job, publication, expected, save = lyric_artifacts
    if mutation == "clip_timing":
        job["clips"][0]["lyricTiming"] = {**expected, "timingSha256": "e" * 64}
    elif mutation == "publication":
        publication["pageId"] = "acct:other-page"
    else:
        job["status"] = "processing"
    save()
    response = client.get(url, headers=headers)
    assert response.status_code == 409
    assert response.json() == {"detail": "lyric_timing_binding_invalid"}
