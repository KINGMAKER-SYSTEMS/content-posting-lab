"""Source-library commissioning stays byte-exact and capability-atomic."""

import hashlib
import json
from pathlib import Path


from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

import routers.control_plane as cp
import routers.control_plane_recipes as recipes
import routers.control_plane_source_libraries as source_router
import services.content_engine_registry as engine_registry
import services.content_format_contracts as format_contracts
import services.control_plane_source_libraries as source_libraries
from scripts.commission_source_library import CommissioningError, verify_local_source
from tests.master_pages_fixtures import master_pages


TOKEN = "test-control-plane-token"
LIBRARY_ID = "pov-dirt-bike-8791-20260828"
PAGE_ID = "tt-dirt-bike"


def _manifest(clips: list[bytes]) -> bytes:
    rows = []
    for index, body in enumerate(clips):
        sha256 = hashlib.sha256(body).hexdigest()
        filename = f"source-{index:02d}.mp4"
        rows.append({
            "sha256": sha256,
            "bytes": len(body),
            "filename": filename,
            "railPath": f"out/clips/pov-dirt-bike/{filename}",
        })
    rows.sort(key=lambda row: row["sha256"])
    return json.dumps({
        "schema": source_libraries.MANIFEST_SCHEMA,
        "libraryId": LIBRARY_ID,
        "format": "pov-dirt-bike",
        "authority": {
            "system": "8791",
            "clipBankPath": "out/clip_bank.json",
            "clipBankSha256": "a" * 64,
            "selection": "operator-approved and text-scan-passed exact bytes",
        },
        "clips": rows,
    }, sort_keys=True, separators=(",", ":")).encode()


def _publication(recipe_version="dossier-d1d1d1d1d1d1d1d1"):
    intent, revision = master_pages(
        PAGE_ID, handle="dirt.bike", content_niche="POV - Dirtbike",
        content_engine="sourced_video", vault_url="https://drive.example/dirt-bike",
    )
    canonical = json.dumps({
        "schema": "dossier.recipe-spec.v2",
        "masterPages": intent,
        "masterPagesHash": revision,
        "renderTreatment": {
            "stylePreset": "trail-pov",
            "filters": {},
            "captionStyle": {},
            "clipSpeed": 1.0,
        },
        "demand": {"formatMix": {"pov-dirt-bike": 1.0}},
    }, sort_keys=True, separators=(",", ":"))
    return {
        "schema": recipes.REQUEST_SCHEMA,
        "pageId": PAGE_ID,
        "lane": recipes.LANE,
        "recipeId": "pov-dirt-bike:master",
        "engine": "sourced_video",
        "recipeVersion": recipe_version,
        "dossierRevision": "rev-dirt-bike",
        "recipeSpecHash": "sha256:" + hashlib.sha256(canonical.encode()).hexdigest(),
        "recipeSpecCanonical": canonical,
    }


def _headers(manifest_sha: str | None = None):
    headers = {"Authorization": f"Bearer {TOKEN}", "X-RT-Lane": recipes.LANE}
    if manifest_sha is not None:
        headers["X-Source-Manifest-Sha256"] = "sha256:" + manifest_sha
    return headers


