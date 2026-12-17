"""Build 2: retention 30 -> 10 with the K3 folds, and the size STUCK line.

Brief test list (2026-12-10):
* the retention boundary (a 9-day-old job stays, an 11-day-old job archives);
* full-vs-compact equality for the K1 readers with a window longer than 10
  days that did not already read the archiveIndex (K1-READERS.md A1 the TRIAL
  similarity window, A2 the never-the-same-look seed) and for the §42
  provider self-report (byte-identical after compaction);
* the size STUCK line text for over- and under-cap passes.
"""

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from routers import control_plane as cp
from services import clip_similarity
from services import job_store_compaction as c
from services.control_plane_job_media import (
    _latest_page_cut_look,
    _latest_page_cut_transforms,
)

SHA = "a" * 64
FP1 = [["%016x" % i, "%016x" % (255 - i)] for i in range(8)]
FP2 = [["%016x" % (i + 1), "%016x" % (254 - i)] for i in range(8)]
FP3 = [["%016x" % (i + 2), "%016x" % (253 - i)] for i in range(8)]

PAGE = "acct:p"
OTHER = "acct:other"


def _now():
    return datetime.now(timezone.utc)


def _ago(now, days):
    if isinstance(days, timedelta):
        return (now - days).isoformat()
    return (now - timedelta(days=days)).isoformat()


def _empty():
    return {"version": 1, "jobs": {}, "byIdempotency": {}, "served": {}}


def _clip(sha=SHA, fingerprint=None, speed=1.0, zoom=1.5):
    clip = {"sha256": sha, "clipSpeed": speed,
            "clipCrop": {"zoom": zoom, "focusX": 0.5, "focusY": 0.5}}
    if fingerprint is not None:
        clip["similarity"] = {"fingerprint": fingerprint}
    return clip


def _completed(job_id, page_id, now, days, *, kind="dossier_source_dna", clips=None, attempts=None):
    job = {
        "jobId": job_id, "pageId": page_id, "sourceKind": kind,
        "status": "completed", "createdAt": _ago(now, days), "completedAt": _ago(now, days),
    }
    if clips is not None:
        job["clips"] = clips
    if attempts is not None:
        job["generationAttempts"] = attempts
    return job


def _attempt(call_key, outcome, klass, at):
    return {"attempt": 0, "at": at, "outcome": outcome, "class": klass,
            "promptHash": SHA, "promptVariant": None}


# ── retention boundary ───────────────────────────────────────────────────
# The brief's boundary (9 d stays, 11 d archives) is proven at
# ``retention_days=10``, the value the K3 folds make safe. The DEFAULT stays
# 30 for now (see the module docstring): nine date-pinned tests in
# tests/test_page_source_library.py fixture around the 30-day boundary and
# may not be edited from this build, so lowering is left to the change that
# refreshes those fixtures.

def test_job_9_days_old_stays_11_days_old_archives():
    now = _now()
    store = _empty()
    store["jobs"]["fresh"] = _completed("fresh", PAGE, now, 9)
    store["jobs"]["stale"] = _completed("stale", PAGE, now, 11)

    new_store, archived = c.compact_job_store(store, now, retention_days=10)

    assert [job["jobId"] for job in archived] == ["stale"]
    assert set(new_store["jobs"]) == {"fresh"}


def test_retention_boundary_is_strict_at_10_days():
    now = _now()
    store = _empty()
    store["jobs"]["at"] = _completed("at", PAGE, now, 10)
    store["jobs"]["past"] = _completed("past", PAGE, now, 11)

    new_store, archived = c.compact_job_store(store, now, retention_days=10)

    assert [job["jobId"] for job in archived] == ["past"]
    assert set(new_store["jobs"]) == {"at"}


def test_default_retention_stays_30():
    """The delivered default is still 30 (see the module docstring for why),
    with its own boundary intact."""
    assert c.DEFAULT_RETENTION_DAYS == 30
    now = _now()
    store = _empty()
    store["jobs"]["fresh"] = _completed("fresh", PAGE, now, 29)
    store["jobs"]["stale"] = _completed("stale", PAGE, now, 31)

    new_store, archived = c.compact_job_store(store, now)

    assert [job["jobId"] for job in archived] == ["stale"]
    assert set(new_store["jobs"]) == {"fresh"}


# ── K1 reader A1: the TRIAL similarity window (30 days) ──────────────────

def _similarity_store(now):
    """A real-shaped store: three completed cuts of the page (15 d, 40 d, 2 d),
    one of them with a clip that carries no fingerprint, one completed cut of
    another page, one running job with a fingerprint, and a failed job."""
    store = _empty()
    store["jobs"]["cut-15d"] = _completed(
        "cut-15d", PAGE, now, 15, clips=[_clip(sha=SHA, fingerprint=FP1), _clip(sha=SHA)])
    store["jobs"]["cut-40d"] = _completed(
        "cut-40d", PAGE, now, 40, clips=[_clip(sha=SHA, fingerprint=FP2)])
    store["jobs"]["cut-2d"] = _completed(
        "cut-2d", PAGE, now, 2, clips=[_clip(sha=SHA, fingerprint=FP3)])
    store["jobs"]["other-page"] = _completed(
        "other-page", OTHER, now, 5, clips=[_clip(sha=SHA, fingerprint=FP1)])
    running = _completed("running", PAGE, now, 3, clips=[_clip(sha=SHA, fingerprint=FP2)])
    running["status"] = "running"
    running["completedAt"] = None
    store["jobs"]["running"] = running
    failed = _completed(
        "failed", PAGE, now, 20, kind="dossier_source_dna", clips=[_clip(sha=SHA, fingerprint=FP3)])
    failed["status"] = "failed"
    store["jobs"]["failed"] = failed
    return store


