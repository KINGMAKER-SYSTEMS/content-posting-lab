"""Signed media routes and artifact delivery truncation guards."""

import copy
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import routers.control_plane as cp
import routers.control_plane_artifacts as cpa
from services.control_plane_inventory import TRUCK_RECIPE_ID
from services.json_store import atomic_save
from services.source_treatment import source_treatment_receipt

JOB_ID = "cpl-" + "a" * 16
PAGE_ID = "acct:truck-page-1"
TOKEN = "fixture-artifact-token"
CONTROL_PLANE_TOKEN = "fixture-control-plane-token"
CLIP_BYTES = b"fixture video bytes"
THUMB_BYTES = b"fixture jpeg bytes"


@pytest.fixture
def artifacts(tmp_path: Path, monkeypatch):
    root = tmp_path / "artifacts"
    root.mkdir()
    (root / "clip.mp4").write_bytes(CLIP_BYTES)
    (root / "thumb.jpg").write_bytes(THUMB_BYTES)
    job = {
        "jobId": JOB_ID,
        "status": "completed",
        "token": TOKEN,
        "recipeId": "fixture-recipe",
        "artifactRoot": str(root),
        "clips": [{
            "path": "clip.mp4",
            "name": "clip.mp4",
            "thumbnail": {"path": "thumb.jpg", "name": "thumb.jpg"},
        }],
    }
    store = tmp_path / "jobs.json"
    monkeypatch.setattr(cp, "_jobs_path", lambda: store)
    monkeypatch.setattr(cp, "_jobs_snapshot", None)
    monkeypatch.setattr(cp, "PROJECTS_DIR", tmp_path / "projects")

    def save():
        atomic_save(store, {
            "version": 1, "jobs": {JOB_ID: job},
            "byIdempotency": {}, "served": {},
        })

    save()
    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    with TestClient(app) as client:
        yield client, job, root, save


def url(artifact, index=0):
    return f"/api/control-plane/v1/jobs/{JOB_ID}/{artifact}/{index}"


@pytest.mark.parametrize("artifact,expected,media_type", [
    ("download", CLIP_BYTES, "video/mp4"),
    ("thumbnail", THUMB_BYTES, "image/jpeg"),
])
def test_signed_artifact_returns_exact_bytes(artifacts, artifact, expected, media_type):
    client, _, _, _ = artifacts
    response = client.get(url(artifact), params={"token": TOKEN})
    assert response.status_code == 200
    assert response.content == expected
    assert response.headers["content-type"] == media_type


@pytest.mark.parametrize("artifact", ["download", "thumbnail"])
@pytest.mark.parametrize("params", [{}, {"token": ""}])
def test_missing_or_empty_token_is_forbidden(artifacts, artifact, params):
    client, _, _, _ = artifacts
    assert client.get(url(artifact), params=params).status_code == 403


@pytest.mark.parametrize("artifact", ["download", "thumbnail"])
@pytest.mark.parametrize("index", [-1, 1, 100])
def test_index_outside_clip_list_is_not_found(artifacts, artifact, index):
    client, _, _, _ = artifacts
    assert client.get(url(artifact, index), params={"token": TOKEN}).status_code == 404


@pytest.mark.parametrize("artifact", ["download", "thumbnail"])
@pytest.mark.parametrize("path_kind", ["parent", "absolute", "symlink", "missing"])
def test_unsafe_or_missing_artifact_is_not_found(artifacts, artifact, path_kind):
    client, job, root, save = artifacts
    # The sibling shares the root's string prefix, but is not contained in it.
    outside = root.with_name("artifacts-outside")
    outside.mkdir()
    target = outside / "private.mp4"
    target.write_bytes(b"must not be served")
    if path_kind == "parent":
        path = "../artifacts-outside/private.mp4"
    elif path_kind == "absolute":
        path = str(target)
    elif path_kind == "symlink":
        (root / "linked.mp4").symlink_to(target)
        path = "linked.mp4"
    else:
        path = "missing.mp4"
    row = job["clips"][0]
    if artifact == "thumbnail":
        row = row["thumbnail"]
    row["path"] = path
    save()
    assert client.get(url(artifact), params={"token": TOKEN}).status_code == 404


