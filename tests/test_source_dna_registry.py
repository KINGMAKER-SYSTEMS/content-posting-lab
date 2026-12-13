import copy
import json

import pytest

from services.dossier_ingredients import _master_source_options
from services.source_dna_registry import SCHEMA, SourceDnaError, parse_source_dna_manifest


def _manifest():
    return {
        "schema": SCHEMA,
        "libraryId": "dirt-bike-masters-v1",
        "format": "pov-dirt-bike",
        "pageId": "tt-dirt-bike",
        "masters": [{
            "sourceId": "ozark-master-01",
            "sha256": "a" * 64,
            "bytes": 123_456_789,
            "filename": "ozark-master-01.mp4",
            "mimeType": "video/mp4",
            "storageKey": "source-dna/pov-dirt-bike/ozark-master-01.mp4",
            "durationMs": 900_000,
            "sourceOffsetMs": 120_000,
            "provenance": {
                "sourceUrl": "https://source.example/watch/ozark-01",
                "acquiredAt": "2026-08-31T20:00:00Z",
                "authority": "operator-reviewed original footage",
            },
        }],
    }


def _raw(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def test_master_source_requires_immutable_bytes_storage_duration_and_provenance():
    parsed = parse_source_dna_manifest(_raw(_manifest()), "dirt-bike-masters-v1")
    assert parsed.format_slug == "pov-dirt-bike"
    assert parsed.page_id == "tt-dirt-bike"
    assert parsed.masters[0].storage_key == "source-dna/pov-dirt-bike/ozark-master-01.mp4"
    assert parsed.masters[0].duration_ms == 900_000
    assert parsed.masters[0].source_offset_ms == 120_000


@pytest.mark.parametrize("field", ["sourceUrl", "acquiredAt", "authority"])
def test_master_source_rejects_incomplete_traceback(field):
    value = _manifest()
    del value["masters"][0]["provenance"][field]
    with pytest.raises(SourceDnaError):
        parse_source_dna_manifest(_raw(value), "dirt-bike-masters-v1")


def test_derived_cut_shape_cannot_be_mistaken_for_master_source():
    value = _manifest()
    value["masters"][0] = {
        "sha256": "a" * 64,
        "bytes": 123,
        "filename": "already-cut.mp4",
        "railPath": "out/clips/pov-dirt-bike/already-cut.mp4",
    }
    with pytest.raises(SourceDnaError):
        parse_source_dna_manifest(_raw(value), "dirt-bike-masters-v1")


def test_night_core_masters_are_exactly_page_scoped_and_never_cross_offered():
    between_page = "tt-warner-between-the-lines66"
    drive_page = "tt-warner-drivetoclearmymind001"
    between = _master_source_options("pov-night-core", between_page)
    drive = _master_source_options("pov-night-core", drive_page)

    assert [row["pageId"] for row in between] == [between_page]
    assert [row["pageId"] for row in drive] == [drive_page]
    assert between[0]["masters"][0]["sha256"] == (
        "3816ff5c4c79d73eff1694cc21f3644aff18bb68c3a97ca5b8306316feda1314"
    )
    assert drive[0]["masters"][0]["sha256"] == (
        "60eb4ca7b2fff7178d88c3a31e77e805165b1b50eaba32b4aebb71da567f5abf"
    )
    assert between[0]["masters"][0]["sourceOffsetMs"] == 0
    assert drive[0]["masters"][0]["sourceOffsetMs"] == 850_000
    assert _master_source_options("pov-night-core", "tt-warner-other") == []


def test_a_retired_master_is_refused_when_re_added_as_backup_or_extra_primary():
    """Rule #1: a retired master may remain ONLY as a library's single original
    primary (immutable history). Re-adding it as a backup, or beside a new
    primary, must fail closed at parse time so it never becomes cuttable again."""
    import services.source_dna_registry as registry

    v2 = (registry.MANIFEST_DIR / "pov-night-core-between-the-lines66-automation-v2.json").read_bytes()
    base = json.loads(v2)

    def add_retired(role):
        value = json.loads(json.dumps(base))
        row = {**value["masters"][0], "sourceId": f"zz-retired-{role}", "role": role,
               "sha256": "3816ff5c4c79d73eff1694cc21f3644aff18bb68c3a97ca5b8306316feda1314",
               "storageKey": "source-dna/pov-night-core/retired/3816ff5c4c79d73eff1694cc21f3644aff18bb68c3a97ca5b8306316feda1314.mp4"}
        value["masters"].append(row)
        return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()

    for role in ("backup", "primary"):
        with pytest.raises(SourceDnaError, match="retired"):
            parse_source_dna_manifest(add_retired(role), "pov-night-core-between-the-lines66-automation-v2")


@pytest.mark.parametrize("sha", [
    "4f4c6c588965b813d622b8c2f9ea0ce6ecef72f79ba73b7d9b85d17afa6b6e41",  # her-midnight-run
    "4e2a4757bc3999ece85072a1af189308e34c9e6f56679e9618e124a09ee4cb30",  # city.pines
    "d198468ab411b440d8a5592df20425a66f266a2dfb715a46f8d154749549c9da",  # her-midnight-run, earlier master
    "26b306099ba92ec54bcd12a2bb1b40422e45906a8df6acdd51507ed67bcdff02",  # her-midnight-run, earlier master
    "bfdcf82097ec560827c5527256475fdcb283b9b63bb03875ca5d0b6300e2fe2a",  # city.pines, earlier master
])
def test_masters_with_a_burned_in_location_title_are_refused_as_a_backup(sha):
    """These masters come from source videos that burn place names into the
    picture at every stop. They are retired whole, so no committed library may
    add them back."""
    import services.source_dna_registry as registry

    value = json.loads((registry.MANIFEST_DIR / "pov-night-core-between-the-lines66-automation-v2.json").read_bytes())
    value["masters"].append({**value["masters"][0], "sourceId": "zz-retired-backup", "role": "backup",
                             "sha256": sha, "storageKey": f"source-dna/pov-night-core/retired/{sha}.mp4"})
    raw = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with pytest.raises(SourceDnaError, match="retired"):
        parse_source_dna_manifest(raw, "pov-night-core-between-the-lines66-automation-v2")


@pytest.mark.parametrize("sha", [
    "400919d4a86fd2b6631a09268934cd08b739693f298c790a095b72eac407dcba",  # izzyfliessolo, 339 s
    "8dfafbc2385ca61b7a9b35958a3179530ab4159fc0eed720ac411e5e3940f651",  # izzyfliessolo, 600 s
    "fa5a8c630535623d522064721220469f5f7a47038918fbfd2b9d28d431cf94d7",  # izzyfliessolo, 73 s
    "b471c36ef6258e71f7ab7b961dbfd1505f3f55b3b531dfb4646c92f2e155fe20",  # izzyfliessolo, 600 s
])
def test_izzy_masters_with_a_channel_mark_are_refused_as_a_backup(sha):
    """These izzyfliessolo masters keep the "Beautiful World 4K & Film Music"
    channel mark in frame for their whole length. They are retired whole, so no
    committed library may add them back."""
    import services.source_dna_registry as registry

    value = json.loads((registry.MANIFEST_DIR / "pov-night-core-between-the-lines66-automation-v2.json").read_bytes())
    value["masters"].append({**value["masters"][0], "sourceId": "zz-retired-backup", "role": "backup",
                             "sha256": sha, "storageKey": f"source-dna/pov-night-core/retired/{sha}.mp4"})
    raw = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with pytest.raises(SourceDnaError, match="retired"):
        parse_source_dna_manifest(raw, "pov-night-core-between-the-lines66-automation-v2")


def test_a_retired_master_may_remain_as_a_librarys_single_original_primary():
    """The retired old-tt library still parses: its 3816ff5c primary is history,
    never cuttable, because nothing offers or resolves that library any more."""
    from services.source_dna_registry import MANIFEST_DIR, parse_source_dna_manifest
    raw = (MANIFEST_DIR / "pov-night-core-between-the-lines66-v1.json").read_bytes()
    library = parse_source_dna_manifest(raw, "pov-night-core-between-the-lines66-v1")
    assert [m.sha256 for m in library.masters] == [
        "3816ff5c4c79d73eff1694cc21f3644aff18bb68c3a97ca5b8306316feda1314"
    ]


def test_izzy_master_with_a_channel_credit_is_refused_as_a_backup():
    """1db4dbc0 (izzyfliessolo) keeps a "Beautiful World" channel credit in
    frame (burned text). It is retired, so no library may add it back."""
    import services.source_dna_registry as registry

    sha = "1db4dbc05f840be50ccc155f76a3964717b3d826e2229a66cd296e03099221b9"
    value = json.loads((registry.MANIFEST_DIR / "pov-night-core-between-the-lines66-automation-v2.json").read_bytes())
    value["masters"].append({**value["masters"][0], "sourceId": "zz-retired-backup", "role": "backup",
                             "sha256": sha, "storageKey": f"source-dna/pov-night-core/retired/{sha}.mp4"})
    raw = (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with pytest.raises(SourceDnaError, match="retired"):
        parse_source_dna_manifest(raw, "pov-night-core-between-the-lines66-automation-v2")


def test_master_origin_round_trips_when_window_matches_duration_and_offset():
    value = _manifest()
    value["masters"][0]["origin"] = {
        "originSourceId": "1uMmco2zNZc",
        "originStartMs": 120_000,
        "originEndMs": 1_020_000,
    }
    parsed = parse_source_dna_manifest(_raw(value), "dirt-bike-masters-v1")
    assert parsed.masters[0].origin == {
        "originSourceId": "1uMmco2zNZc",
        "originStartMs": 120_000,
        "originEndMs": 1_020_000,
    }


@pytest.mark.parametrize("mutate", [
    lambda o: o.update(originStartMs=0),
    lambda o: o.update(originEndMs=1_200_000),
    lambda o: o.pop("originSourceId"),
])
def test_master_origin_rejects_window_that_diverges_from_master(mutate):
    value = _manifest()
    origin = {
        "originSourceId": "1uMmco2zNZc",
        "originStartMs": 120_000,
        "originEndMs": 1_020_000,
    }
    mutate(origin)
    value["masters"][0]["origin"] = origin
    with pytest.raises(SourceDnaError):
        parse_source_dna_manifest(_raw(value), "dirt-bike-masters-v1")


# ---------------------------------------------------------------------------
# fix4: origin is recorded but must never move the primary library version.
# ---------------------------------------------------------------------------

def _with_origin(value):
    value = copy.deepcopy(value)
    value["masters"][0]["origin"] = {
        "originSourceId": "1uMmco2zNZc",
        "originStartMs": 120_000,
        "originEndMs": 1_020_000,
    }
    return value


def test_primary_version_is_origin_identity_free():
    without = parse_source_dna_manifest(_raw(_manifest()), "dirt-bike-masters-v1")
    with_origin = parse_source_dna_manifest(
        _raw(_with_origin(_manifest())), "dirt-bike-masters-v1",
    )
    assert with_origin.masters[0].origin is not None
    assert with_origin.sha256 == without.sha256


def test_primary_version_origin_is_identity_free_with_a_backup_present():
    value = _manifest()
    value["masters"].append({
        "sourceId": "ozark-master-backup",
        "sha256": "b" * 64,
        "bytes": 10,
        "filename": "ozark-master-backup.mp4",
        "mimeType": "video/mp4",
        "storageKey": "source-dna/pov-dirt-bike/ozark-master-backup.mp4",
        "durationMs": 30_000,
        "sourceOffsetMs": 0,
        "provenance": {
            "sourceUrl": "https://source.example/watch/ozark-backup",
            "acquiredAt": "2026-08-31T20:00:00Z",
            "authority": "operator-reviewed original footage",
        },
        "role": "backup",
    })
    without = parse_source_dna_manifest(_raw(value), "dirt-bike-masters-v1")
    with_origin = parse_source_dna_manifest(
        _raw(_with_origin(value)), "dirt-bike-masters-v1",
    )
    assert with_origin.masters[0].origin is not None
    assert with_origin.sha256 == without.sha256
