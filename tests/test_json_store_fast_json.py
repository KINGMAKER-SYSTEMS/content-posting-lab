"""atomic_save encodes with orjson and falls back to the stdlib encoder.

The Lab rewrites a 100 MB+ control_plane_jobs.json on every job write, inside
one uvicorn process. Encoding goes through orjson, but the bytes and the
contract stay the stdlib ones: compact UTF-8, unicode kept raw, insertion
order; data orjson refuses (non-str keys, ints beyond 64 bits) still saves via
the stdlib line; datetimes still need ``default``. Decoding is unchanged.
"""

import json

from services.json_store import atomic_save, load_mapping


def _sample_payload():
    return {
        "schema": "content-lab.response.v1",
        "name": "café 🎬 naïve",  # non-ASCII, preserved raw on disk
        "nested": {"jobs": {"cpl-1": {"pageId": "p1", "cuts": [1, 2, 3]}}},
        "counts": [0, -1, 2**62],  # within orjson's 64-bit range: stays on orjson
        "floats": [0.5, -1.25, 1.05],
        "none": None,
        "flags": [True, False],
        "empty": {"d": {}, "l": []},
    }


def test_round_trip_via_atomic_save_and_load_mapping(tmp_path):
    p = tmp_path / "jobs.json"
    payload = _sample_payload()
    atomic_save(p, payload)
    assert load_mapping(p, missing=lambda: {}) == payload


def test_round_trip_bytes_are_stdlib_json(tmp_path):
    p = tmp_path / "jobs.json"
    payload = _sample_payload()
    atomic_save(p, payload)
    # The written bytes must be plain JSON any stdlib reader understands,
    # not something only orjson can read back.
    assert json.loads(p.read_bytes().decode("utf-8")) == payload
    # Compact separators, no ASCII escaping: raw unicode on disk, no spaces.
    raw = p.read_bytes()
    assert b"caf\xc3\xa9" in raw
    assert b", " not in raw



def test_fallback_encode_int_key_and_big_int(tmp_path):
    # Non-str dict keys and ints beyond 64 bits make orjson.dumps raise
    # TypeError; atomic_save must fall back to the stdlib encoder and the
    # result must match a pure-stdlib round trip (stdlib stringifies non-str
    # keys; big ints survive exactly).
    p = tmp_path / "odd.json"
    payload = {1: "int-key", "big": 2**70, "nested": {2: [2**70]}}
    atomic_save(p, payload)
    reference = json.loads(json.dumps(payload))
    assert load_mapping(p, missing=lambda: {}) == reference
    assert json.loads(p.read_bytes().decode("utf-8")) == reference