@pytest.mark.parametrize("shape", ["absent", None, "not-a-dict", [], "no-root"])
def test_thumbnail_requires_descriptor_and_artifact_root(artifacts, shape):
    client, job, _, save = artifacts
    if shape == "absent":
        job["clips"][0].pop("thumbnail")
    elif shape == "no-root":
        job.pop("artifactRoot")
    else:
        job["clips"][0]["thumbnail"] = shape
    save()
    assert client.get(url("thumbnail"), params={"token": TOKEN}).status_code == 404


RECIPE_SPEC_HASH = "sha256:" + "b" * 64
CLIP_SHA = "c" * 64
LEGACY_RENDER_TREATMENT = {
    "filters": {
        "brightness": 0.9,
        "contrast": 1.05,
        "saturation": 1.0,
        "warmth": 0.0,
        "fade": 0.0,
        "grain": 0.0,
        "vignette": 0.0,
    },
    "captionStyle": {"preset": "clean"},
    "clipSpeed": 1.0,
    "clipCrop": {"zoom": 1.0, "focusX": 0.5, "focusY": 0.5},
}
LEGACY_CLIP_CROP = {"zoom": 1.25, "focusX": 0.3, "focusY": 0.7}


def _legacy_treatment_inputs():
    spec = {
        "schema": "dossier.recipe-spec.v3",
        "renderTreatment": copy.deepcopy(LEGACY_RENDER_TREATMENT),
        "demand": {"formatMix": {"clip": 1}},
    }
    publication = {
        "recipeSpecHash": RECIPE_SPEC_HASH,
        "recipeSpecCanonical": json.dumps(spec),
    }
    job = {
        "jobId": JOB_ID,
        "pageId": "page-1",
        "recipeId": "fixture-recipe",
        "engine": "fixture-engine",
        "recipeVersion": "1",
        "status": "completed",
        "sourceKind": "generated",
        "recipeSpecHash": RECIPE_SPEC_HASH,
    }
    clip = {
        "sha256": CLIP_SHA,
        "clipSpeed": 0.85,
        "clipCrop": copy.deepcopy(LEGACY_CLIP_CROP),
    }
    return job, clip, publication


@pytest.mark.parametrize("case,expect_load", [
    ("stored-non-dict", True),
    ("incomplete-status", False),
    ("unsupported-source-kind", False),
    ("missing-clip-speed", False),
    ("missing-clip-crop", False),
    ("missing-publication", True),
    ("invalid-recipe-spec", True),
    ("changed-publication-hash", True),
    ("receipt-key-error", True),
    ("receipt-type-error", True),
    ("receipt-value-error", True),
])
def test_artifact_source_treatment_legacy_recovery_refusals(monkeypatch, case, expect_load):
    job, clip, publication = _legacy_treatment_inputs()
    receipt_error = None
    if case == "stored-non-dict":
        clip["sourceTreatment"] = "not-a-dict"
        publication = None
    elif case == "incomplete-status":
        job["status"] = "running"
    elif case == "unsupported-source-kind":
        job["sourceKind"] = "page_source_import"
    elif case == "missing-clip-speed":
        clip.pop("clipSpeed")
    elif case == "missing-clip-crop":
        clip.pop("clipCrop")
    elif case == "missing-publication":
        publication = None
    elif case == "invalid-recipe-spec":
        publication["recipeSpecCanonical"] = "{not-json"
    elif case == "changed-publication-hash":
        publication["recipeSpecHash"] = "sha256:" + "d" * 64
    elif case == "receipt-key-error":
        receipt_error = KeyError("missing")
    elif case == "receipt-type-error":
        receipt_error = TypeError("wrong type")
    elif case == "receipt-value-error":
        receipt_error = ValueError("invalid treatment")

    load_called = False

    def _load(*args, **kwargs):
        nonlocal load_called
        load_called = True
        return publication

    monkeypatch.setattr(cpa, "load_registered_recipe", _load)

    receipt_called = False
    if receipt_error is not None:
        def _fail_receipt(*args, **kwargs):
            nonlocal receipt_called
            receipt_called = True
            raise receipt_error

        monkeypatch.setattr(cpa, "source_treatment_receipt", _fail_receipt)

    assert cpa._artifact_source_treatment(job, clip) is None
    assert load_called is expect_load
    if receipt_error is not None:
        assert receipt_called is True