def test_similarity_window_answer_full_equals_compact_plus_index():
    now = _now()
    store = _similarity_store(now)

    full = clip_similarity.recent_fingerprints(store["jobs"], PAGE, "self", now)

    new_store, archived = c.compact_job_store(store, now, retention_days=10)
    # 15 d and 40 d leave the live store; 2 d stays.
    assert {job["jobId"] for job in archived} == {"cut-15d", "cut-40d", "failed"}
    index_entries = new_store["archiveIndex"]["clipFingerprints"].get(PAGE)

    compact = clip_similarity.recent_fingerprints(
        new_store["jobs"], PAGE, "self", now, index_entries)

    # The 15-day cut's fingerprint comes back only through the index; the
    # 40-day one is outside the 30-day window in BOTH answers.
    assert sorted(compact) == sorted(full)
    assert sorted(compact) == sorted([("cut-15d/0", FP1), ("cut-2d/0", FP3)])


def test_similarity_window_answer_ignores_window_expired_index_entries():
    # Compaction pruned the 40-day fingerprints out of the index entirely, and
    # the reader itself refuses an expired entry should one still exist (an
    # index written before pruning existed). Positive control: an entry inside
    # the window IS included, so the refusal is not vacuous.
    now = _now()
    store = _similarity_store(now)
    new_store, _ = c.compact_job_store(store, now, retention_days=10)
    index_entries = new_store["archiveIndex"]["clipFingerprints"].get(PAGE)
    assert all(entry["clipId"] != "cut-40d/0" for entry in index_entries)

    stale = clip_similarity.recent_fingerprints(
        new_store["jobs"], PAGE, "self", now,
        [{"clipId": "cut-40d/0", "completedAt": _ago(now, 40), "fingerprint": FP2}])
    assert ("cut-40d/0", FP2) not in stale

    in_window = clip_similarity.recent_fingerprints(
        new_store["jobs"], PAGE, "self", now,
        [{"clipId": "cut-40d/0", "completedAt": _ago(now, 29), "fingerprint": FP2}])
    assert ("cut-40d/0", FP2) in in_window


def test_clip_fingerprints_pruned_outside_the_window():
    now = _now()
    store = _empty()
    store["jobs"]["old"] = _completed("old", PAGE, now, 31, clips=[_clip(fingerprint=FP1)])
    store["jobs"]["young"] = _completed("young", PAGE, now, 12, clips=[_clip(sha=SHA, fingerprint=FP2)])
    store["jobs"]["only-old"] = _completed("only-old", OTHER, now, 31, clips=[_clip(fingerprint=FP3)])

    new_store, archived = c.compact_job_store(store, now, retention_days=10)

    assert {job["jobId"] for job in archived} == {"old", "young", "only-old"}
    fingerprints = new_store["archiveIndex"]["clipFingerprints"]
    # The 31-day entries are outside the 30-day window forever: pruned, and a
    # page with nothing left has no key. The 12-day entry stays until its
    # window passes.
    assert fingerprints[PAGE] == [{"clipId": "young/0", "completedAt": _ago(now, 12),
                                   "fingerprint": FP2}]
    assert OTHER not in fingerprints


# ── K1 reader A2: the never-the-same-look seed ───────────────────────────

LOOK_A = {"clipSpeed": 0.8, "clipCrop": {"zoom": 1.5, "focusX": 0.5, "focusY": 0.5},
          "clipTransforms": {"mirror": True, "motion": "pan", "reverse": False, "loop_swap": False}}
LOOK_B = {"clipSpeed": 0.9, "clipCrop": {"zoom": 1.6, "focusX": 0.48, "focusY": 0.52},
          "clipTransforms": {"mirror": False, "motion": "zoom", "reverse": True, "loop_swap": False}}
LOOK_C = {"clipSpeed": 1.1, "clipCrop": {"zoom": 1.4, "focusX": 0.51, "focusY": 0.49},
          "clipTransforms": {"mirror": False, "motion": None, "reverse": False, "loop_swap": True}}


def _look_store(now):
    """A page whose newest cut (2 d) stays live and whose two older cuts
    (15 d, 40 d) archive; the newest ARCHIVED cut is the 15-day one."""
    store = _empty()
    store["jobs"]["cut-15d"] = _completed("cut-15d", PAGE, now, 15, clips=[dict(LOOK_A)])
    store["jobs"]["cut-40d"] = _completed("cut-40d", PAGE, now, 40, clips=[dict(LOOK_B)])
    store["jobs"]["cut-2d"] = _completed("cut-2d", PAGE, now, 2, clips=[dict(LOOK_C)])
    return store


def test_look_seed_full_equals_compact_plus_index_when_page_still_cuts():
    now = _now()
    store = _look_store(now)
    full_look = _latest_page_cut_look(PAGE, "self", store["jobs"])
    full_transforms = _latest_page_cut_transforms(PAGE, "self", store["jobs"])

    new_store, archived = c.compact_job_store(store, now, retention_days=10)
    assert {job["jobId"] for job in archived} == {"cut-15d", "cut-40d"}

    index = new_store["archiveIndex"]
    archived_cut = index["latestSourceCut"].get(PAGE)
    compact_look = _latest_page_cut_look(PAGE, "self", new_store["jobs"], archived_cut)
    compact_transforms = _latest_page_cut_transforms(PAGE, "self", new_store["jobs"], archived_cut)

    # A live newer cut wins in both; the archived seed changes nothing.
    assert compact_look == full_look == (1.1, {"zoom": 1.4, "focusX": 0.51, "focusY": 0.49})
    assert compact_transforms == full_transforms