@pytest.fixture
def lab(monkeypatch, tmp_path):
    bodies = [b"first-approved-source", b"second-approved-source"]
    manifest_dir = tmp_path / "manifest"
    manifest_dir.mkdir()
    raw = _manifest(bodies)
    manifest_path = manifest_dir / f"{LIBRARY_ID}.json"
    manifest_path.write_bytes(raw)
    manifest_sha = hashlib.sha256(raw).hexdigest()
    projects = tmp_path / "projects"
    recipes_dir = tmp_path / "recipes"
    recipes_dir.mkdir()
    (recipes_dir / f"{LIBRARY_ID}.json").write_text(json.dumps({
        "registered": True,
        "project": LIBRARY_ID,
        "maxQuantity": 10,
        "pages": [],
    }))
    contracts_value = json.loads(format_contracts.CONTRACTS_PATH.read_text())
    dirtbike_contract = contracts_value["contracts"]["pov-dirt-bike"]
    dirtbike_contract["creativeAuthority"]["version"] = "sha256:" + manifest_sha
    contracts_value["contracts"] = {"pov-dirt-bike": dirtbike_contract}
    contracts = tmp_path / "format-contracts.json"
    contracts.write_text(json.dumps(
        contracts_value, sort_keys=True, separators=(",", ":"),
    ))
    contract_hash = hashlib.sha256(json.dumps(
        dirtbike_contract, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False,
    ).encode()).hexdigest()
    registry = tmp_path / "engine-registry.json"
    registry.write_text(json.dumps({
        "schema": engine_registry.REGISTRY_SCHEMA,
        "profiles": {
            "pov-dirt-bike": {
                "contentNiche": "POV - Dirtbike",
                "contentEngine": "sourced_video",
                "materialSource": "source_library",
                "assetType": "video/mp4",
                "executionStatus": "commissioned",
                "executorKind": "source_library",
                "executorId": LIBRARY_ID,
                "executorVersion": "sha256:" + manifest_sha,
                "formatContractVersion": "sha256:" + contract_hash,
                "maxQuantity": 10,
            },
        },
    }, sort_keys=True, separators=(",", ":")))
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    monkeypatch.setenv("CONTENT_LAB_RECIPE_ROOT", str(tmp_path / "publications"))
    monkeypatch.setenv("CONTENT_LAB_ENGINE_REGISTRY", str(registry))
    monkeypatch.setenv("CONTENT_LAB_FORMAT_CONTRACTS", str(contracts))
    monkeypatch.setattr(source_libraries, "MANIFEST_DIR", manifest_dir)
    monkeypatch.setattr(source_libraries, "PROJECTS_DIR", projects)
    monkeypatch.setattr(cp, "PROJECTS_DIR", projects)

    app = FastAPI()
    app.include_router(cp.router, prefix="/api/control-plane")
    app.include_router(recipes.router, prefix="/api/control-plane")
    app.include_router(source_router.router, prefix="/api/control-plane")
    client = TestClient(app)
    publication_headers = {
        "Authorization": f"Bearer {TOKEN}",
        "X-RT-Lane": recipes.LANE,
        "X-RT-Page-Id": PAGE_ID,
        "Idempotency-Key": "register-dirt-bike-source",
    }
    assert client.post(
        "/api/control-plane/v1/recipes",
        json=_publication(),
        headers=publication_headers,
    ).status_code == 200
    manifest = source_libraries.load_source_library_manifest(LIBRARY_ID)
    return client, tmp_path, manifest, bodies


def _upload(client, manifest, clip, body, **header_overrides):
    headers = _headers(manifest.sha256)
    headers.update(header_overrides)
    return client.put(
        f"/api/control-plane/v1/source-libraries/{LIBRARY_ID}/clips/{clip.sha256}",
        content=body,
        headers=headers,
    )


def _clip(manifest, body: bytes):
    return manifest.by_sha256[hashlib.sha256(body).hexdigest()]


def _staging(manifest) -> Path:
    return (
        Path(source_libraries.PROJECTS_DIR) / LIBRARY_ID / ".commissioning" / manifest.sha256
    )


def _staging_listing(manifest) -> list[str]:
    """Every name in the staging directory, so a stray ``.upload-<sha>-*`` shows."""
    staging = _staging(manifest)
    return sorted(path.name for path in staging.iterdir()) if staging.is_dir() else []


def _receipt(manifest, clip, *, status: str) -> dict:
    return {
        "schema": source_libraries.RESPONSE_SCHEMA,
        "libraryId": LIBRARY_ID,
        "manifestSha256": "sha256:" + manifest.sha256,
        "recipeVersion": manifest.recipe_version,
        "clipSha256": clip.sha256,
        "bytes": clip.bytes,
        "status": status,
    }


def _flipped(body: bytes) -> bytes:
    """The same length as ``body`` with other bytes: never the clip's sha."""
    return bytes(byte ^ 0xFF for byte in body)


async def _stream(*chunks):
    for chunk in chunks:
        yield chunk


async def _stage_exact(manifest, body: bytes):
    """Stage one exact clip straight through the service, as a baseline neighbour."""
    clip = _clip(manifest, body)
    receipt = await source_libraries.stage_source_clip(
        manifest, clip.sha256, _stream(body), content_length=len(body),
    )
    assert receipt == _receipt(manifest, clip, status="staged")
    assert (_staging(manifest) / clip.stored_name).read_bytes() == body
    return clip