def test_artifact_source_treatment_returns_stored_dict(monkeypatch):
    job, clip, _ = _legacy_treatment_inputs()
    stored = {"schema": "content-lab.source-treatment.v1", "sourceSha256": CLIP_SHA}
    clip["sourceTreatment"] = stored

    def _unexpected_load(*args, **kwargs):
        raise AssertionError("load_registered_recipe must not run when sourceTreatment is stored")

    monkeypatch.setattr(cpa, "load_registered_recipe", _unexpected_load)
    assert cpa._artifact_source_treatment(job, clip) is stored


def test_artifact_source_treatment_recovers_legacy_receipt(monkeypatch):
    job, clip, publication = _legacy_treatment_inputs()
    loaded = []

    def _load(page_id, recipe_id, engine, recipe_version):
        loaded.append((page_id, recipe_id, engine, recipe_version))
        return publication

    monkeypatch.setattr(cpa, "load_registered_recipe", _load)

    expected = source_treatment_receipt(
        job,
        LEGACY_RENDER_TREATMENT,
        CLIP_SHA,
        clip_speed=clip["clipSpeed"],
        clip_crop=clip["clipCrop"],
    )
    assert cpa._artifact_source_treatment(job, clip) == expected
    assert loaded == [("page-1", "fixture-recipe", "fixture-engine", "1")]


def _crop_clip(
    seq: int,
    *,
    recipe_id: str = TRUCK_RECIPE_ID,
    mode: str | None = None,
    crop_index: int | None = None,
    count: int | None = None,
    group_id: str | None = None,
) -> dict:
    clip = {
        "path": f"clip-{seq}.mp4",
        "name": f"clip-{seq}.mp4",
        "sha256": f"{seq:064x}",
        "bytes": 100 + seq,
        "source": {
            "pageId": PAGE_ID,
            "recipeId": recipe_id,
            "contentNiche": "TRUCK",
            "contentEngine": "ai_video",
        },
        "thumbnail": {
            "path": f"thumb-{seq}.jpg",
            "name": f"thumb-{seq}.jpg",
            "sha256": f"{seq + 1000:064x}",
            "bytes": 50 + seq,
        },
    }
    if mode is not None:
        clip["delivery"] = {
            "aspectRatio": "9:16",
            "width": 1080,
            "height": 1920,
            "crop": {
                "mode": mode,
                "index": crop_index,
                "count": count,
                "groupId": group_id or "sha256:group",
                "sourceSha256": "0" * 64,
            },
        }
    return clip


def _crop_groups(
    groups: list[tuple[str, int]],
    *,
    recipe_id: str = TRUCK_RECIPE_ID,
) -> list[dict]:
    clips = []
    for group_num, (mode, size) in enumerate(groups):
        group_id = f"sha256:group-{group_num}"
        for crop_index in range(size):
            clips.append(
                _crop_clip(
                    len(clips),
                    recipe_id=recipe_id,
                    mode=mode,
                    crop_index=crop_index,
                    count=size,
                    group_id=group_id,
                )
            )
    return clips


def _get_job_artifacts(client: TestClient):
    return client.get(
        f"/api/control-plane/v1/jobs/{JOB_ID}/artifacts",
        headers={
            "Authorization": f"Bearer {CONTROL_PLANE_TOKEN}",
            "X-RT-Page-Id": PAGE_ID,
        },
    )