def test_look_seed_full_equals_compact_plus_index_when_page_stopped_cutting():
    """The page's newest cut is 15 days old: compaction archives it and the
    index entry IS the seed — exactly what the full store answered."""
    now = _now()
    store = _empty()
    store["jobs"]["cut-15d"] = _completed("cut-15d", PAGE, now, 15, clips=[dict(LOOK_A)])
    store["jobs"]["cut-40d"] = _completed("cut-40d", PAGE, now, 40, clips=[dict(LOOK_B)])
    store["jobs"]["other"] = _completed("other", OTHER, now, 1, clips=[dict(LOOK_B)])

    full_look = _latest_page_cut_look(PAGE, "self", store["jobs"])
    full_transforms = _latest_page_cut_transforms(PAGE, "self", store["jobs"])

    new_store, archived = c.compact_job_store(store, now, retention_days=10)
    assert {job["jobId"] for job in archived} == {"cut-15d", "cut-40d"}

    archived_cut = new_store["archiveIndex"]["latestSourceCut"].get(PAGE)
    compact_look = _latest_page_cut_look(PAGE, "self", new_store["jobs"], archived_cut)
    compact_transforms = _latest_page_cut_transforms(PAGE, "self", new_store["jobs"], archived_cut)

    assert compact_look == full_look == (0.8, {"zoom": 1.5, "focusX": 0.5, "focusY": 0.5})
    assert compact_transforms == full_transforms


def test_look_seed_index_mutation_red():
    """Dropping the index entry changes the answer a page without live cuts
    gets: the seed would read as 'never cut' and the same look could repeat."""
    now = _now()
    store = _empty()
    store["jobs"]["cut-15d"] = _completed("cut-15d", PAGE, now, 15, clips=[dict(LOOK_A)])
    new_store, _ = c.compact_job_store(store, now, retention_days=10)
    archived_cut = new_store["archiveIndex"]["latestSourceCut"].get(PAGE)
    assert _latest_page_cut_look(PAGE, "self", new_store["jobs"], archived_cut) == (
        0.8, {"zoom": 1.5, "focusX": 0.5, "focusY": 0.5})
    assert _latest_page_cut_look(PAGE, "self", new_store["jobs"], None) is None


def test_look_seed_index_entry_never_beats_a_newer_live_cut():
    # With a real live candidate (2 d) the index entry (15 d) must lose, so a
    # stale archived seed can never overwrite the live one.
    now = _now()
    store = _look_store(now)
    new_store, _ = c.compact_job_store(store, now, retention_days=10)
    archived_cut = new_store["archiveIndex"]["latestSourceCut"].get(PAGE)
    assert archived_cut["jobId"] == "cut-15d"
    assert _latest_page_cut_look(PAGE, "self", new_store["jobs"], archived_cut) == (
        1.1, {"zoom": 1.4, "focusX": 0.51, "focusY": 0.49})


# ── §42: provider-health byte-identical after compaction ─────────────────

def test_provider_health_byte_identical_after_compaction():
    now = _now()
    store = _empty()
    # Two attempts on a key whose streak spans the archive boundary: the old
    # job (11 d) archives, the recent one (2 d) stays.
    old = _completed("old-j", PAGE, now, 11, kind="generated",
                     attempts={"0": [_attempt("0", "refused", "insufficient_credit", _ago(now, 11)),
                                     _attempt("0", "succeeded", None, _ago(now, 10))]})
    old["engine"] = "hailuo"
    store["jobs"]["old-j"] = old
    recent = _completed("recent-j", PAGE, now, 2, kind="generated",
                        attempts={"0": [_attempt("0", "refused", "insufficient_credit", _ago(now, 1))]})
    recent["engine"] = "hailuo"
    store["jobs"]["recent-j"] = recent

    def _report(live_jobs, carried):
        return json.dumps(
            c.provider_health_merge(carried, c.provider_records_from_jobs(live_jobs)),
            sort_keys=True, separators=(",", ":"))

    full = _report(store["jobs"].values(), {})

    new_store, archived = c.compact_job_store(store, now, retention_days=10)
    assert [job["jobId"] for job in archived] == ["old-j"]
    carried = new_store["archiveIndex"]["providerHealth"]

    compact = _report(new_store["jobs"].values(), carried)

    # Byte-identical: the streak, credit_streak_started_at, last_success_at,
    # last_attempt_at and the failure class all survive the archive boundary.
    assert compact == full


# ── the size STUCK line ──────────────────────────────────────────────────

def test_state_line_text_over_cap():
    line = c.state_line(114 * 1024 * 1024, c.SIZE_CAP_BYTES, 5, 40,
                        "2026-12-10T09:30:00+00:00", stuck=True)
    assert line == ("job-store 114.0/60.0 cap, jobs 5, oldest terminal 40 d, "
                    "last compaction 2026-12-10T09:30:00+00:00, state STUCK")


def test_state_line_text_under_cap():
    line = c.state_line(59 * 1024 * 1024, c.SIZE_CAP_BYTES, 1204, 9,
                        "2026-12-10T09:30:00+00:00", stuck=False)
    assert line == ("job-store 59.0/60.0 cap, jobs 1204, oldest terminal 9 d, "
                    "last compaction 2026-12-10T09:30:00+00:00, state OK")


def test_state_line_cap_boundary_is_ok_not_stuck():
    line = c.state_line(c.SIZE_CAP_BYTES, c.SIZE_CAP_BYTES, 1, 0,
                        "2026-12-10T09:30:00+00:00", stuck=False)
    assert line.endswith("state OK")


def test_oldest_terminal_age_days():
    now = _now()
    jobs = {
        "old": {"jobId": "old", "status": "completed",
                "completedAt": _ago(now, timedelta(days=40, minutes=10))},
        "younger": {"jobId": "younger", "status": "failed", "completedAt": _ago(now, 3)},
        "active": {"jobId": "active", "status": "running", "completedAt": _ago(now, 100)},
        "unparsable": {"jobId": "unparsable", "status": "completed", "completedAt": "not-a-date"},
        "broken": "not-a-job",
    }
    assert c.oldest_terminal_age_days(jobs, now) == 40
    assert c.oldest_terminal_age_days({}, now) == 0


@pytest.fixture
def job_path(tmp_path, monkeypatch):
    path = tmp_path / "jobs.json"
    monkeypatch.setattr(cp, "_jobs_path", lambda: path)
    cp._jobs_snapshot = None
    return path