def test_unknown_clip_sha256_is_404_and_creates_no_staging(lab):
    client, _, manifest, bodies = lab
    unknown = "e" * 64
    assert unknown not in manifest.by_sha256
    response = client.put(
        f"/api/control-plane/v1/source-libraries/{LIBRARY_ID}/clips/{unknown}",
        content=bodies[0],
        headers=_headers(manifest.sha256),
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "clip is not present in the source manifest"
    assert _staging_listing(manifest) == []
    assert not _staging(manifest).exists()


def test_content_length_header_is_refused_before_any_staging(lab):
    client, _, manifest, bodies = lab
    clip = _clip(manifest, bodies[0])
    # A chunked body arrives without Content-Length.
    chunked = _upload(client, manifest, clip, iter([bodies[0]]))
    assert chunked.status_code == 411
    assert chunked.json()["detail"] == "Content-Length is required"
    for value, detail in (("twenty-one", "must be an integer"), ("-1", "must not be negative")):
        response = _upload(client, manifest, clip, bodies[0], **{"Content-Length": value})
        assert response.status_code == 400
        assert detail in response.json()["detail"]
    assert _staging_listing(manifest) == []
    assert not _staging(manifest).exists()
    assert _upload(client, manifest, clip, bodies[0]).json()["status"] == "staged"


async def test_stream_longer_than_content_length_is_413_and_leaves_no_temp_file(lab):
    client, _, manifest, bodies = lab
    neighbour = await _stage_exact(manifest, bodies[1])
    clip = _clip(manifest, bodies[0])
    with pytest.raises(source_libraries.SourceLibraryError) as refused:
        await source_libraries.stage_source_clip(
            manifest, clip.sha256, _stream(bodies[0], b"x"), content_length=clip.bytes,
        )
    assert (refused.value.status_code, refused.value.detail) == (
        413, "source clip body exceeds manifest bytes",
    )
    # The same lie over HTTP: a declared length that matches, then more bytes.
    oversize = _upload(
        client, manifest, clip, iter([bodies[0], b"x"]), **{"Content-Length": str(clip.bytes)},
    )
    assert oversize.status_code == 413
    assert oversize.json()["detail"] == "source clip body exceeds manifest bytes"
    assert _staging_listing(manifest) == [neighbour.stored_name]
    assert not (_staging(manifest) / clip.stored_name).exists()
    # The refusals consumed nothing: the exact clip still stages.
    staged = await _stage_exact(manifest, bodies[0])
    assert staged.sha256 == clip.sha256
    assert _staging_listing(manifest) == sorted([neighbour.stored_name, clip.stored_name])


async def test_non_bytes_chunk_is_400_and_leaves_no_temp_file(lab):
    _, _, manifest, bodies = lab
    clip = _clip(manifest, bodies[0])
    head, tail = bodies[0][:4], bodies[0][4:]
    with pytest.raises(source_libraries.SourceLibraryError) as refused:
        await source_libraries.stage_source_clip(
            manifest, clip.sha256, _stream(head, "not-bytes", tail), content_length=clip.bytes,
        )
    assert (refused.value.status_code, refused.value.detail) == (
        400, "source clip body yielded non-bytes data",
    )
    assert _staging_listing(manifest) == []
    await _stage_exact(manifest, bodies[0])
    assert _staging_listing(manifest) == [clip.stored_name]


async def test_empty_chunks_are_skipped_and_the_exact_clip_still_stages(lab):
    _, _, manifest, bodies = lab
    body = bodies[0]
    clip = _clip(manifest, body)
    receipt = await source_libraries.stage_source_clip(
        manifest,
        clip.sha256,
        _stream(b"", body[:3], b"", body[3:], b""),
        content_length=len(body),
    )
    assert receipt == _receipt(manifest, clip, status="staged")
    assert _staging_listing(manifest) == [clip.stored_name]


async def test_reupload_of_a_staged_exact_clip_keeps_the_staged_file(lab):
    client, _, manifest, bodies = lab
    clip = await _stage_exact(manifest, bodies[0])
    staged = _staging(manifest) / clip.stored_name
    identity = (staged.stat().st_ino, staged.stat().st_mtime_ns)
    replay = await source_libraries.stage_source_clip(
        manifest, clip.sha256, _stream(bodies[0]), content_length=clip.bytes,
    )
    response = _upload(client, manifest, clip, bodies[0])
    assert response.status_code == 200
    assert replay == response.json() == _receipt(manifest, clip, status="staged")
    assert (staged.stat().st_ino, staged.stat().st_mtime_ns) == identity
    assert staged.read_bytes() == bodies[0]
    # A later upload of the same length, exact bytes or not, cannot replace it.
    for body in (bodies[0], _flipped(bodies[0])):
        response = _upload(client, manifest, clip, body)
        assert response.status_code == 200
        assert response.json() == _receipt(manifest, clip, status="staged")
        assert (staged.stat().st_ino, staged.stat().st_mtime_ns) == identity
        assert staged.read_bytes() == bodies[0]
        assert _staging_listing(manifest) == [clip.stored_name]


async def test_staged_divergent_bytes_are_409_and_stay_untouched(lab):
    client, _, manifest, bodies = lab
    clip = _clip(manifest, bodies[0])
    divergent = _flipped(bodies[0])
    _staging(manifest).mkdir(parents=True)
    (_staging(manifest) / clip.stored_name).write_bytes(divergent)
    response = _upload(client, manifest, clip, bodies[0])
    assert response.status_code == 409
    assert response.json()["detail"] == "staged source clip contains divergent bytes"
    assert (_staging(manifest) / clip.stored_name).read_bytes() == divergent
    assert _staging_listing(manifest) == [clip.stored_name]
    # With the same length but other bytes the refusal is the same.
    other = _upload(client, manifest, clip, divergent)
    assert other.status_code == 409
    assert other.json()["detail"] == "staged source clip contains divergent bytes"
    assert (_staging(manifest) / clip.stored_name).read_bytes() == divergent
    assert _staging_listing(manifest) == [clip.stored_name]


def test_malformed_server_manifest_fails_closed(monkeypatch, tmp_path):
    manifest_dir = tmp_path / "manifest"
    manifest_dir.mkdir()
    (manifest_dir / f"{LIBRARY_ID}.json").write_text('{"schema":"wrong"}')
    monkeypatch.setattr(source_libraries, "MANIFEST_DIR", manifest_dir)
    monkeypatch.setenv("CONTROL_PLANE_TOKEN", TOKEN)
    app = FastAPI()
    app.include_router(source_router.router, prefix="/api/control-plane")
    client = TestClient(app)
    response = client.get(
        f"/api/control-plane/v1/source-libraries/{LIBRARY_ID}",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert response.status_code == 503


def test_auth_lane_hash_and_body_fail_without_capability(lab):
    client, _, manifest, bodies = lab
    clip = manifest.clips[0]
    endpoint = f"/api/control-plane/v1/source-libraries/{LIBRARY_ID}"
    assert client.get(endpoint).status_code == 401
    assert _upload(
        client, manifest, clip, bodies[0], Authorization="Bearer wrong",
    ).status_code == 401
    assert _upload(
        client, manifest, clip, bodies[0], **{"X-RT-Lane": "wrong"},
    ).status_code == 400
    assert _upload(
        client,
        manifest,
        clip,
        bodies[0],
        **{"X-Source-Manifest-Sha256": "sha256:" + "0" * 64},
    ).status_code == 409
    assert _upload(client, manifest, clip, b"wrong").status_code == 409
    assert _upload(client, manifest, clip, b"x" * clip.bytes).status_code == 409
    capabilities = client.get(
        "/api/control-plane/v1/capabilities",
        headers={"X-RT-Page-Id": PAGE_ID, "Authorization": f"Bearer {TOKEN}"},
    ).json()["capabilities"]
    assert all(item["recipeId"] != "pov-dirt-bike:master" for item in capabilities)
    assert not (manifest and (Path(source_libraries.PROJECTS_DIR) / LIBRARY_ID / "prompts.json").exists())


def test_partial_finalize_refuses_then_exact_retry_is_idempotent_and_atomic(lab):
    client, tmp_path, manifest, bodies = lab
    clips_by_body = {
        hashlib.sha256(body).hexdigest(): body for body in bodies
    }
    first = manifest.clips[0]
    assert _upload(client, manifest, first, clips_by_body[first.sha256]).status_code == 200
    assert _upload(client, manifest, first, clips_by_body[first.sha256]).status_code == 200
    finalize_url = f"/api/control-plane/v1/source-libraries/{LIBRARY_ID}/finalize"
    assert client.post(finalize_url, headers=_headers(manifest.sha256)).status_code == 409
    prompts = tmp_path / "projects" / LIBRARY_ID / "prompts.json"
    assert not prompts.exists()
    for clip in manifest.clips[1:]:
        assert _upload(client, manifest, clip, clips_by_body[clip.sha256]).status_code == 200
    finalized = client.post(finalize_url, headers=_headers(manifest.sha256))
    assert finalized.status_code == 200
    assert finalized.json()["finalized"] is True
    assert finalized.json()["recipeVersion"] == "v" + manifest.sha256[:12]
    assert prompts.read_bytes() == manifest.raw
    video_dir = tmp_path / "projects" / LIBRARY_ID / "videos"
    assert sorted(path.name for path in video_dir.iterdir()) == [
        clip.stored_name for clip in manifest.clips
    ]
    assert client.post(finalize_url, headers=_headers(manifest.sha256)).status_code == 200

    capabilities = client.get(
        "/api/control-plane/v1/capabilities",
        headers={"X-RT-Page-Id": PAGE_ID, "Authorization": f"Bearer {TOKEN}"},
    ).json()["capabilities"]
    assert all(
        item["recipeId"] not in {"pov-dirt-bike:master", LIBRARY_ID}
        for item in capabilities
    ), "finalized derivative libraries are inventory, never executable page DNA"


def test_divergent_preexisting_project_is_never_overwritten(lab):
    client, tmp_path, manifest, bodies = lab
    clip = manifest.clips[0]
    videos = tmp_path / "projects" / LIBRARY_ID / "videos"
    videos.mkdir(parents=True)
    divergent = videos / clip.stored_name
    divergent.write_bytes(b"preserve-me".ljust(clip.bytes, b"x"))
    before = divergent.read_bytes()
    response = _upload(client, manifest, clip, bodies[0])
    assert response.status_code == 409
    assert divergent.read_bytes() == before
    assert not (videos.parent / "prompts.json").exists()


def test_local_commissioner_rechecks_8791_clip_bank_and_exact_bytes(tmp_path):
    rail = tmp_path / "rail"
    clips = [b"approved-source"]
    raw = _manifest(clips)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_bytes(raw)
    manifest = json.loads(raw)
    clip = manifest["clips"][0]
    source = rail / clip["railPath"]
    source.parent.mkdir(parents=True)
    source.write_bytes(clips[0])
    clip_bank = {
        clip["sha256"]: {
            "format": "pov-dirt-bike",
            "eligible": True,
            "file": clip["railPath"],
            "qa_sweep": {"verdict": "pass", "swept_by": "operator:8791-review"},
            "text_scan": "pass",
        }
    }
    bank_path = rail / "out/clip_bank.json"
    bank_path.parent.mkdir(parents=True, exist_ok=True)
    bank_path.write_text(json.dumps(clip_bank, sort_keys=True))
    manifest["authority"]["clipBankSha256"] = hashlib.sha256(bank_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")))
    clip_bank["f" * 64] = {"unrelated": "new row after selection"}
    bank_path.write_text(json.dumps(clip_bank, sort_keys=True))

    verified, _, current_bank_sha, paths = verify_local_source(manifest_path, rail)
    assert verified["libraryId"] == LIBRARY_ID
    assert current_bank_sha == hashlib.sha256(bank_path.read_bytes()).hexdigest()
    assert current_bank_sha != manifest["authority"]["clipBankSha256"]
    assert paths[0][1] == source
    source.write_bytes(b"changed")
    with pytest.raises(CommissioningError, match="bytes do not match"):
        verify_local_source(manifest_path, rail)


def _local_commissioning_state(tmp_path):
    """One valid local 8791 source library: manifest, clip bank and source bytes."""
    rail = tmp_path / "rail"
    clips = [b"approved-source"]
    manifest = json.loads(_manifest(clips))
    clip = manifest["clips"][0]
    sha256 = clip["sha256"]
    source_path = rail / clip["railPath"]
    source_path.parent.mkdir(parents=True)
    source_path.write_bytes(clips[0])
    clip_bank = {
        sha256: {
            "format": "pov-dirt-bike",
            "eligible": True,
            "file": clip["railPath"],
            "qa_sweep": {"verdict": "pass", "swept_by": "operator:8791-review"},
            "text_scan": "pass",
        }
    }
    return {
        "rail": rail,
        "manifest_path": tmp_path / "manifest.json",
        "bank_path": rail / "out/clip_bank.json",
        "manifest": manifest,
        "clip_bank": clip_bank,
        "clip": clip,
        "sha256": sha256,
        "source_path": source_path,
        "raw_manifest": None,
        "raw_bank": None,
        "write_bank": True,
    }


def _write_local_state(state):
    if state["write_bank"]:
        state["bank_path"].parent.mkdir(parents=True, exist_ok=True)
        state["bank_path"].write_bytes(
            state["raw_bank"]
            if state["raw_bank"] is not None
            else json.dumps(state["clip_bank"], sort_keys=True).encode()
        )
    state["manifest_path"].write_bytes(
        state["raw_manifest"]
        if state["raw_manifest"] is not None
        else json.dumps(
            state["manifest"], sort_keys=True, separators=(",", ":")
        ).encode()
    )


def _bank_row(state):
    return state["clip_bank"][state["sha256"]]


def _mutate_manifest_not_object(state):
    state["raw_manifest"] = b"[]"


def _mutate_manifest_extra_field(state):
    state["manifest"]["note"] = "not in the contract"


def _mutate_manifest_missing_field(state):
    del state["manifest"]["format"]


def _mutate_manifest_schema(state):
    state["manifest"]["schema"] = "content-lab.source-library-manifest.v2"


def _mutate_manifest_empty_clips(state):
    state["manifest"]["clips"] = []


def _mutate_authority_not_object(state):
    state["manifest"]["authority"] = "8791"


def _mutate_authority_other_system(state):
    state["manifest"]["authority"]["system"] = "8790"


def _mutate_bank_path_noncanonical(state):
    state["manifest"]["authority"]["clipBankPath"] = "out/../out/clip_bank.json"


def _mutate_bank_missing(state):
    state["write_bank"] = False


def _mutate_bank_symlink_escape(state):
    foreign = state["rail"].parent / "foreign-clip-bank.json"
    foreign.write_bytes(json.dumps(state["clip_bank"], sort_keys=True).encode())
    state["bank_path"].parent.mkdir(parents=True, exist_ok=True)
    state["bank_path"].symlink_to(foreign)
    state["write_bank"] = False


def _mutate_bank_hash_uppercase(state):
    state["manifest"]["authority"]["clipBankSha256"] = "A" * 64


def _mutate_bank_hash_short(state):
    state["manifest"]["authority"]["clipBankSha256"] = "a" * 63


def _mutate_bank_hash_not_string(state):
    state["manifest"]["authority"]["clipBankSha256"] = None


def _mutate_bank_not_json(state):
    state["raw_bank"] = b"{not json"


def _mutate_bank_not_object(state):
    state["raw_bank"] = b"[]"


def _mutate_clip_not_object(state):
    state["manifest"]["clips"][0] = "not-an-object"


def _mutate_clip_sha_not_string(state):
    state["clip"]["sha256"] = 123


def _mutate_clip_duplicate_sha(state):
    state["manifest"]["clips"].append(dict(state["clip"]))


def _mutate_clip_missing_bank_row(state):
    state["clip_bank"].clear()


def _mutate_clip_wrong_format(state):
    _bank_row(state)["format"] = "other-format"


def _mutate_clip_not_eligible(state):
    _bank_row(state)["eligible"] = False


def _mutate_clip_text_scan_not_pass(state):
    _bank_row(state)["text_scan"] = "review"


def _mutate_clip_qa_not_object(state):
    _bank_row(state)["qa_sweep"] = "pass"


def _mutate_clip_qa_verdict_not_pass(state):
    _bank_row(state)["qa_sweep"]["verdict"] = "fail"


def _mutate_clip_qa_swept_by_not_string(state):
    _bank_row(state)["qa_sweep"]["swept_by"] = 8791


def _mutate_clip_qa_swept_by_other_operator(state):
    _bank_row(state)["qa_sweep"]["swept_by"] = "operator:9999-review"


def _mutate_clip_bank_file_mismatch(state):
    _bank_row(state)["file"] = "out/clips/other/elsewhere.mp4"


def _mutate_source_path_escape(state):
    escaped = state["rail"].parent / "outside.mp4"
    escaped.write_bytes(state["source_path"].read_bytes())
    state["clip"]["railPath"] = "../outside.mp4"
    _bank_row(state)["file"] = "../outside.mp4"


def _mutate_source_missing(state):
    state["source_path"].unlink()


def _mutate_source_size_mismatch(state):
    state["clip"]["bytes"] = state["clip"]["bytes"] + 1


_LOCAL_COMMISSIONER_REFUSALS = [
    ("manifest-not-object", "must be a JSON object", _mutate_manifest_not_object),
    ("manifest-extra-field", "fields do not match the contract", _mutate_manifest_extra_field),
    ("manifest-missing-field", "fields do not match the contract", _mutate_manifest_missing_field),
    ("manifest-schema", "schema mismatch", _mutate_manifest_schema),
    ("manifest-empty-clips", "has no clips", _mutate_manifest_empty_clips),
    ("authority-not-object", "not bound to 8791", _mutate_authority_not_object),
    ("authority-other-system", "not bound to 8791", _mutate_authority_other_system),
    (
        "bank-path-noncanonical",
        "clip-bank path is not canonical",
        _mutate_bank_path_noncanonical,
    ),
    (
        "bank-missing",
        "missing or escaped the Rail root",
        _mutate_bank_missing,
    ),
    (
        "bank-symlink-escape",
        "missing or escaped the Rail root",
        _mutate_bank_symlink_escape,
    ),
    ("bank-hash-uppercase", "snapshot hash is invalid", _mutate_bank_hash_uppercase),
    ("bank-hash-short", "snapshot hash is invalid", _mutate_bank_hash_short),
    ("bank-hash-not-string", "snapshot hash is invalid", _mutate_bank_hash_not_string),
    ("bank-not-json", "not readable JSON", _mutate_bank_not_json),
    ("bank-not-object", "must be keyed by SHA-256", _mutate_bank_not_object),
    ("clip-not-object", "is not an object", _mutate_clip_not_object),
    ("clip-sha-not-string", "invalid or duplicate SHA", _mutate_clip_sha_not_string),
    ("clip-duplicate-sha", "invalid or duplicate SHA", _mutate_clip_duplicate_sha),
    (
        "clip-missing-bank-row",
        "absent from the canonical clip bank",
        _mutate_clip_missing_bank_row,
    ),
    ("clip-wrong-format", "no longer satisfies 8791 authority", _mutate_clip_wrong_format),
    ("clip-not-eligible", "no longer satisfies 8791 authority", _mutate_clip_not_eligible),
    (
        "clip-text-scan-not-pass",
        "no longer satisfies 8791 authority",
        _mutate_clip_text_scan_not_pass,
    ),
    ("clip-qa-not-object", "no longer satisfies 8791 authority", _mutate_clip_qa_not_object),
    (
        "clip-qa-verdict-not-pass",
        "no longer satisfies 8791 authority",
        _mutate_clip_qa_verdict_not_pass,
    ),
    (
        "clip-qa-swept-by-not-string",
        "no longer satisfies 8791 authority",
        _mutate_clip_qa_swept_by_not_string,
    ),
    (
        "clip-qa-swept-by-other-operator",
        "no longer satisfies 8791 authority",
        _mutate_clip_qa_swept_by_other_operator,
    ),
    (
        "clip-bank-file-mismatch",
        "no longer satisfies 8791 authority",
        _mutate_clip_bank_file_mismatch,
    ),
    ("source-path-escape", "missing or escaped Rail", _mutate_source_path_escape),
    ("source-missing", "missing or escaped Rail", _mutate_source_missing),
    ("source-size-mismatch", "bytes do not match", _mutate_source_size_mismatch),
]


def test_local_commissioner_accepts_the_untampered_fixture(tmp_path):
    state = _local_commissioning_state(tmp_path)
    _write_local_state(state)
    manifest, manifest_sha, bank_sha, paths = verify_local_source(
        state["manifest_path"], state["rail"]
    )
    assert manifest["libraryId"] == LIBRARY_ID
    assert manifest_sha == hashlib.sha256(state["manifest_path"].read_bytes()).hexdigest()
    assert bank_sha == hashlib.sha256(state["bank_path"].read_bytes()).hexdigest()
    assert paths == [(state["clip"], state["source_path"].resolve())]


@pytest.mark.parametrize(
    "name, match, mutate",
    _LOCAL_COMMISSIONER_REFUSALS,
    ids=[name for name, _, _ in _LOCAL_COMMISSIONER_REFUSALS],
)
def test_local_commissioner_refuses_tampered_authority(tmp_path, name, match, mutate):
    state = _local_commissioning_state(tmp_path)
    mutate(state)
    _write_local_state(state)
    with pytest.raises(CommissioningError, match=match):
        verify_local_source(state["manifest_path"], state["rail"])