@pytest.mark.parametrize("source_kind", ["generated", "truck_master_recovery"])
@pytest.mark.parametrize("requested,expected_count", [(3, 5), (5, 5), (6, 10)])
def test_truck_artifacts_truncates_overgeneration_to_whole_five_crop_groups(
    artifacts, monkeypatch, source_kind, requested, expected_count,
):
    client, job, _, save = artifacts
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", CONTROL_PLANE_TOKEN)
    monkeypatch.delenv("CONTENT_LAB_SOURCE_BYTE_FACTS", raising=False)
    clips = _crop_groups([("both", 5), ("both", 5), ("both", 5)])
    job.update(
        pageId=PAGE_ID,
        recipeId=TRUCK_RECIPE_ID,
        sourceKind=source_kind,
        quantityRequested=requested,
        clips=clips,
    )
    save()

    response = _get_job_artifacts(client)
    assert response.status_code == 200, response.text
    returned = response.json()["artifacts"]
    assert len(returned) == expected_count
    assert [item["sha256"] for item in returned] == [
        clip["sha256"] for clip in clips[:expected_count]
    ]
    assert [item["delivery"]["crop"]["index"] for item in returned] == (
        list(range(5)) * (expected_count // 5)
    )


@pytest.mark.parametrize("source_kind", ["generated", "truck_master_recovery"])
@pytest.mark.parametrize(
    "groups,requested,expected_count,boundary_group_id,boundary_group_size",
    [
        # requested=4 rounds up to 5; clips[4] is triptych index 1 -> extends to 6.
        ([("triptych", 3), ("triptych", 3), ("triptych", 3)], 4, 6, "sha256:group-1", 3),
        # requested=3 rounds up to 5; clips[4] is dual index 0 -> extends to 6.
        ([("dual", 2), ("dual", 2), ("dual", 2), ("dual", 2)], 3, 6, "sha256:group-2", 2),
        # requested=3 rounds up to 5; clips[4] is both index 2 -> extends to 7.
        ([("dual", 2), ("both", 5), ("both", 5)], 3, 7, "sha256:group-1", 5),
    ],
)
def test_truck_artifacts_extends_boundary_to_complete_mid_group_crops(
    artifacts,
    monkeypatch,
    source_kind,
    groups,
    requested,
    expected_count,
    boundary_group_id,
    boundary_group_size,
):
    client, job, _, save = artifacts
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", CONTROL_PLANE_TOKEN)
    monkeypatch.delenv("CONTENT_LAB_SOURCE_BYTE_FACTS", raising=False)
    clips = _crop_groups(groups)
    job.update(
        pageId=PAGE_ID,
        recipeId=TRUCK_RECIPE_ID,
        sourceKind=source_kind,
        quantityRequested=requested,
        clips=clips,
    )
    save()

    response = _get_job_artifacts(client)
    assert response.status_code == 200, response.text
    returned = response.json()["artifacts"]
    assert len(returned) == expected_count
    assert [item["sha256"] for item in returned] == [
        clip["sha256"] for clip in clips[:expected_count]
    ]
    boundary_crops = [
        item["delivery"]["crop"]["index"]
        for item in returned
        if item["delivery"]["crop"]["groupId"] == boundary_group_id
    ]
    assert boundary_crops == list(range(boundary_group_size))


def test_non_truck_artifacts_completes_mid_group_and_caps_uncropped_clips(
    artifacts, monkeypatch,
):
    client, job, _, save = artifacts
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", CONTROL_PLANE_TOKEN)
    monkeypatch.delenv("CONTENT_LAB_SOURCE_BYTE_FACTS", raising=False)

    cropped_clips = _crop_groups([("both", 5), ("both", 5)], recipe_id="other-recipe")
    job.update(
        pageId=PAGE_ID,
        recipeId="other-recipe",
        sourceKind="generated",
        quantityRequested=2,
        clips=cropped_clips,
    )
    save()

    response = _get_job_artifacts(client)
    assert response.status_code == 200, response.text
    returned = response.json()["artifacts"]
    assert len(returned) == 5
    assert [item["delivery"]["crop"]["index"] for item in returned] == [0, 1, 2, 3, 4]

    uncropped_clips = [_crop_clip(i, recipe_id="other-recipe") for i in range(6)]
    job.update(quantityRequested=3, clips=uncropped_clips)
    save()

    response = _get_job_artifacts(client)
    assert response.status_code == 200, response.text
    returned = response.json()["artifacts"]
    assert len(returned) == 3
    assert [item["sha256"] for item in returned] == [
        clip["sha256"] for clip in uncropped_clips[:3]
    ]