def test_orjson_and_stdlib_bytes_match_for_a_job_shaped_store(tmp_path):
    p = tmp_path / "jobs.json"
    store = {
        "version": 1,
        "jobs": {f"cpl-{i}": {"jobId": f"cpl-{i}", "status": "completed", "pageId": "p1",
                              "completedAt": "2026-12-10T12:00:00+00:00", "speed": 1.05,
                              "clips": [{"sha256": "a" * 64, "durationMs": 7500, "crop": {"zoom": 1.1}}],
                              "note": "naïve ✓"} for i in range(50)},
        "byIdempotency": {"k": "cpl-1"},
    }
    atomic_save(p, store)
    expected = json.dumps(store, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert p.read_bytes() == expected


def test_a_datetime_still_needs_default_like_the_stdlib_encoder(tmp_path):
    from datetime import datetime, timezone
    import pytest
    when = datetime(2026, 12, 10, tzinfo=timezone.utc)
    with pytest.raises(TypeError):
        atomic_save(tmp_path / "x.json", {"at": when})
    atomic_save(tmp_path / "y.json", {"at": when}, default=str)
    assert json.loads((tmp_path / "y.json").read_text()) == {"at": str(when)}


def _stdlib_bytes(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def test_the_sample_really_goes_through_orjson(tmp_path, monkeypatch):
    """The fast path is what the other tests exercise: with the stdlib encoder
    made to fail, the sample still saves (so it never took the fallback)."""
    import services.json_store as js

    def no_stdlib(*args, **kwargs):
        raise AssertionError("stdlib encoder used")

    monkeypatch.setattr(js.json, "dumps", no_stdlib)
    p = tmp_path / "jobs.json"
    atomic_save(p, _sample_payload())
    assert json.loads(p.read_bytes()) == _sample_payload()


def test_sample_bytes_equal_stdlib(tmp_path):
    p = tmp_path / "jobs.json"
    atomic_save(p, _sample_payload())
    assert p.read_bytes() == _stdlib_bytes(_sample_payload())


def test_nan_and_infinity_keep_their_stdlib_bytes(tmp_path):
    """orjson would write null; a store holding NaN/Infinity is saved by the
    stdlib encoder, byte-identical, and reads back as NaN/Infinity, not None."""
    import math
    p = tmp_path / "jobs.json"
    store = {"jobs": {"a": {"speed": float("nan"), "limits": [float("inf"), -float("inf")], "ok": 1.5}}}
    atomic_save(p, store)
    assert p.read_bytes() == _stdlib_bytes(store)
    back = load_mapping(p, missing=lambda: {})
    assert math.isnan(back["jobs"]["a"]["speed"])
    assert back["jobs"]["a"]["limits"] == [math.inf, -math.inf]


def test_exponent_floats_keep_their_values(tmp_path):
    """orjson spells exponents shorter than stdlib (1e-7 vs 1e-07); the values
    read back identical."""
    p = tmp_path / "jobs.json"
    store = {"f": [1e-07, 1e300, -2.5e-12, 1.05]}
    atomic_save(p, store)
    assert json.loads(p.read_bytes()) == store


def test_saves_and_reads_work_without_orjson(tmp_path, monkeypatch):
    import services.json_store as js
    monkeypatch.setattr(js, "orjson", None)
    p = tmp_path / "jobs.json"
    atomic_save(p, _sample_payload())
    assert p.read_bytes() == _stdlib_bytes(_sample_payload())
    assert load_mapping(p, missing=lambda: {}) == _sample_payload()


def test_nan_inside_dict_and_list_subclasses_and_tuples_keeps_stdlib_bytes(tmp_path):
    """orjson writes dict/list subclasses and tuples too; a NaN inside one must
    not turn into null."""
    import collections

    class Row(list):
        pass

    p = tmp_path / "jobs.json"
    for store in ({"jobs": collections.OrderedDict(a=float("nan"))},
                  {"jobs": Row([1.0, float("inf")])},
                  {"jobs": (0.5, -float("inf"))}):
        atomic_save(p, store)
        assert p.read_bytes() == _stdlib_bytes(store)


def test_nan_returned_by_default_keeps_stdlib_bytes(tmp_path):
    """A value ``default`` turns into something holding NaN is encoded by the
    stdlib line, not written as null by orjson."""
    from datetime import datetime, timezone

    def default(value):
        return {"at": value.isoformat(), "score": float("nan")}

    p = tmp_path / "jobs.json"
    store = {"when": datetime(2026, 12, 10, tzinfo=timezone.utc)}
    atomic_save(p, store, default=default)
    assert p.read_bytes() == json.dumps(store, ensure_ascii=False, default=default,
                                        separators=(",", ":")).encode("utf-8")


def test_self_referencing_list_and_dict_raise_circular_reference_and_release_the_lock(tmp_path):
    """A cycle raises the stdlib's ValueError as before (the scan must not spin),
    the file is untouched, and the path lock is free afterwards."""
    import threading
    from services.json_store import lock_for

    p = tmp_path / "jobs.json"
    atomic_save(p, {"ok": 1})
    before = p.read_bytes()
    loop_list: list = []
    loop_list.append(loop_list)
    loop_dict: dict = {}
    loop_dict["self"] = loop_dict
    for store in ({"jobs": loop_list}, {"jobs": loop_dict}):
        done = []

        def save():
            try:
                with lock_for(p):
                    atomic_save(p, store)
            except ValueError as exc:
                done.append(str(exc))

        worker = threading.Thread(target=save, daemon=True)
        worker.start()
        worker.join(10)
        assert not worker.is_alive(), "save of a cyclic store never returned"
        assert done and "Circular reference" in done[0]
        assert p.read_bytes() == before
        got = lock_for(p).acquire(timeout=1)
        assert got
        lock_for(p).release()


def test_a_shared_sub_object_saves_the_same_bytes(tmp_path):
    shared = {"k": [1, 2.5]}
    store = {"a": shared, "b": shared}
    p = tmp_path / "jobs.json"
    atomic_save(p, store)
    assert p.read_bytes() == _stdlib_bytes(store)
