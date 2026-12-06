"""Contract guard: the Lab's dossier-ingredients catalog must pass the live Worker validator.

HIGH-1 (Lab PR #340): for every listed pool-supplied page the catalog emitted a
lyric-video ``productionSelection`` with ``controls: {}``. The live Worker's
``validateDossierProductionSelection`` (contentLabClient.js) requires a timed
selection's controls to be exactly ``{lyricTimingSetId: <bounded string>}``, so
the whole catalog was rejected (CONTENT_LAB_SCHEMA_MISMATCH).

This test builds the real Lab catalog for EVERY listed page plus one unlisted
page, feeds it through the vendored Worker validator (unmodified, run in Node),
and asserts ACCEPTED. It fails on 12018e2d for every listed page (e.g.
chemically-lit and wildflower993) and passes on the fixed head.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from services.dossier_ingredients import build_dossier_ingredient_catalog
from services.master_pages_contract import intent_hash
from services.pool_supplied_pages import load_pool_supplied_page_ids
from tests.master_pages_fixtures import master_pages

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "fixtures/worker-live-a963a12d/run_dossier_ingredients_contract.mjs"
VENDORED = HERE / "fixtures/worker-live-a963a12d/src/adapters/contentLabClient.js"

# sha256 of control-plane-worker/src/adapters/contentLabClient.js at the live
# twin a963a12d (worker-src-live-a963a12d.tgz). Refresh when the Worker validator
# changes (see fixtures/worker-live-a963a12d/README.md).
WORKER_VALIDATOR_SHA256 = "fbc02ac3e42840e9c755c7fb0b5f73babdc4177fe8aaac583cc868731a2462dd"

LISTED_PAGES = sorted(load_pool_supplied_page_ids())
UNLISTED_PAGE = "acct:unlisted-truck"

# Include actual niche/engine pairs across the pool-fed format families. The
# remaining pages use the lyric family to exercise its timing guard.
_NICHE_BY_PAGE = {
    "acct:culture-core-1": ("slideshow", "sourced_slideshow"),
    "acct:chemically-lit": ("lyric-edits", "lyrics_slideshows"),
    "acct:wildflower993": ("ugc-slideshow", "sourced_slideshow"),
    "acct:living-our-lives6": ("Coffee", "sourced_slideshow"),
    "acct:fly-baby76": ("meme", "sourced_slideshow"),
    "acct:cody-szn6": ("POV", "sourced_image"),
    "acct:all-i-want-for-xma": ("TRUCK", "ai_video"),
    "acct:user3771297960159": ("Flower Morph", "sourced_video"),
    "acct:user2524162424686": ("Glass Architecture", "sourced_video"),
}


def _intent(page_id: str):
    content_niche, content_engine = _NICHE_BY_PAGE.get(
        page_id, ("lyric-edits", "lyrics_slideshows"),
    )
    is_culture = page_id == "acct:culture-core-1"
    intent, revision = master_pages(
        page_id,
        handle="culture.core.1" if is_culture else "pool.test",
        content_niche=content_niche,
        content_engine=content_engine,
    )
    if is_culture:
        intent["notionPageId"] = "3a41465b-b829-8018-81f6-f2e081537783"
        revision = intent_hash(intent)
    return intent, revision


def _node_available() -> bool:
    return shutil.which("node") is not None


def _require_node_or_skip():
    if _node_available():
        return
    if os.environ.get("CI") not in (None, "", "0") or os.environ.get("RT_REQUIRE_NODE") == "1":
        pytest.fail("node is required for the Worker contract test")
    pytest.skip("node is not installed on this host")


def test_vendored_worker_validator_matches_live_sha():
    assert hashlib.sha256(VENDORED.read_bytes()).hexdigest() == WORKER_VALIDATOR_SHA256


WORKER_SOURCE_ORIGIN_BODY = HERE / "fixtures/worker-source-origin/receiptless-pool-clip-body.json"


def _live_worker_pool_body() -> dict:
    """The exact post-render body the Worker builds for a receipt-less finished
    vault_pool clip (control-plane-worker test/scheduler/poolClipPreparation.test.mjs
    test 1, written with POOL_ORIGIN_FIXTURE_OUT). Its page is NOT on the list."""
    return json.loads(WORKER_SOURCE_ORIGIN_BODY.read_text())


def _enqueue_as_control_plane(tmp_path, body: dict, key: str):
    """Enqueue exactly as the Control Plane route does; the decision under test is made at enqueue."""
    from services import post_render_jobs as jobs

    worker = jobs.PostRenderJobs(tmp_path / "jobs")
    item = jobs.RenderJobSubmission.model_validate(body)
    if getattr(item.request, "crop", None) is not None:
        # Crop-enabled posting delivers its committed target before refresh.
        worker.set_crop_target(item.request.page_id, item.request.crop)
    return worker, worker.enqueue(item, key)


def test_live_worker_receiptless_pool_body_is_queued_for_a_page_not_on_the_list(tmp_path):
    """CI guard (gap #5, 12-03). The Worker's exact body for a receipt-less pool
    clip must be accepted on a page that is NOT in recipes/pool-supplied-pages.v1.json.
    If either side renames or drops ``source_origin`` this goes red before a
    page can lose a day of posts to the hand-kept list again."""
    body = _live_worker_pool_body()
    assert body["source_provenance"] is None
    assert body["source_origin"]["kind"] == "vault_pool"
    page_id = body["request"]["page_id"]
    assert page_id not in load_pool_supplied_page_ids(), page_id
    _worker, accepted = _enqueue_as_control_plane(tmp_path, body, "worker-source-origin-fixture")
    assert accepted["state"] == "queued", accepted
    assert accepted["error_code"] is None


def test_live_worker_body_stripped_of_its_attestation_is_still_refused_off_the_list(tmp_path):
    """The footage-rights purpose of the gate is intact: no receipt and no
    attestation on an unlisted page is still regeneration_needed."""
    body = _live_worker_pool_body()
    body.pop("source_origin")
    _worker, accepted = _enqueue_as_control_plane(tmp_path, body, "worker-no-origin-fixture")
    assert accepted["state"] == "regeneration_needed"
    assert accepted["error_code"] == "source_treatment_provenance_missing"


@pytest.mark.parametrize('crop_enabled', ['0', '1'])
def test_every_listed_page_and_an_unlisted_one_render_an_attested_pool_clip(tmp_path, monkeypatch, crop_enabled):
    """No active pool-fed page's supply path may depend on the list: with the
    Worker's attestation every listed page and an unlisted page are queued.
    The three editable pages also carry their explicit default crop/revision;
    all other request bodies retain the original Worker contract. With the
    switch off, every page uses the old caller body."""
    monkeypatch.setenv('CONTENT_LAB_GOOD_BOY_CROP_ENABLED', crop_enabled)
    body = _live_worker_pool_body()
    for index, page_id in enumerate([*LISTED_PAGES, UNLISTED_PAGE]):
        candidate = json.loads(json.dumps(body))
        slot = json.loads(candidate["slot_payload_json"])
        slot["page_id"] = page_id
        candidate["slot_payload_json"] = json.dumps(slot, separators=(",", ":"))
        candidate["request"]["page_id"] = page_id
        candidate["request"]["slot_payload_sha256"] = hashlib.sha256(candidate["slot_payload_json"].encode()).hexdigest()
        candidate["request"]["slot_id"] = f"slot:origin-guard-{index}"
        slot["slot_id"] = candidate["request"]["slot_id"]
        if crop_enabled == '1' and page_id in {
                "acct:user6390595910283", "acct:user8696130597870", "acct:user2524162424686"}:
            crop = {**json.loads(candidate["request"]["render_treatment_json"])["clipCrop"], "page_revision": 0}
            candidate["request"]["crop"] = crop
            slot["crop"] = crop
        candidate["slot_payload_json"] = json.dumps(slot, separators=(",", ":"))
        candidate["request"]["slot_payload_sha256"] = hashlib.sha256(candidate["slot_payload_json"].encode()).hexdigest()
        _worker, accepted = _enqueue_as_control_plane(tmp_path / str(index), candidate, f"origin-guard-{index}")
        assert accepted["state"] == "queued", (page_id, accepted)


def test_worker_accepts_catalog_for_every_listed_and_one_unlisted_page(tmp_path):
    _require_node_or_skip()
    # The exact roster guard separately checks membership, including Culture Core.
    assert len(LISTED_PAGES) == 29, LISTED_PAGES
    for page_id in [*LISTED_PAGES, UNLISTED_PAGE]:
        intent, revision = _intent(page_id)
        catalog = build_dossier_ingredient_catalog(page_id, intent, revision)
        if page_id == "acct:culture-core-1":
            assert "ugc-slideshow" in catalog["currentFormatCandidates"]
        path = tmp_path / f"{page_id.replace(':', '_')}.json"
        path.write_text(
            json.dumps(catalog, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
            encoding="utf-8",
        )
        result = subprocess.run(
            ["node", str(RUNNER), str(path)], capture_output=True, text=True,
        )
        assert result.returncode == 0, (
            f"{page_id} REJECTED\nstdout={result.stdout}\nstderr={result.stderr}"
        )
        assert f"ACCEPTED {page_id}" in result.stdout


@pytest.fixture(autouse=True)
def crop_release_enabled(monkeypatch):
    monkeypatch.setenv('CONTENT_LAB_GOOD_BOY_CROP_ENABLED', '1')