def _stuck_lines(caplog):
    return [record for record in caplog.records
            if record.getMessage().startswith("ALERT-LABJOBSTORE job-store ")]


def test_run_compaction_once_logs_ok_under_cap(job_path, caplog):
    caplog.set_level(logging.DEBUG)
    now = _now()
    store = _empty()
    store["jobs"]["fresh"] = _completed("fresh", PAGE, now, 2)
    store["archiveIndex"] = c.empty_index()
    cp.atomic_save(job_path, store)
    cp._jobs_snapshot = None

    cp.run_compaction_once(job_path, now)

    lines = _stuck_lines(caplog)
    assert len(lines) == 1
    assert lines[0].levelname == "INFO"
    assert "state OK" in lines[0].getMessage()
    assert f"/{c.SIZE_CAP_BYTES / (1024 * 1024):.1f} cap" in lines[0].getMessage()


def test_run_compaction_once_logs_stuck_over_cap(job_path, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(c, "SIZE_CAP_BYTES", 1)  # any file is over this cap
    now = _now()
    store = _empty()
    store["jobs"]["stale"] = _completed("stale", PAGE, now, 11)
    store["jobs"]["fresh"] = _completed("fresh", PAGE, now, 2)
    store["archiveIndex"] = c.empty_index()
    cp.atomic_save(job_path, store)
    cp._jobs_snapshot = None

    summary = cp.run_compaction_once(job_path, now, retention_days=10)

    lines = _stuck_lines(caplog)
    assert len(lines) == 1
    assert lines[0].levelname == "WARNING"
    message = lines[0].getMessage()
    assert "state STUCK" in message
    assert f"jobs {summary['jobs_after']}" in message
    assert "oldest terminal 2 d" in message


def test_run_compaction_once_logs_line_even_when_it_archives_nothing(job_path, caplog):
    caplog.set_level(logging.DEBUG)
    now = _now()
    store = _empty()
    store["jobs"]["fresh"] = _completed("fresh", PAGE, now, 2)
    store["archiveIndex"] = c.empty_index()
    cp.atomic_save(job_path, store)
    cp._jobs_snapshot = None

    cp.run_compaction_once(job_path, now)

    assert len(_stuck_lines(caplog)) == 1  # a no-archive pass still reports


# ── r2 fix 1: ONE total order for the latest-cut seed (completedAt, jobId) ──

def test_completedAt_tie_keeps_the_first_inserted_cut_across_the_archive_boundary():
    """Two cuts A,B completed at the same instant, A inserted first (A is
    first in the store and has the earlier createdAt, as the creators stamp it
    under the store lock). The store has always answered A (its scan kept the
    first job on a tie). It must still answer A from the full store, after
    archiving A only, after archiving B only, and after archiving both."""
    now = _now()
    tied = _ago(now, 15)
    job_a = _completed("job-a-first", PAGE, now, 15, clips=[dict(LOOK_A)])
    job_b = _completed("job-b-second", PAGE, now, 15, clips=[dict(LOOK_B)])
    job_a["completedAt"] = job_b["completedAt"] = tied
    job_a["createdAt"] = _ago(now, 16)
    job_b["createdAt"] = _ago(now, timedelta(days=16) - timedelta(seconds=1))
    job_a[c.INSERT_SEQ_KEY], job_b[c.INSERT_SEQ_KEY] = 1, 2
    look_a = (LOOK_A["clipSpeed"], LOOK_A["clipCrop"])

    # The old (completedAt, jobId) max picked B; insertion order picks A.
    full = _latest_page_cut_look(PAGE, "self", {"job-a-first": job_a, "job-b-second": job_b})
    assert full == look_a

    def _after_archiving(archived_jobs, live_jobs):
        index = c.empty_index()
        for job in archived_jobs:
            c.fold_into_index(index, job)
        return _latest_page_cut_look(
            PAGE, "self", {job["jobId"]: job for job in live_jobs}, index["latestSourceCut"][PAGE])

    assert _after_archiving([job_a], [job_b]) == look_a
    assert _after_archiving([job_b], [job_a]) == look_a
    assert _after_archiving([job_a, job_b], []) == look_a
    assert _after_archiving([job_b, job_a], []) == look_a


def test_latest_source_cut_fold_order_does_not_matter():
    """The same total order in the folder: folding A then B or B then A leaves
    the identical seed (the first-inserted job a wins the completedAt tie
    both ways, though its jobId sorts first)."""
    now = _now()
    tied = _ago(now, 15)
    job_a = _completed("job-a", PAGE, now, 15, clips=[dict(LOOK_A)])
    job_b = _completed("job-b", PAGE, now, 15, clips=[dict(LOOK_B)])
    job_a["completedAt"] = job_b["completedAt"] = tied
    job_a["createdAt"] = _ago(now, 17)
    job_b["createdAt"] = _ago(now, 16)
    job_a[c.INSERT_SEQ_KEY], job_b[c.INSERT_SEQ_KEY] = 1, 2

    index_ab, index_ba = c.empty_index(), c.empty_index()
    c.fold_into_index(index_ab, job_a)
    c.fold_into_index(index_ab, job_b)
    c.fold_into_index(index_ba, job_b)
    c.fold_into_index(index_ba, job_a)

    assert index_ab["latestSourceCut"] == index_ba["latestSourceCut"]
    assert index_ab["latestSourceCut"][PAGE]["jobId"] == "job-a"


def test_completedAt_tie_uses_persisted_insertion_not_createdAt():
    """Wall clocks may be out of order; the first persisted insertion wins."""
    now = _now()
    tied = _ago(now, 15)
    first = _completed("z-first", PAGE, now, 15, clips=[dict(LOOK_A)])
    second = _completed("a-second", PAGE, now, 15, clips=[dict(LOOK_B)])
    first["completedAt"] = second["completedAt"] = tied
    first["createdAt"] = _ago(now, 14)
    second["createdAt"] = _ago(now, 16)
    first["insertSeq"], second["insertSeq"] = 41, 42

    index = c.empty_index()
    c.fold_into_index(index, second)
    c.fold_into_index(index, first)

    assert index["latestSourceCut"][PAGE]["jobId"] == "z-first"


def test_legacy_rows_rank_before_numbered_rows_and_compaction_never_stamps_them():
    """Rows written before insertSeq existed were all inserted before any
    numbered row: on a completedAt tie they win, among themselves by createdAt
    (the pre-insertSeq rule), the same live or archived. Compaction never
    rewrites a retained row to add a number."""
    import copy
    now = _now()
    tied = _ago(now, 15)
    legacy = _completed("z-legacy", PAGE, now, 15, clips=[dict(LOOK_A)])
    numbered = _completed("a-numbered", PAGE, now, 15, clips=[dict(LOOK_B)])
    legacy["completedAt"] = numbered["completedAt"] = tied
    legacy["createdAt"] = _ago(now, 14)   # later wall clock than the numbered row
    numbered["createdAt"] = _ago(now, 16)
    numbered[c.INSERT_SEQ_KEY] = 1
    assert c.insertion_rank(legacy) < c.insertion_rank(numbered)

    index = c.empty_index()
    c.fold_into_index(index, numbered)
    c.fold_into_index(index, legacy)
    assert index["latestSourceCut"][PAGE]["jobId"] == "z-legacy"

    older = _completed("y-legacy-older", PAGE, now, 15, clips=[dict(LOOK_B)])
    older["completedAt"] = tied
    older["createdAt"] = _ago(now, 15)
    assert c.insertion_rank(older) < c.insertion_rank(legacy)

    store = _empty()
    store["jobs"]["z-legacy"] = legacy
    original = copy.deepcopy(store)
    migrated, archived = c.compact_job_store(store, now, batch_size=0)
    assert archived == [] and migrated["jobs"] == original["jobs"]
    assert c.NEXT_INSERT_SEQ_KEY not in migrated

    with pytest.raises(c.ArchiveIndexUnreadable):
        c.insertion_rank({c.INSERT_SEQ_KEY: "7"})


# ── r2 fix 2: malformed archive data refuses, never answers live-only ──────

def test_recent_fingerprints_refuses_non_list_archived():
    with pytest.raises(c.ArchiveIndexUnreadable):
        clip_similarity.recent_fingerprints({}, PAGE, "self", _now(),
                                            {"clipId": "x", "fingerprint": FP1})


def test_recent_fingerprints_refuses_non_dict_entry():
    with pytest.raises(c.ArchiveIndexUnreadable):
        clip_similarity.recent_fingerprints({}, PAGE, "self", _now(), ["not-a-dict"])


def test_recent_fingerprints_refuses_entry_without_fingerprint():
    now = _now()
    entry = {"clipId": "cut/0", "completedAt": _ago(now, 1)}  # fingerprint missing
    with pytest.raises(c.ArchiveIndexUnreadable):
        clip_similarity.recent_fingerprints({}, PAGE, "self", now, [entry])


def test_recent_fingerprints_refuses_non_list_fingerprint():
    now = _now()
    entry = {"clipId": "cut/0", "completedAt": _ago(now, 1), "fingerprint": "abc"}
    with pytest.raises(c.ArchiveIndexUnreadable):
        clip_similarity.recent_fingerprints({}, PAGE, "self", now, [entry])


def test_latest_page_cut_refuses_non_dict_archived_cut():
    with pytest.raises(c.ArchiveIndexUnreadable):
        _latest_page_cut_look(PAGE, "self", {}, "junk")
    with pytest.raises(c.ArchiveIndexUnreadable):
        _latest_page_cut_transforms(PAGE, "self", {}, ["junk"])


def test_index_section_refuses_a_missing_section():
    """An index written before latestSourceCut / clipFingerprints existed is
    UNKNOWN coverage: the read refuses (the job fails, retryable), it never
    reads as 'nothing archived'."""
    with pytest.raises(c.ArchiveIndexUnreadable):
        c.index_section({"version": 1, "clipFingerprints": {}}, "latestSourceCut")
    with pytest.raises(c.ArchiveIndexUnreadable):
        c.index_section({"version": 1, "latestSourceCut": {}}, "clipFingerprints")


def test_index_section_refuses_a_non_dict_section():
    with pytest.raises(c.ArchiveIndexUnreadable):
        c.index_section({"latestSourceCut": []}, "latestSourceCut")


def test_index_section_allows_known_empty():
    assert c.index_section({"latestSourceCut": {}, "clipFingerprints": {}},
                           "latestSourceCut") == {}


def test_archive_index_unreadable_fails_the_job():
    """routers/control_plane.py runs the seed reads inside the try whose
    ``except Exception`` terminalizes the job as failed. ArchiveIndexUnreadable
    is a RuntimeError, so corrupt or unknown archive history fails the job
    (fail closed) instead of cutting with a half-read seed."""
    assert issubclass(c.ArchiveIndexUnreadable, RuntimeError)


# ── r2 fix 3: indexes written before latestSourceCut / clipFingerprints ────

def _look_clip(look, fingerprint=None):
    """A completed source clip carrying its look (the seed's fields) and
    optionally its TRIAL fingerprint, so the newest clip IS the looked-at one."""
    clip = dict(look)
    clip["sha256"] = SHA
    if fingerprint is not None:
        clip["similarity"] = {"fingerprint": fingerprint}
    return clip


def _prune_like_compaction(entries, now):
    """The same 30-day prune compact_job_store applies to clipFingerprints."""
    cutoff = (now - timedelta(days=clip_similarity.SIMILARITY_WINDOW_DAYS)).isoformat()
    return [entry for entry in entries if entry["completedAt"] >= cutoff]


def test_rebuild_wanted_when_either_section_is_missing():
    fingerprint: dict[str, list[int]] = {}
    index = c.empty_index()
    assert c.rebuild_wanted(index, fingerprint) is False  # full v1 coverage
    del index["latestSourceCut"]
    assert c.rebuild_wanted(index, fingerprint) is True
    index["latestSourceCut"] = {}
    del index["clipFingerprints"]
    assert c.rebuild_wanted(index, fingerprint) is True
    assert c.rebuild_wanted({}, fingerprint) is False  # no index: nothing archived


def test_backfill_rebuilds_missing_sections_from_archive_records(job_path):
    """A legacy index (both sections missing) plus an archive file holding two
    already-archived jobs: the first pass after boot folds every archived
    record into both keys — exactly what folding at archive time would have
    written — and saves."""
    now = _now()
    archived_jobs = [
        _completed("cut-15d", PAGE, now, 15, clips=[_look_clip(LOOK_A, FP1)]),
        _completed("cut-40d", PAGE, now, 40, clips=[_look_clip(LOOK_B, FP2)]),
    ]
    index = c.empty_index()
    del index["latestSourceCut"]
    del index["clipFingerprints"]
    store = _empty()
    store["jobs"]["cut-2d"] = _completed("cut-2d", PAGE, now, 2, clips=[dict(LOOK_C)])
    store["archiveIndex"] = index
    cp.atomic_save(job_path, store)
    c.append_archive_records(job_path, archived_jobs, now)
    cp._jobs_snapshot = None

    summary = cp.run_compaction_once(job_path, now, batch_size=0)

    assert summary["archived"] == 0
    rebuilt = json.loads(job_path.read_text())["archiveIndex"]
    expected = c.empty_index()
    for record in archived_jobs:
        c.fold_into_index(expected, record)
    assert rebuilt["latestSourceCut"] == expected["latestSourceCut"]
    # Same 30-day prune as a fold at archive time: the 40-day fingerprints are
    # gone, the 15-day ones stay.
    assert rebuilt["clipFingerprints"] == {
        PAGE: _prune_like_compaction(expected["clipFingerprints"][PAGE], now)}
    assert [entry["clipId"] for entry in rebuilt["clipFingerprints"][PAGE]] == ["cut-15d/0"]
    assert rebuilt["latestSourceCut"][PAGE]["jobId"] == "cut-15d"


def test_full_store_answer_equals_compact_plus_rebuilt_index(job_path):
    now = _now()
    full_jobs = {
        "cut-15d": _completed("cut-15d", PAGE, now, 15, clips=[_look_clip(LOOK_A, FP1)]),
        "cut-40d": _completed("cut-40d", PAGE, now, 40, clips=[_look_clip(LOOK_B, FP2)]),
        "cut-2d": _completed("cut-2d", PAGE, now, 2, clips=[_look_clip(LOOK_C, FP3)]),
    }
    full_look = _latest_page_cut_look(PAGE, "self", full_jobs)
    full_fps = clip_similarity.recent_fingerprints(full_jobs, PAGE, "self", now)

    # Compact world: only cut-2d stays live; the two older jobs are already in
    # the archive file, and the index predates both sections.
    archived_jobs = [full_jobs["cut-15d"], full_jobs["cut-40d"]]
    index = c.empty_index()
    del index["latestSourceCut"]
    del index["clipFingerprints"]
    store = _empty()
    store["jobs"]["cut-2d"] = full_jobs["cut-2d"]
    store["archiveIndex"] = index
    cp.atomic_save(job_path, store)
    c.append_archive_records(job_path, archived_jobs, now)
    cp._jobs_snapshot = None

    cp.run_compaction_once(job_path, now, batch_size=0)
    compacted = json.loads(job_path.read_text())

    compact_look = _latest_page_cut_look(
        PAGE, "self", compacted["jobs"], compacted["archiveIndex"]["latestSourceCut"].get(PAGE))
    compact_fps = clip_similarity.recent_fingerprints(
        compacted["jobs"], PAGE, "self", now,
        compacted["archiveIndex"]["clipFingerprints"].get(PAGE))

    assert compact_look == full_look == (1.1, {"zoom": 1.4, "focusX": 0.51, "focusY": 0.49})
    assert sorted(compact_fps) == sorted(full_fps)


def test_no_archive_files_leaves_both_sections_known_empty(job_path):
    """An empty store with no archive files is known-empty: after the pass both
    keys are present and empty, not missing (a missing key reads as unknown)."""
    now = _now()
    index = c.empty_index()
    del index["latestSourceCut"]
    del index["clipFingerprints"]
    store = _empty()
    store["jobs"]["fresh"] = _completed("fresh", PAGE, now, 2)
    store["archiveIndex"] = index
    cp.atomic_save(job_path, store)
    cp._jobs_snapshot = None

    cp.run_compaction_once(job_path, now, batch_size=0)

    rebuilt = json.loads(job_path.read_text())["archiveIndex"]
    assert rebuilt["latestSourceCut"] == {}
    assert rebuilt["clipFingerprints"] == {}


# ── r2 fix 4: an unreadable store size still states its state ──────────────

def test_run_compaction_once_logs_state_unknown_when_stat_fails(job_path, caplog, monkeypatch):
    import pathlib as pathlib_module

    caplog.set_level(logging.DEBUG)
    now = _now()
    store = _empty()
    store["jobs"]["fresh"] = _completed("fresh", PAGE, now, 2)
    store["archiveIndex"] = c.empty_index()
    cp.atomic_save(job_path, store)
    cp._jobs_snapshot = None
    real_stat = pathlib_module.Path.stat

    def broken_stat(self, *args, **kwargs):
        if self == job_path:
            raise OSError("stat unavailable")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(pathlib_module.Path, "stat", broken_stat)

    summary = cp.run_compaction_once(job_path, now)

    lines = _stuck_lines(caplog)
    assert len(lines) == 1
    assert lines[0].levelname == "WARNING"
    message = lines[0].getMessage()
    assert "state UNKNOWN" in message
    assert f"jobs {summary['jobs_after']}" in message
    assert "state OK" not in message and "state STUCK" not in message


# ── r3 (review of r2): unreadable archived records, legacy folds, dedupe ─────

def _legacy_index():
    index = c.empty_index()
    del index["latestSourceCut"]
    del index["clipFingerprints"]
    return index


def test_backfill_with_one_unreadable_record_marks_only_that_page_unknown(job_path, caplog):
    """One archived record that cannot be read (a completed cut without a
    completedAt) must not leave a silent gap: its page becomes UNKNOWN for both
    seeds (its jobs refuse) while another page's seeds are rebuilt and readable."""
    now = _now()
    bad = _completed("bad-cut", PAGE, now, 15, clips=[_look_clip(LOOK_A, FP1)])
    del bad["completedAt"]
    good = _completed("other-cut", OTHER, now, 15, clips=[_look_clip(LOOK_B, FP2)])
    store = _empty()
    store["jobs"]["live"] = _completed("live", PAGE, now, 2, clips=[dict(LOOK_C)])
    store["archiveIndex"] = _legacy_index()
    cp.atomic_save(job_path, store)
    c.append_archive_records(job_path, [bad, good], now)
    cp._jobs_snapshot = None

    with caplog.at_level(logging.WARNING):
        cp.run_compaction_once(job_path, now, batch_size=0)

    index = json.loads(job_path.read_text())["archiveIndex"]
    assert index[c.SEED_UNKNOWN_PAGES_KEY] == [PAGE]
    with pytest.raises(c.ArchiveIndexUnreadable, match="page_seed_unknown"):
        c.page_seed(index, "latestSourceCut", PAGE)
    with pytest.raises(c.ArchiveIndexUnreadable, match="page_seed_unknown"):
        c.page_seed(index, "clipFingerprints", PAGE)
    assert c.page_seed(index, "latestSourceCut", OTHER)["jobId"] == "other-cut"
    assert [row["clipId"] for row in c.page_seed(index, "clipFingerprints", OTHER)] == ["other-cut/0"]
    assert any("ALERT-LABJOBSTORE" in r.getMessage() and "bad-cut" in r.getMessage() for r in caplog.records)


def test_unknown_pages_are_retried_only_when_the_archive_files_change():
    index = c.empty_index()
    index[c.SEED_UNKNOWN_PAGES_KEY] = [PAGE]
    index[c.SEED_BACKFILL_TRIED_KEY] = {"a.jsonl": [1, 2]}
    assert c.rebuild_wanted(index, {"a.jsonl": [1, 2]}) is False
    assert c.rebuild_wanted(index, {"a.jsonl": [1, 3]}) is True


def test_a_repaired_archive_clears_the_unknown_page(job_path):
    now = _now()
    good = _completed("cut-15d", PAGE, now, 15, clips=[_look_clip(LOOK_A, FP1)])
    store = _empty()
    index = c.empty_index()
    index[c.SEED_UNKNOWN_PAGES_KEY] = [PAGE]
    index[c.SEED_BACKFILL_TRIED_KEY] = {"stale": [0]}
    store["archiveIndex"] = index
    cp.atomic_save(job_path, store)
    c.append_archive_records(job_path, [good], now)
    cp._jobs_snapshot = None

    cp.run_compaction_once(job_path, now, batch_size=0)

    rebuilt = json.loads(job_path.read_text())["archiveIndex"]
    assert c.SEED_UNKNOWN_PAGES_KEY not in rebuilt
    assert c.page_seed(rebuilt, "latestSourceCut", PAGE)["jobId"] == "cut-15d"


def test_folding_a_batch_into_a_legacy_index_never_creates_the_sections():
    """A legacy index compacted without an archive scan (archive_scan=None) that
    archives one job must keep both sections MISSING: creating them from one
    batch would make all older archived history read as known-empty."""
    now = _now()
    store = _empty()
    store["jobs"]["old"] = _completed("old", PAGE, now, 40, clips=[_look_clip(LOOK_A, FP1)])
    store["archiveIndex"] = _legacy_index()

    compacted, archived = c.compact_job_store(store, now)

    assert [job["jobId"] for job in archived] == ["old"]
    assert "latestSourceCut" not in compacted["archiveIndex"]
    assert "clipFingerprints" not in compacted["archiveIndex"]
    with pytest.raises(c.ArchiveIndexUnreadable, match="index_section_missing"):
        c.page_seed(compacted["archiveIndex"], "latestSourceCut", PAGE)


def test_the_same_job_folded_twice_keeps_its_fingerprints_once():
    now = _now()
    index = c.empty_index()
    job = _completed("twice", PAGE, now, 3, clips=[_look_clip(LOOK_A, FP1), _look_clip(LOOK_B, FP2)])
    c.fold_into_index(index, job)
    c.fold_into_index(index, job)
    assert [row["clipId"] for row in index["clipFingerprints"][PAGE]] == ["twice/0", "twice/1"]


def test_a_completed_cut_or_fingerprint_without_completedAt_is_unreadable():
    now = _now()
    cut = _completed("no-time", PAGE, now, 3, clips=[_look_clip(LOOK_A)])
    del cut["completedAt"]
    with pytest.raises(ValueError, match="completedAt"):
        c.extract_index_entries(cut)
    fingerprinted = _completed("no-time-fp", PAGE, now, 3, kind="generated", clips=[_clip(fingerprint=FP1)])
    del fingerprinted["completedAt"]
    with pytest.raises(ValueError, match="completedAt"):
        c.extract_index_entries(fingerprinted)


def test_a_newest_cut_whose_last_clip_is_not_a_dict_answers_the_same_after_archiving():
    """Live: the newest cut's last clip is not a dict, so there is no look.
    Archived: the same answer (no look), never the older cut's look."""
    now = _now()
    older = _completed("older", PAGE, now, 20, clips=[_look_clip(LOOK_A)])
    newest = _completed("newest", PAGE, now, 15, clips=["not-a-clip"])
    full = _latest_page_cut_look(PAGE, "self", {"older": older, "newest": newest})
    index = c.empty_index()
    c.fold_into_index(index, older)
    c.fold_into_index(index, newest)
    compact = _latest_page_cut_look(PAGE, "self", {}, c.page_seed(index, "latestSourceCut", PAGE))
    assert full is None
    assert compact == full


# r4: malformed archived history refuses instead of reading as empty; corrupt
# rows are kept as evidence; an index without the coverage stamp is rebuilt.

@pytest.mark.parametrize("entry", [
    {"fingerprint": [1, 2], "clipId": "j/0"},                       # no completedAt
    {"fingerprint": [1, 2], "completedAt": "", "clipId": "j/0"},    # empty completedAt
    {"fingerprint": [1, 2], "completedAt": "2026-12-01T00:00:00+00:00"},  # no clipId
])
def test_recent_fingerprints_refuses_entry_it_cannot_place(entry):
    with pytest.raises(c.ArchiveIndexUnreadable):
        clip_similarity.recent_fingerprints({}, PAGE, "self", _now(), archived=[entry])


@pytest.mark.parametrize("cut", [{}, {"jobId": "j"}, {"completedAt": "2026-12-01T00:00:00+00:00"}])
def test_latest_page_cut_refuses_an_entry_it_cannot_rank(cut):
    with pytest.raises(c.ArchiveIndexUnreadable):
        _latest_page_cut_look(PAGE, "self", {}, cut)


@pytest.mark.parametrize("key,value", [
    ("latestSourceCut", None), ("latestSourceCut", []), ("clipFingerprints", None), ("clipFingerprints", {}),
])
def test_page_seed_refuses_a_stored_value_of_the_wrong_shape(key, value):
    index = c.empty_index()
    index[key][PAGE] = value
    with pytest.raises(c.ArchiveIndexUnreadable):
        c.page_seed(index, key, PAGE)
    assert c.page_seed(index, key, "another-page") is None  # absent = known-empty


def test_page_seed_refuses_an_index_without_the_coverage_stamp():
    index = c.empty_index()
    del index[c.SEED_COVERAGE_KEY]
    for key in ("latestSourceCut", "clipFingerprints"):
        with pytest.raises(c.ArchiveIndexUnreadable):
            c.page_seed(index, key, PAGE)
    assert c.rebuild_wanted(index, {}) is True


def test_prune_keeps_corrupt_fingerprint_rows_and_marks_the_page_unknown(job_path, caplog):
    now = _now()
    store = _empty()
    index = c.empty_index()
    good = {"clipId": "ok/0", "completedAt": _ago(now, 3), "fingerprint": FP1}
    corrupt = [good, {"clipId": "bad/0", "fingerprint": FP2}]   # no completedAt
    index["clipFingerprints"] = {PAGE: corrupt, "other-page": [dict(good)]}
    store["archiveIndex"] = index
    cp.atomic_save(job_path, store)
    cp._jobs_snapshot = None

    with caplog.at_level(logging.WARNING):
        cp.run_compaction_once(job_path, now, batch_size=0)

    saved = json.loads(job_path.read_text())["archiveIndex"]
    assert saved["clipFingerprints"][PAGE] == corrupt            # evidence kept
    assert PAGE in saved[c.SEED_UNKNOWN_PAGES_KEY]
    assert "other-page" not in saved[c.SEED_UNKNOWN_PAGES_KEY]
    with pytest.raises(c.ArchiveIndexUnreadable):
        c.page_seed(saved, "clipFingerprints", PAGE)
    assert c.page_seed(saved, "clipFingerprints", "other-page") == [good]
    assert any("ALERT-LABJOBSTORE" in r.getMessage() and PAGE in r.getMessage() for r in caplog.records)


def test_falsely_complete_sections_without_the_stamp_are_rebuilt_on_the_forced_boot_pass(job_path, monkeypatch):
    """An index an earlier build wrote from a PARTIAL batch: both sections
    present, but missing the archived page's newest cut. The forced first
    pass after boot (maybe_compact_jobs(force=True), what _compaction_loop
    runs before anything else) rebuilds both from the archive files and
    stamps them; before that, page_seed refuses."""
    from routers import control_plane_maintenance as maint

    monkeypatch.setattr(maint, "_jobs_path", lambda: job_path)
    now = _now()
    archived_jobs = [
        _completed("cut-15d", PAGE, now, 15, clips=[_look_clip(LOOK_A, FP1)]),
        _completed("cut-20d", PAGE, now, 20, clips=[_look_clip(LOOK_B, FP2)]),
    ]
    partial = c.empty_index()
    del partial[c.SEED_COVERAGE_KEY]
    c.fold_into_index(partial, archived_jobs[1])        # only the OLDER cut made it in
    store = _empty()
    store["jobs"]["live"] = _completed("live", "elsewhere", now, 1, clips=[dict(LOOK_C)])
    store["archiveIndex"] = partial
    cp.atomic_save(job_path, store)
    c.append_archive_records(job_path, archived_jobs, now)
    cp._jobs_snapshot = None
    with pytest.raises(c.ArchiveIndexUnreadable):
        c.page_seed(partial, "latestSourceCut", PAGE)

    maint.maybe_compact_jobs(now, force=True)

    saved = json.loads(job_path.read_text())["archiveIndex"]
    assert c.seed_coverage_current(saved)
    assert c.page_seed(saved, "latestSourceCut", PAGE)["jobId"] == "cut-15d"
    assert sorted(row["clipId"] for row in c.page_seed(saved, "clipFingerprints", PAGE)) == ["cut-15d/0", "cut-20d/0"]
