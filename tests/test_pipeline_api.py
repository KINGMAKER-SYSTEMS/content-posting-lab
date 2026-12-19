"""Tests for routers/pipeline.py — the page-intake / account-setup handoff.

Focus is on `_mint_random_alias`, the heart of the intake flow (it mints the
Cloudflare email alias every new TikTok account is keyed on). The router had no
test file, so the failure modes that matter at the sale-handoff desk —
CloudFlare not configured, no verified destination, unverified destination,
alias collisions, and CF API failures — were entirely unguarded.

We patch the module-level service handles that `routers.pipeline` imports
(`cf_get_config`, `cf_list_rules`, `cf_create_rule`, `destination_for_pipeline`)
plus the one direct `httpx.AsyncClient` call used to fetch verified
destinations.
"""

import asyncio
import threading

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from routers import pipeline


# ── fake httpx client for the verified-destinations GET ──────────────────────


class _FakeResp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "boom", request=None, response=httpx.Response(self.status_code)
            )

    def json(self):
        return self._payload


class _FakeAsyncClient:
    """Stands in for httpx.AsyncClient(...) as an async context manager.

    `get_result` is either a payload dict (returned from .get) or an Exception
    instance to raise from .get (simulates a network/transport failure).
    """

    def __init__(self, get_result):
        self._get_result = get_result

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, *a, **k):
        if isinstance(self._get_result, Exception):
            raise self._get_result
        return _FakeResp(self._get_result)


def _patch_httpx(monkeypatch, get_result):
    """Make `httpx.AsyncClient(...)` (as used inside pipeline.py) return our fake."""
    fake = _FakeAsyncClient(get_result)
    monkeypatch.setattr(pipeline.httpx, "AsyncClient", lambda *a, **k: fake)


def _verified(*emails):
    return {"result": [{"email": e, "verified": True} for e in emails]}


CFG = {
    "configured": True,
    "account_id": "acct123",
    "token": "tok",
    "domain": "risingtidesviral.com",
}


def _patch_cfg(monkeypatch, cfg=CFG):
    monkeypatch.setattr(pipeline, "cf_get_config", lambda: dict(cfg))


def _run(coro):
    return asyncio.run(coro)


# Placeholder only. The intake endpoints refuse to run without the server-owned
# DEFAULT_INTAKE_PASSWORD, so every test starts with a configured value; the
# fail-closed tests below remove it explicitly.
TEST_INTAKE_PASSWORD = "test-intake-placeholder"


@pytest.fixture(autouse=True)
def _intake_password_configured(monkeypatch):
    monkeypatch.setenv("DEFAULT_INTAKE_PASSWORD", TEST_INTAKE_PASSWORD)


# ── configuration / destination guards ───────────────────────────────────────


def test_mint_raises_503_when_cf_not_configured(monkeypatch):
    monkeypatch.setattr(pipeline, "cf_get_config", lambda: {"configured": False})
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias())
    assert ei.value.status_code == 503
    assert "not configured" in ei.value.detail


def test_mint_raises_503_when_no_verified_destination(monkeypatch):
    _patch_cfg(monkeypatch)
    # CF returns destinations but none verified.
    _patch_httpx(monkeypatch, {"result": [{"email": "x@y.com", "verified": False}]})
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias())
    assert ei.value.status_code == 503
    assert "verified destination" in ei.value.detail.lower()


def test_mint_502_when_destinations_fetch_fails(monkeypatch):
    _patch_cfg(monkeypatch)
    _patch_httpx(monkeypatch, httpx.ConnectError("network down"))
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias())
    assert ei.value.status_code == 502
    assert "destinations fetch failed" in ei.value.detail.lower()


def test_mint_502_when_destinations_fetch_times_out(monkeypatch):
    """The literal 'CF API timeout' failure mode the ticket calls out: the
    destinations GET raises httpx.TimeoutException (the request exceeded the
    15s client timeout) rather than a connect error. It must still surface as a
    502 with the 'destinations fetch failed' detail, not leak the raw timeout."""
    _patch_cfg(monkeypatch)
    _patch_httpx(monkeypatch, httpx.TimeoutException("read timed out"))
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias())
    assert ei.value.status_code == 502
    assert "destinations fetch failed" in ei.value.detail.lower()


def test_mint_502_when_destinations_status_is_error(monkeypatch):
    """CF answers the destinations GET with a non-2xx status (e.g. 403 bad
    token / 500 CF outage). raise_for_status() raises inside the try, so the
    mint must 502 — there was no test exercising the status path before, only
    transport-level connect/timeout errors."""
    _patch_cfg(monkeypatch)
    # _FakeResp.raise_for_status() raises httpx.HTTPStatusError for status>=400.
    fake = _FakeAsyncClient(None)

    async def _get(*a, **k):
        return _FakeResp({"result": []}, status=500)

    fake.get = _get
    monkeypatch.setattr(pipeline.httpx, "AsyncClient", lambda *a, **k: fake)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias())
    assert ei.value.status_code == 502
    assert "destinations fetch failed" in ei.value.detail.lower()


def test_mint_502_when_cf_rejects_rule_create_with_409(monkeypatch):
    """KNOWN BEHAVIOR (pinned): the local existing-aliases pre-check can MISS a
    collision (CF list is eventually-consistent / a race between two mints), so
    Cloudflare itself rejects the rule create with an HTTP 409. That CF-side 409
    is caught by the broad `except Exception` around cf_create_rule and remapped
    to a 502 'rule create failed' — it is NOT propagated as a 409 to the caller.

    This documents the current contract: a real CF duplicate-on-create looks
    like a 502 to the intake desk, not a clean 409 'already taken'. If the
    router is later taught to detect the CF 409 and re-raise it as a 409, flip
    this assertion."""
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))

    async def _list():
        return []  # local pre-check sees no collision

    async def _create(local, dest):
        # CF API responds 409 Conflict — duplicate matcher already exists.
        raise httpx.HTTPStatusError(
            "409 Conflict", request=None, response=httpx.Response(409)
        )

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)
    monkeypatch.setattr(pipeline, "cf_create_rule", _create)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias(desired_local="ok-name"))
    assert ei.value.status_code == 502
    assert "rule create failed" in ei.value.detail.lower()


def test_mint_502_when_rules_list_times_out(monkeypatch):
    """The rules-list call (used to build the collision set) can also time out
    against CF. A TimeoutException there must 502 'rules list failed' rather
    than crash the mint with an unhandled timeout."""
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))

    async def _timeout():
        raise httpx.TimeoutException("rules list timed out")

    monkeypatch.setattr(pipeline, "cf_list_rules", _timeout)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias(desired_local="ok-name"))
    assert ei.value.status_code == 502
    assert "rules list failed" in ei.value.detail.lower()


def test_mint_409_when_override_destination_unverified(monkeypatch):
    _patch_cfg(monkeypatch)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias(destination_override="stranger@evil.com"))
    assert ei.value.status_code == 409
    assert "not verified" in ei.value.detail.lower()


def test_mint_409_when_pipeline_default_destination_unverified(monkeypatch):
    """destination_for_pipeline resolves a default inbox; if CF hasn't verified
    it, the mint must 409 instead of silently routing into the void."""
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(
        pipeline, "destination_for_pipeline", lambda p: "henry@risingtidesent.com"
    )
    # CF verified list does NOT include henry@...
    _patch_httpx(monkeypatch, _verified("someoneelse@risingtidesent.com"))
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias(pipeline="King Maker Tech"))
    assert ei.value.status_code == 409


# ── alias resolution: collisions + sanitization ──────────────────────────────


def test_mint_409_when_desired_local_collides(monkeypatch):
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))
    # Existing rule already owns the alias the user wants.
    taken = "samb-truck-04@risingtidesviral.com"

    async def _list():
        return [{"matchers": [{"value": taken}]}]

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias(desired_local="samb-truck-04"))
    assert ei.value.status_code == 409
    assert "already taken" in ei.value.detail.lower()


def test_slug_alias_still_floors_to_unknown_sentinel():
    """`_slug_alias` itself keeps its 'unknown' floor (roster integration ids
    rely on it never returning ''); the mint guard above refuses such names
    before any Cloudflare call instead."""
    assert pipeline._slug_alias("---") == "unknown"


def test_mint_502_when_rules_list_fails(monkeypatch):
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))

    async def _boom():
        raise RuntimeError("cf 500")

    monkeypatch.setattr(pipeline, "cf_list_rules", _boom)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias(desired_local="ok-name"))
    assert ei.value.status_code == 502
    assert "rules list failed" in ei.value.detail.lower()


def test_mint_500_when_random_alias_collides_every_time(monkeypatch):
    """Force every generated random local to collide so the retry loop is
    exhausted and we get the 500 'no free alias' path."""
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))
    # Pin the random generator to one fixed local-part...
    monkeypatch.setattr(pipeline, "_random_alias_local", lambda: "acct-fixed")
    collide = "acct-fixed@risingtidesviral.com"

    async def _list():
        return [{"matchers": [{"value": collide}]}]

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)

    created = []

    async def _create(local, dest):  # must never be reached
        created.append(local)
        return {"id": "should-not-happen"}

    monkeypatch.setattr(pipeline, "cf_create_rule", _create)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias())
    assert ei.value.status_code == 500
    assert created == []  # never tried to create a colliding rule


def test_mint_random_loop_recovers_after_collisions(monkeypatch):
    """The retry loop must eventually succeed: the first few generated locals
    collide with existing aliases, but a later one is free and gets created.
    Pins that the loop actually retries (not give-up-on-first-collision) and
    terminates on success rather than exhausting all 5 tries."""
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))

    # First two draws collide, the third is free.
    draws = iter(["acct-dup1", "acct-dup2", "acct-free3", "acct-never"])
    monkeypatch.setattr(pipeline, "_random_alias_local", lambda: next(draws))

    async def _list():
        return [
            {"matchers": [{"value": "acct-dup1@risingtidesviral.com"}]},
            {"matchers": [{"value": "acct-dup2@risingtidesviral.com"}]},
        ]

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)

    created = {}

    async def _create(local, dest):
        created["local"] = local
        return {"id": "rule-recovered"}

    monkeypatch.setattr(pipeline, "cf_create_rule", _create)

    out = _run(pipeline._mint_random_alias())
    # Skipped the two colliding draws, landed on the free one.
    assert out["alias"] == "acct-free3@risingtidesviral.com"
    assert out["rule_id"] == "rule-recovered"
    assert created["local"] == "acct-free3"


def test_mint_random_loop_retries_at_most_five_times(monkeypatch):
    """Bound the loop: with an always-colliding generator the generator is
    called exactly 1 (initial) + 5 (retries) = 6 times before the 500. This
    pins the retry budget so a future off-by-one in the `attempts < 5` guard
    is caught (too few = flaky 500s, too many = slow/wasteful CF list reuse)."""
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))

    calls = {"n": 0}

    def _gen():
        calls["n"] += 1
        return "acct-fixed"

    monkeypatch.setattr(pipeline, "_random_alias_local", _gen)

    async def _list():
        return [{"matchers": [{"value": "acct-fixed@risingtidesviral.com"}]}]

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias())
    assert ei.value.status_code == 500
    assert calls["n"] == 6  # 1 initial draw + 5 retries


def test_mint_collision_detection_is_case_sensitive(monkeypatch):
    """KNOWN GAP (pinned, not asserted-as-correct): collision detection
    compares the lowercase generated local against the RAW CF matcher values
    without normalizing case. CF stores `m.get("value")` verbatim; the
    verified-destination check on line ~126 lowercases, but the alias check
    does NOT. So an existing alias stored mixed-case (`ACCT-FIXED@...`) does
    NOT register as a collision against a generated lowercase `acct-fixed`,
    and the mint proceeds to create a case-variant duplicate.

    Email is treated as case-insensitive by mail servers, so this is a latent
    duplicate-alias hazard. This test documents the current behavior; if the
    router is fixed to lowercase the alias set, flip the assertion to expect a
    collision (the loop would then retry / 500)."""
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))
    monkeypatch.setattr(pipeline, "_random_alias_local", lambda: "acct-fixed")

    async def _list():
        # Stored UPPERCASE; generated local is lowercase.
        return [{"matchers": [{"value": "ACCT-FIXED@RISINGTIDESVIRAL.COM"}]}]

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)

    created = {}

    async def _create(local, dest):
        created["local"] = local
        return {"id": "rule-casedup"}

    monkeypatch.setattr(pipeline, "cf_create_rule", _create)

    # Current behavior: NOT detected as a collision -> creates the duplicate.
    out = _run(pipeline._mint_random_alias())
    assert out["alias"] == "acct-fixed@risingtidesviral.com"
    assert created["local"] == "acct-fixed"


def test_random_alias_local_does_not_bias_toward_same_localpart(monkeypatch):
    """The retry loop only makes progress if successive draws differ. Sample
    the real generator many times and assert high uniqueness + good spread of
    first characters, so a regression that pins the RNG (e.g. seeds it once or
    truncates entropy) is caught — that would turn collisions into guaranteed
    loop exhaustion."""
    samples = [pipeline._random_alias_local() for _ in range(500)]
    # All well-formed acct-XXXXXXXX.
    assert all(s.startswith("acct-") and len(s) == 13 and s[5:].isalnum() for s in samples)
    # Overwhelmingly unique (8 chars of base36 -> collisions vanishingly rare).
    assert len(set(samples)) >= 499
    # Spread: the random suffix's first char should hit many distinct values,
    # not cluster on one (a biased/constant RNG would fail this).
    first_chars = {s[5] for s in samples}
    assert len(first_chars) >= 10


def test_mint_502_when_rule_create_fails(monkeypatch):
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))

    async def _list():
        return []

    async def _create(local, dest):
        raise RuntimeError("cf create 500")

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)
    monkeypatch.setattr(pipeline, "cf_create_rule", _create)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias(desired_local="ok-name"))
    assert ei.value.status_code == 502
    assert "rule create failed" in ei.value.detail.lower()


# ── happy paths ──────────────────────────────────────────────────────────────


def test_mint_happy_desired_local_uses_chosen_name_and_routes_destination(monkeypatch):
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))

    async def _list():
        return []

    seen = {}

    async def _create(local, dest):
        seen["local"] = local
        seen["dest"] = dest
        return {"id": "rule-xyz"}

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)
    monkeypatch.setattr(pipeline, "cf_create_rule", _create)

    out = _run(pipeline._mint_random_alias(desired_local="SamB Truck 04"))
    # slug lowercases + replaces non-alnum with '-'
    assert out["alias"] == "samb-truck-04@risingtidesviral.com"
    assert out["rule_id"] == "rule-xyz"
    # no override / no pipeline dest -> falls back to the first verified address
    assert out["destination"] == "henry@risingtidesent.com"
    assert seen["local"] == "samb-truck-04"
    assert seen["dest"] == "henry@risingtidesent.com"


def test_mint_happy_random_local_when_no_desired(monkeypatch):
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))
    monkeypatch.setattr(pipeline, "_random_alias_local", lambda: "acct-abcd1234")

    async def _list():
        return []

    async def _create(local, dest):
        return {"id": "rule-rand"}

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)
    monkeypatch.setattr(pipeline, "cf_create_rule", _create)

    out = _run(pipeline._mint_random_alias())
    assert out["alias"] == "acct-abcd1234@risingtidesviral.com"
    assert out["rule_id"] == "rule-rand"


def test_mint_destination_override_takes_priority(monkeypatch):
    _patch_cfg(monkeypatch)
    # pipeline default would route to henry, but override must win.
    monkeypatch.setattr(
        pipeline, "destination_for_pipeline", lambda p: "henry@risingtidesent.com"
    )
    _patch_httpx(
        monkeypatch, _verified("henry@risingtidesent.com", "jay@risingtidesent.com")
    )
    monkeypatch.setattr(pipeline, "_random_alias_local", lambda: "acct-zzzz")

    async def _list():
        return []

    chosen = {}

    async def _create(local, dest):
        chosen["dest"] = dest
        return {"id": "r"}

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)
    monkeypatch.setattr(pipeline, "cf_create_rule", _create)

    out = _run(pipeline._mint_random_alias(destination_override="jay@risingtidesent.com"))
    assert out["destination"] == "jay@risingtidesent.com"
    assert chosen["dest"] == "jay@risingtidesent.com"


# ── pure helpers ─────────────────────────────────────────────────────────────


def test_slug_alias_sanitizes_and_floors_to_unknown():
    assert pipeline._slug_alias("SamB Truck 04") == "samb-truck-04"
    assert pipeline._slug_alias("  Keep.Dots_and-Dashes ") == "keep.dots_and-dashes"
    # all-invalid -> floor sentinel
    assert pipeline._slug_alias("@@@") == "unknown"


# ── symbol-only desired_local refuses with 400 before any CF call ────────────
# `_slug_alias` floors a name with no usable chars to the "unknown" sentinel,
# so the old `if not alias_local` guard could never fire. A request like
# desired_local='!!!' used to mint a real unknown@ Cloudflare rule (plus a
# Notion placeholder row); the next symbol-only name then failed 409 "taken".
# The mint must refuse up front instead.


@pytest.mark.parametrize("bad", ["!!!", "---", "🔥🔥", "///._-"])
def test_mint_400_when_desired_local_has_no_ascii_alnum(monkeypatch, bad):
    """No CF call at all may happen: the guard fires before cf_get_config."""
    for name in (
        "cf_get_config",
        "cf_list_rules",
        "cf_create_rule",
        "destination_for_pipeline",
    ):
        monkeypatch.setattr(
            pipeline, name, _never(name)
        )
    with pytest.raises(HTTPException) as ei:
        _run(pipeline._mint_random_alias(desired_local=bad))
    assert ei.value.status_code == 400
    assert "alphanumeric" in ei.value.detail


def _never(name):
    def _fail(*a, **k):  # noqa: ANN001, ANN002, ANN003
        raise AssertionError(f"{name} must not be called for a symbol-only name")
    return _fail


def test_mint_whitespace_only_desired_local_generates_random_alias(monkeypatch):
    """Whitespace-only input is blank after strip() and takes the random-alias
    path (documented behavior), never the symbol-only 400."""
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    monkeypatch.setattr(pipeline, "_random_alias_local", lambda: "acct-fixed")
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))

    async def _list():
        return []

    minted = {}

    async def _create(local, dest):
        minted["local"] = local
        return {"id": "rule-ws"}

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)
    monkeypatch.setattr(pipeline, "cf_create_rule", _create)
    out = _run(pipeline._mint_random_alias(desired_local="   "))
    assert out["alias"] == "acct-fixed@risingtidesviral.com"
    assert minted["local"] == "acct-fixed"


def test_mint_alias_endpoint_400_for_symbol_only_name(monkeypatch):
    """Endpoint-level check from the issue: POST /mint-alias with '!!!' must
    answer 400 and never create a Cloudflare rule (or a Notion row)."""
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(pipeline, "destination_for_pipeline", lambda p: None)
    _patch_httpx(monkeypatch, _verified("henry@risingtidesent.com"))

    async def _list():
        return []

    async def _create(local, dest):
        raise AssertionError("cf_create_rule must not be called for '!!!'")
        yield  # pragma: no cover

    async def _no_notion(**kwargs):
        raise AssertionError("must not create a Notion placeholder row")

    monkeypatch.setattr(pipeline, "cf_list_rules", _list)
    monkeypatch.setattr(pipeline, "cf_create_rule", _create)
    monkeypatch.setattr(pipeline, "notion_configured", lambda: False)
    monkeypatch.setattr(pipeline, "create_intake_page", _no_notion)

    req = pipeline.MintAliasRequest(desired_local="!!!")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.mint_random_alias_endpoint(req))
    assert ei.value.status_code == 400
    assert "alphanumeric" in ei.value.detail


def test_random_alias_local_shape():
    a = pipeline._random_alias_local()
    assert a.startswith("acct-")
    assert len(a) == len("acct-") + 8
    assert a[5:].isalnum()


# ── submit_intake config / input guards ──────────────────────────────────────
# These are the 503 (Notion unconfigured) and 400 (blank username) doors at the
# top of the /intake endpoint — the regression surface the ticket calls out.
# A flip of notion_configured() returning True while NOTION_API_KEY is unset
# would let a half-configured endpoint create orphaned rows; pin the guard.


def test_submit_intake_503_when_notion_not_configured(monkeypatch):
    monkeypatch.setattr(pipeline, "notion_configured", lambda: False)
    req = pipeline.IntakeRequest(account_username="newhandle")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.submit_intake(req))
    assert ei.value.status_code == 503
    assert "notion not configured" in ei.value.detail.lower()


def test_submit_intake_400_when_username_blank(monkeypatch):
    # Notion is configured; the username guard must still fire on whitespace.
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    req = pipeline.IntakeRequest(account_username="   ")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.submit_intake(req))
    assert ei.value.status_code == 400
    assert "account_username is required" in ei.value.detail


# ── run_setup guards ─────────────────────────────────────────────────────────
# run_setup must (a) 404 unknown pages and (b) 409 a page with no email rather
# than re-minting (which historically clobbered real signup addresses). Both
# paths are independent of Notion/CF being live, so they're cheap to pin.


def test_run_setup_404_when_page_missing(monkeypatch):
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.run_setup("acct:ghost"))
    assert ei.value.status_code == 404
    assert "not found" in ei.value.detail.lower()


def test_run_setup_409_when_page_has_no_email(monkeypatch):
    # Page exists but carries neither an email_alias nor a signup_email.
    page = {"name": "Some Page", "pipeline": "King Maker Tech"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline, "cf_get_config", lambda: dict(CFG))
    # set_page must not be needed on this path, but stub it to be safe.
    monkeypatch.setattr(pipeline, "set_page", lambda *a, **k: None)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.run_setup("acct:no-email"))
    assert ei.value.status_code == 409
    assert "no email" in ei.value.detail.lower()


def test_run_setup_does_not_remint_when_email_missing(monkeypatch):
    """The 409 must come from the guard, not from a silent re-mint attempt —
    Run Setup is explicitly forbidden from minting (it has clobbered real
    signup emails). If _mint_random_alias is ever wired back in here, this
    fails loudly."""
    page = {"name": "Some Page", "pipeline": "Flow Stage"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline, "cf_get_config", lambda: dict(CFG))
    monkeypatch.setattr(pipeline, "set_page", lambda *a, **k: None)

    async def _no_mint(*a, **k):
        raise AssertionError("run_setup must never mint an email")

    monkeypatch.setattr(pipeline, "_mint_random_alias", _no_mint)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.run_setup("acct:no-email"))
    assert ei.value.status_code == 409


def test_transition_400_when_invalid_status(monkeypatch):
    """transition_status validates against PIPELINE_STAGES before touching
    Notion — an invalid status must 400, never reach update_page_status."""
    req = pipeline.TransitionRequest(status="Bogus Stage")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.transition_status("acct:x", req))
    assert ei.value.status_code == 400
    assert "invalid status" in ei.value.detail.lower()


def test_transition_404_when_page_missing(monkeypatch):
    """A valid status against an unknown page 404s — and must not reach Notion."""
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)

    async def _no_notion(*a, **k):
        raise AssertionError("must not touch Notion for a missing page")

    monkeypatch.setattr(pipeline, "update_page_status", _no_notion)
    req = pipeline.TransitionRequest(status="Live")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.transition_status("acct:ghost", req))
    assert ei.value.status_code == 404
    assert "not found" in ei.value.detail.lower()


def test_transition_502_when_notion_write_fails(monkeypatch):
    """Notion is the canonical store and gets written FIRST (it's the likeliest
    to fail). If that write throws, the transition must 502 and NOT persist the
    new status to the local roster — otherwise roster and Notion drift apart,
    exactly the 'status matches Notion' invariant the ticket calls out."""
    page = {"name": "P", "notion_page_id": "np1", "status": "In Production"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)

    async def _boom(pid, status):
        raise RuntimeError("notion 500")

    monkeypatch.setattr(pipeline, "update_page_status", _boom)

    saved = {}

    def _set(iid, patch):
        saved.update(patch)

    monkeypatch.setattr(pipeline, "set_page", _set)

    req = pipeline.TransitionRequest(status="Live")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.transition_status("acct:x", req))
    assert ei.value.status_code == 502
    assert "notion update failed" in ei.value.detail.lower()
    # Local roster must NOT have been flipped — Notion is canonical and it failed.
    assert "status" not in saved


def test_transition_happy_writes_notion_then_roster(monkeypatch):
    """The happy path: Notion update succeeds, THEN the roster is flipped to the
    same status (keeping local == Notion). Order matters — Notion first, roster
    only on success."""
    order = []
    page = {"name": "P", "notion_page_id": "np1", "status": "In Production"}
    # get_page is called twice: once up-front, once for the return payload.
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)

    async def _update(pid, status):
        order.append(("notion", pid, status))

    monkeypatch.setattr(pipeline, "update_page_status", _update)

    def _set(iid, patch):
        order.append(("roster", iid, patch.get("status")))
        page.update(patch)

    monkeypatch.setattr(pipeline, "set_page", _set)

    req = pipeline.TransitionRequest(status="Live")
    out = _run(pipeline.transition_status("acct:x", req))
    assert out["ok"] is True
    # Notion written before roster, both with the new status.
    assert order[0] == ("notion", "np1", "Live")
    assert order[1][0] == "roster" and order[1][2] == "Live"


def test_transition_local_only_when_notion_unconfigured(monkeypatch):
    """No Notion page id / Notion off → skip the Notion write entirely but still
    persist the status locally. The transition must not 502 just because Notion
    isn't wired up."""
    page = {"name": "P", "status": "In Production"}  # no notion_page_id
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline, "notion_configured", lambda: False)

    async def _no_notion(*a, **k):
        raise AssertionError("must not call Notion when unconfigured / no page id")

    monkeypatch.setattr(pipeline, "update_page_status", _no_notion)

    saved = {}
    monkeypatch.setattr(pipeline, "set_page", lambda iid, patch: saved.update(patch))

    req = pipeline.TransitionRequest(status="Complete")
    out = _run(pipeline.transition_status("acct:x", req))
    assert out["ok"] is True
    assert saved["status"] == "Complete"


# ── get_stages grouping ──────────────────────────────────────────────────────
# /stages buckets every roster page by its Notion `status`. The contract: known
# statuses land in their lane (order == PIPELINE_STAGES), unknown-but-nonempty
# statuses go to `unassigned` (data-drift spotter), and status-less pages are
# dropped entirely (those are operational Roster pages, not pipeline pages).


def test_stages_buckets_known_unknown_and_drops_statusless(monkeypatch):
    pages = [
        {"id": "a", "status": "New — Pending Setup"},
        {"id": "b", "status": "Live"},
        {"id": "c", "status": "Live"},
        {"id": "d", "status": "Weird Drift Status"},  # unknown -> unassigned
        {"id": "e"},                                   # no status -> dropped
        {"id": "f", "status": ""},                     # blank -> dropped
    ]
    monkeypatch.setattr(pipeline, "list_all_pages", lambda: pages)
    out = _run(pipeline.get_stages())

    # Lanes are in canonical order and count correctly.
    lanes = {s["status"]: s for s in out["stages"]}
    assert [s["status"] for s in out["stages"]] == pipeline.PIPELINE_STAGES
    assert lanes["New — Pending Setup"]["count"] == 1
    assert lanes["Live"]["count"] == 2

    # Unknown status surfaced for drift detection, tagged with its raw value.
    assert len(out["unassigned"]) == 1
    assert out["unassigned"][0]["_unknown_status"] == "Weird Drift Status"

    # total_pages counts every roster row, even the dropped status-less ones.
    assert out["total_pages"] == 6


# ── mint-alias endpoint wrapper ──────────────────────────────────────────────
# The POST /mint-alias handler wraps _mint_random_alias and (when Notion is on)
# creates a placeholder row so a half-finished intake leaves a recoverable
# record. A Notion failure there must NOT fail the mint — the alias is real.


def test_mint_alias_endpoint_creates_notion_placeholder(monkeypatch):
    async def _mint(pipeline=None, destination_override=None, desired_local=None):
        return {"alias": "acct-xyz@risingtidesviral.com", "destination": "henry@x.com", "rule_id": "r1"}

    monkeypatch.setattr(pipeline, "_mint_random_alias", _mint)
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)

    seen = {}

    async def _create(**kwargs):
        seen.update(kwargs)
        return {"id": "notion-123"}

    monkeypatch.setattr(pipeline, "create_intake_page", _create)

    out = _run(pipeline.mint_random_alias_endpoint(pipeline.MintAliasRequest()))
    assert out.alias == "acct-xyz@risingtidesviral.com"
    assert out.notion_page_id == "notion-123"
    # Placeholder handle is the email local-part (Notion title can't be blank).
    assert seen["account_username"] == "acct-xyz"
    assert seen["email"] == "acct-xyz@risingtidesviral.com"


def test_mint_alias_endpoint_survives_notion_failure(monkeypatch):
    """If the placeholder Notion write throws, the endpoint must still return the
    (real, usable) alias with notion_page_id=None rather than 500ing — losing
    the alias is worse than losing the placeholder row."""
    async def _mint(pipeline=None, destination_override=None, desired_local=None):
        return {"alias": "acct-abc@risingtidesviral.com", "destination": "henry@x.com", "rule_id": "r2"}

    monkeypatch.setattr(pipeline, "_mint_random_alias", _mint)
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)

    async def _boom(**kwargs):
        raise RuntimeError("notion create 500")

    monkeypatch.setattr(pipeline, "create_intake_page", _boom)

    out = _run(pipeline.mint_random_alias_endpoint(pipeline.MintAliasRequest()))
    assert out.alias == "acct-abc@risingtidesviral.com"
    assert out.notion_page_id is None


def test_mint_alias_endpoint_skips_notion_when_unconfigured(monkeypatch):
    async def _mint(pipeline=None, destination_override=None, desired_local=None):
        return {"alias": "acct-q@risingtidesviral.com", "destination": "d@x.com", "rule_id": "r3"}

    monkeypatch.setattr(pipeline, "_mint_random_alias", _mint)
    monkeypatch.setattr(pipeline, "notion_configured", lambda: False)

    async def _no_create(**kwargs):
        raise AssertionError("must not create a Notion row when Notion is off")

    monkeypatch.setattr(pipeline, "create_intake_page", _no_create)

    out = _run(pipeline.mint_random_alias_endpoint(None))  # None req is allowed
    assert out.alias == "acct-q@risingtidesviral.com"
    assert out.notion_page_id is None


# ── run_setup Flow Stage branch ──────────────────────────────────────────────
# The Flow Stage pipeline is the short path: verify email, write it back to
# Notion, (optional) Slack handoff, flip status to 'In Production'. It must NOT
# touch poster assignment / Telegram / R2 (that's the King Maker branch). Pin
# that the branch completes and stops at status_flip.


def test_run_setup_flow_stage_completes_without_km_steps(monkeypatch):
    page = {
        "name": "Flow Page",
        "pipeline": "Flow Stage",
        "email_alias": "acct-f@risingtidesviral.com",
        "fwd_destination": "henry@x.com",
        "notion_page_id": "np-flow",
    }
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline, "cf_get_config", lambda: dict(CFG))
    monkeypatch.setattr(pipeline, "set_page", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)

    writes = []

    async def _email_wb(pid, email=None, fwd_address=None):
        writes.append(("email", pid))

    async def _status(pid, status):
        writes.append(("status", status))

    monkeypatch.setattr(pipeline, "update_page_email_fields", _email_wb)
    monkeypatch.setattr(pipeline, "update_page_status", _status)
    # Slack off so the handoff step is a clean skip (not a hard dep here).
    monkeypatch.setattr(pipeline, "slack_configured", lambda: False)

    # If any KM-only step were reached it would need these; make them explode.
    monkeypatch.setattr(
        pipeline, "resolve_poster_for_page",
        lambda p: (_ for _ in ()).throw(AssertionError("KM step reached on Flow Stage")),
    )

    out = _run(pipeline.run_setup("acct:flow", pipeline.SetupRequest()))
    assert out["completed"] is True
    assert out["pipeline"] == "Flow Stage"
    assert out["steps"]["status_flip"]["new_status"] == "In Production"
    # No King Maker steps present.
    assert "poster_assign" not in out["steps"]
    assert "telegram_topic" not in out["steps"]
    assert "r2_prefix" not in out["steps"]
    assert ("status", "In Production") in writes


# ── get_workspace ────────────────────────────────────────────────────────────
# The King Maker operator console. Every external dependency (R2, poster
# resolution, cookie status) is optional and must degrade gracefully — an R2
# list failure or a missing poster must NOT 500 the whole workspace, it must
# surface as a field. The only hard error is a missing page (404).


def test_workspace_404_when_page_missing(monkeypatch):
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.get_workspace("acct:ghost"))
    assert ei.value.status_code == 404


def test_workspace_degrades_when_r2_unconfigured_and_no_poster(monkeypatch):
    """No R2 prefix, R2 not configured, no poster resolved, cookie lookup
    throws — the workspace must still return a complete skeleton with defaults
    rather than blowing up."""
    page = {"name": "Some Page", "pipeline": "King Maker Tech"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: False)
    monkeypatch.setattr(pipeline, "resolve_poster_for_page", lambda p: None)

    def _boom(name):
        raise RuntimeError("cookie store down")

    monkeypatch.setattr(pipeline, "get_cookie_status", _boom)

    ws = _run(pipeline.get_workspace("acct:x"))
    assert ws["r2"]["configured"] is False
    assert ws["r2"]["object_count"] == 0
    assert ws["telegram"]["poster_id"] is None
    # cookie lookup threw -> stays at the default "missing", never propagates
    assert ws["cookie_status"] == "missing"


def test_workspace_r2_list_error_surfaces_as_field(monkeypatch):
    """When R2 is configured and the page has a prefix but listing objects
    throws, the error is captured on workspace['r2']['error'] — not raised."""
    page = {"name": "P", "r2_prefix": "accounts/acct-x/", "r2_bucket": "b"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: True)

    def _boom(iid, max_keys=500):
        raise RuntimeError("r2 list 500")

    monkeypatch.setattr(pipeline.r2, "list_account_objects", _boom)
    monkeypatch.setattr(pipeline, "resolve_poster_for_page", lambda p: None)
    monkeypatch.setattr(pipeline, "get_cookie_status", lambda name: "valid")

    ws = _run(pipeline.get_workspace("acct:x"))
    assert "r2 list 500" in ws["r2"]["error"]
    assert ws["r2"]["object_count"] == 0
    assert ws["cookie_status"] == "valid"


def test_workspace_includes_poster_topic_when_resolved(monkeypatch):
    page = {"name": "P", "r2_prefix": "accounts/acct-x/", "r2_bucket": "b"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: True)
    monkeypatch.setattr(
        pipeline.r2, "list_account_objects", lambda iid, max_keys=500: [{"key": "a"}, {"key": "b"}]
    )
    poster = {
        "poster_id": "p1",
        "name": "Glitch",
        "chat_id": -100,
        "topics": {"acct:x": {"topic_id": 42, "topic_name": "P"}},
    }
    monkeypatch.setattr(pipeline, "resolve_poster_for_page", lambda p: poster)
    monkeypatch.setattr(pipeline, "get_cookie_status", lambda name: "valid")

    ws = _run(pipeline.get_workspace("acct:x"))
    assert ws["r2"]["object_count"] == 2
    assert ws["telegram"]["poster_id"] == "p1"
    assert "topic_id" not in ws["telegram"]


# ── presign_upload ───────────────────────────────────────────────────────────
# The browser-direct-to-R2 upload door. Three guard rails: 404 unknown page,
# 503 R2 unconfigured, 400 page with no R2 prefix (setup never ran). Only when
# all three pass do we hand back a presigned URL.


def test_presign_404_when_page_missing(monkeypatch):
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)
    req = pipeline.PresignUploadRequest(filename="v.mp4")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.presign_upload("acct:ghost", req))
    assert ei.value.status_code == 404


def test_presign_503_when_r2_unconfigured(monkeypatch):
    monkeypatch.setattr(pipeline, "get_page", lambda iid: {"r2_prefix": "x/"})
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: False)
    req = pipeline.PresignUploadRequest(filename="v.mp4")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.presign_upload("acct:x", req))
    assert ei.value.status_code == 503
    assert "r2 not configured" in ei.value.detail.lower()


def test_presign_400_when_no_r2_prefix(monkeypatch):
    monkeypatch.setattr(pipeline, "get_page", lambda iid: {"name": "P"})
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: True)
    req = pipeline.PresignUploadRequest(filename="v.mp4")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.presign_upload("acct:x", req))
    assert ei.value.status_code == 400
    assert "no r2 prefix" in ei.value.detail.lower()


def test_presign_happy_sanitizes_filename_and_returns_url(monkeypatch):
    """Path separators in the filename must be neutralized so a caller can't
    escape the account prefix (e.g. '../../etc'). The key is built from the
    sanitized name."""
    monkeypatch.setattr(pipeline, "get_page", lambda iid: {"r2_prefix": "accounts/acct-x/"})
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: True)
    monkeypatch.setattr(
        pipeline.r2, "account_key", lambda iid, name: f"accounts/{iid}/{name}"
    )
    monkeypatch.setattr(pipeline.r2, "presign_put", lambda key, content_type: f"https://r2/{key}")

    req = pipeline.PresignUploadRequest(filename="a/b\\c.mp4")
    out = _run(pipeline.presign_upload("acct:x", req))
    assert out["filename"].endswith("-a_b_c.mp4")
    assert "/" not in out["filename"]
    assert out["key"] == f"accounts/acct:x/{out['filename']}"
    assert out["url"].startswith("https://r2/")


def test_presign_same_filename_gets_distinct_keys(monkeypatch):
    """Two uploads named video.mp4 must not share an R2 key (no overwrite)."""
    monkeypatch.setattr(pipeline, "get_page", lambda iid: {"r2_prefix": "accounts/acct-x/"})
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: True)
    monkeypatch.setattr(
        pipeline.r2, "account_key", lambda iid, name: f"accounts/{iid}/{name}"
    )
    monkeypatch.setattr(pipeline.r2, "presign_put", lambda key, content_type: f"https://r2/{key}")
    upload_ids = iter((
        pipeline.uuid.UUID("12345678-9abc-4def-8123-456789abcdef"),
        pipeline.uuid.UUID("12345678-9abc-4def-8123-456789abcdee"),
    ))
    monkeypatch.setattr(pipeline.uuid, "uuid4", lambda: next(upload_ids))

    req = pipeline.PresignUploadRequest(filename="video.mp4")
    a = _run(pipeline.presign_upload("acct:x", req))
    b = _run(pipeline.presign_upload("acct:x", req))
    assert a["key"] != b["key"]
    assert a["filename"].endswith("-video.mp4")
    assert b["filename"].endswith("-video.mp4")


# ── page_health ──────────────────────────────────────────────────────────────
# Derived dashboard metrics. Like the workspace, every external call is
# best-effort: an R2 count failure or a cookie-status throw must be swallowed
# (the field keeps its default) rather than propagating. Only a missing page
# 404s.


def test_health_404_when_page_missing(monkeypatch):
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.page_health("acct:ghost"))
    assert ei.value.status_code == 404


def test_health_swallows_r2_and_cookie_errors(monkeypatch):
    """R2 count throws and cookie lookup throws — both must be caught so the
    health blob still returns with its defaults intact."""
    page = {"name": "P", "r2_prefix": "accounts/acct-x/"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: True)

    def _boom_count(iid):
        raise RuntimeError("r2 down")

    def _boom_cookie(name):
        raise RuntimeError("cookie down")

    monkeypatch.setattr(pipeline.r2, "count_account_objects", _boom_count)
    monkeypatch.setattr(pipeline, "resolve_poster_for_page", lambda p: None)
    monkeypatch.setattr(pipeline, "get_cookie_status", _boom_cookie)

    h = _run(pipeline.page_health("acct:x"))
    assert h["r2_count"] == 0
    assert h["cookie_status"] == "missing"
    assert h["has_r2_prefix"] is True
    assert "telegram_topic_present" not in h


def test_health_reports_counts_and_topic(monkeypatch):
    page = {"name": "P", "r2_prefix": "accounts/acct-x/", "email_alias": "a@b.com"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: True)
    monkeypatch.setattr(pipeline.r2, "count_account_objects", lambda iid: 37)
    monkeypatch.setattr(
        pipeline,
        "resolve_poster_for_page",
        lambda p: {"topics": {"acct:x": {"topic_name": "My Topic"}}},
    )
    monkeypatch.setattr(pipeline, "get_cookie_status", lambda name: "valid")

    h = _run(pipeline.page_health("acct:x"))
    assert h["r2_count"] == 37
    assert "telegram_topic_present" not in h
    assert h["has_email_alias"] is True
    assert h["cookie_status"] == "valid"


def _make_concurrent_pipeline_app() -> FastAPI:
    app = FastAPI()
    app.include_router(pipeline.router, prefix="/api/pipeline")

    @app.get("/api/health")
    async def _health():
        return {"ok": True}

    return app


def test_workspace_r2_list_runs_in_worker_thread_without_blocking_loop(monkeypatch):
    """Slow synchronous R2 listing in get_workspace must run off the event loop
    so concurrent requests (such as /api/health) are serviced while R2 blocks."""
    page = {"name": "P", "r2_prefix": "accounts/acct-x/", "r2_bucket": "b"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: True)
    monkeypatch.setattr(pipeline, "resolve_poster_for_page", lambda p: None)
    monkeypatch.setattr(pipeline, "get_cookie_status", lambda name: "valid")

    entered = threading.Event()
    release = threading.Event()
    helper_thread: threading.Thread | None = None
    unblocked_by_probe = False
    seen_args: tuple[str, int] | None = None

    def _blocking_list(iid, max_keys=500):
        nonlocal helper_thread, unblocked_by_probe, seen_args
        helper_thread = threading.current_thread()
        seen_args = (iid, max_keys)
        entered.set()
        unblocked_by_probe = release.wait(timeout=2.0)
        return [{"key": "accounts/acct-x/clip.mp4"}]

    monkeypatch.setattr(pipeline.r2, "list_account_objects", _blocking_list)

    async def _scenario():
        loop_thread = threading.current_thread()
        app = _make_concurrent_pipeline_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws_task = asyncio.create_task(client.get("/api/pipeline/acct:x/workspace"))
            deadline = asyncio.get_running_loop().time() + 2.0
            while not entered.is_set():
                assert asyncio.get_running_loop().time() < deadline
                await asyncio.sleep(0.005)

            health_resp = await client.get("/api/health")
            release.set()
            ws_resp = await ws_task
        return loop_thread, health_resp, ws_resp

    loop_thread, health_resp, ws_resp = _run(_scenario())
    assert unblocked_by_probe is True
    assert helper_thread is not None
    assert helper_thread is not loop_thread
    assert seen_args == ("acct:x", 500)
    assert health_resp.status_code == 200
    assert health_resp.json() == {"ok": True}
    assert ws_resp.status_code == 200
    assert ws_resp.json()["r2"]["object_count"] == 1


def test_page_health_r2_count_runs_in_worker_thread_without_blocking_loop(monkeypatch):
    """Slow synchronous R2 counting in page_health must run off the event loop
    so concurrent requests (such as /api/health) are serviced while R2 blocks."""
    page = {"name": "P", "r2_prefix": "accounts/acct-x/"}
    monkeypatch.setattr(pipeline, "get_page", lambda iid: dict(page))
    monkeypatch.setattr(pipeline.r2, "is_configured", lambda: True)
    monkeypatch.setattr(pipeline, "get_cookie_status", lambda name: "valid")

    entered = threading.Event()
    release = threading.Event()
    helper_thread: threading.Thread | None = None
    unblocked_by_probe = False
    seen_iid: str | None = None

    def _blocking_count(iid):
        nonlocal helper_thread, unblocked_by_probe, seen_iid
        helper_thread = threading.current_thread()
        seen_iid = iid
        entered.set()
        unblocked_by_probe = release.wait(timeout=2.0)
        return 42

    monkeypatch.setattr(pipeline.r2, "count_account_objects", _blocking_count)

    async def _scenario():
        loop_thread = threading.current_thread()
        app = _make_concurrent_pipeline_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            page_task = asyncio.create_task(client.get("/api/pipeline/acct:x/health"))
            deadline = asyncio.get_running_loop().time() + 2.0
            while not entered.is_set():
                assert asyncio.get_running_loop().time() < deadline
                await asyncio.sleep(0.005)

            health_resp = await client.get("/api/health")
            release.set()
            page_resp = await page_task
        return loop_thread, health_resp, page_resp

    loop_thread, health_resp, page_resp = _run(_scenario())
    assert unblocked_by_probe is True
    assert helper_thread is not None
    assert helper_thread is not loop_thread
    assert seen_iid == "acct:x"
    assert health_resp.status_code == 200
    assert health_resp.json() == {"ok": True}
    assert page_resp.status_code == 200
    assert page_resp.json()["r2_count"] == 42


# ── intake password: server-owned, fail closed ───────────────────────────────
# DEFAULT_INTAKE_PASSWORD is the password written to each new intake's Notion
# row. It must come only from the server environment. When it is unset or
# blank, /mint-alias and /intake refuse with a typed 503 before minting an
# alias or writing Notion/roster state; there is no hard-coded fallback.


def _forbid(name):
    async def _async_forbidden(*args, **kwargs):
        raise AssertionError(f"{name} must not run when the intake password is unset")

    return _async_forbidden


def _forbid_intake_side_effects(monkeypatch):
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    for name in ("_mint_random_alias", "create_intake_page", "update_intake_page", "sync_into_roster"):
        monkeypatch.setattr(pipeline, name, _forbid(name))

    def _no_set_page(*args, **kwargs):
        raise AssertionError("roster must not be written when the intake password is unset")

    import services.roster as roster_service

    monkeypatch.setattr(roster_service, "set_page", _no_set_page)


@pytest.mark.parametrize("value", [None, "", "   "])
def test_mint_alias_503_when_intake_password_not_configured(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("DEFAULT_INTAKE_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("DEFAULT_INTAKE_PASSWORD", value)
    _forbid_intake_side_effects(monkeypatch)
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.mint_random_alias_endpoint(pipeline.MintAliasRequest(pipeline="Flow Stage")))
    assert ei.value.status_code == 503
    assert ei.value.detail == "intake_password_not_configured"


@pytest.mark.parametrize("notion_page_id", [None, "notion-123"])
@pytest.mark.parametrize("value", [None, "", "   "])
def test_submit_intake_503_when_intake_password_not_configured(monkeypatch, value, notion_page_id):
    if value is None:
        monkeypatch.delenv("DEFAULT_INTAKE_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("DEFAULT_INTAKE_PASSWORD", value)
    _forbid_intake_side_effects(monkeypatch)
    req = pipeline.IntakeRequest(
        account_username="newhandle",
        email_alias="acct-n@risingtidesviral.com",
        notion_page_id=notion_page_id,
    )
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.submit_intake(req))
    assert ei.value.status_code == 503
    assert ei.value.detail == "intake_password_not_configured"


def test_mint_alias_writes_configured_intake_password(monkeypatch):
    monkeypatch.setenv("DEFAULT_INTAKE_PASSWORD", "  configured-placeholder  ")

    async def _mint(pipeline=None, destination_override=None, desired_local=None):
        return {"alias": "acct-p@risingtidesviral.com", "destination": "d@x.com", "rule_id": "r9"}

    monkeypatch.setattr(pipeline, "_mint_random_alias", _mint)
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    seen = {}

    async def _create(**kwargs):
        seen.update(kwargs)
        return {"id": "notion-p"}

    monkeypatch.setattr(pipeline, "create_intake_page", _create)
    out = _run(pipeline.mint_random_alias_endpoint(pipeline.MintAliasRequest()))
    assert out.notion_page_id == "notion-p"
    assert seen["password"] == "configured-placeholder"


def test_submit_intake_create_path_writes_configured_intake_password(monkeypatch):
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    seen = {}

    async def _create(**kwargs):
        seen.update(kwargs)
        return {"id": "notion-new"}

    async def _sync():
        return {"added": 1, "updated": 0}

    monkeypatch.setattr(pipeline, "create_intake_page", _create)
    monkeypatch.setattr(pipeline, "update_intake_page", _forbid("update_intake_page"))
    monkeypatch.setattr(pipeline, "sync_into_roster", _sync)
    import services.roster as roster_service

    monkeypatch.setattr(roster_service, "set_page", lambda *a, **k: None)
    req = pipeline.IntakeRequest(account_username="newhandle", email_alias="acct-n@risingtidesviral.com")
    out = _run(pipeline.submit_intake(req))
    assert out["ok"] is True
    assert out["notion_page_id"] == "notion-new"
    assert seen["password"] == TEST_INTAKE_PASSWORD


def test_backend_has_no_intake_password_fallback():
    """No getenv/environ.get of DEFAULT_INTAKE_PASSWORD may carry a default."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    offenders = []
    for path in root.rglob("*.py"):
        if any(part in {"node_modules", ".venv", "venv", ".git"} for part in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        consts = {
            node.targets[0].id: node.value.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant)
        }
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"getenv", "get"} and node.args):
                continue
            key = node.args[0]
            name = key.value if isinstance(key, ast.Constant) else consts.get(getattr(key, "id", None))
            if name == "DEFAULT_INTAKE_PASSWORD" and (len(node.args) > 1 or node.keywords):
                offenders.append(f"{path.relative_to(root)}:{node.lineno}")
    assert not offenders, f"DEFAULT_INTAKE_PASSWORD read with a fallback default: {offenders}"


# ── intake password: retired values and invisible characters ─────────────────
# Retired (exposed) intake passwords are refused by SHA-256 digest; the
# plaintext never appears in the repo. Zero-width characters are removed before
# the blank and retired checks so a pasted invisible value cannot pass as set
# and an embedded one cannot slip a retired value past the digest check.

_ZW = "\u200b\u200c\u200d\u2060\ufeff"


def _call_intake_endpoint(kind):
    if kind == "mint":
        return pipeline.mint_random_alias_endpoint(pipeline.MintAliasRequest(pipeline="Flow Stage"))
    req = pipeline.IntakeRequest(
        account_username="newhandle",
        email_alias="acct-n@risingtidesviral.com",
        notion_page_id="notion-123" if kind == "intake-patch" else None,
    )
    return pipeline.submit_intake(req)


_ENDPOINTS = ["mint", "intake-patch", "intake-create"]


def test_retired_digests_match_the_shipped_literal_guard():
    from tests.test_no_shipped_default_password import FORBIDDEN_LITERAL_DIGESTS

    assert pipeline.RETIRED_INTAKE_PASSWORD_SHA256 == frozenset(FORBIDDEN_LITERAL_DIGESTS)


@pytest.mark.parametrize("kind", _ENDPOINTS)
@pytest.mark.parametrize("raw", [
    "retired-dummy-value",
    "  retired-dummy-value \n",
    "\ufeffretired-dummy-value\u200b",
    "retired-\u200ddummy-\u2060value",
])
def test_intake_503_when_intake_password_is_retired(monkeypatch, kind, raw):
    import hashlib

    digest = hashlib.sha256(b"retired-dummy-value").hexdigest()
    monkeypatch.setattr(pipeline, "RETIRED_INTAKE_PASSWORD_SHA256", frozenset({digest}))
    monkeypatch.setenv("DEFAULT_INTAKE_PASSWORD", raw)
    _forbid_intake_side_effects(monkeypatch)
    with pytest.raises(HTTPException) as ei:
        _run(_call_intake_endpoint(kind))
    assert ei.value.status_code == 503
    assert ei.value.detail == "intake_password_retired"


@pytest.mark.parametrize("kind", _ENDPOINTS)
@pytest.mark.parametrize("raw", list(_ZW) + [_ZW, f" \t{_ZW}\n ", "\u200b \ufeff"])
def test_intake_503_when_intake_password_is_only_invisible(monkeypatch, kind, raw):
    monkeypatch.setenv("DEFAULT_INTAKE_PASSWORD", raw)
    _forbid_intake_side_effects(monkeypatch)
    with pytest.raises(HTTPException) as ei:
        _run(_call_intake_endpoint(kind))
    assert ei.value.status_code == 503
    assert ei.value.detail == "intake_password_not_configured"


@pytest.mark.parametrize("raw,expected", [
    ("new-intake-placeholder", "new-intake-placeholder"),
    ("\ufeff new-intake-placeholder\u200b ", "new-intake-placeholder"),
])
def test_valid_new_intake_password_is_written(monkeypatch, raw, expected):
    monkeypatch.setenv("DEFAULT_INTAKE_PASSWORD", raw)
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    seen = {}

    async def _mint(pipeline=None, destination_override=None, desired_local=None):
        return {"alias": "acct-v@risingtidesviral.com", "destination": "d@x.com", "rule_id": "rv"}

    async def _create(**kwargs):
        seen.update(kwargs)
        return {"id": "notion-v"}

    monkeypatch.setattr(pipeline, "_mint_random_alias", _mint)
    monkeypatch.setattr(pipeline, "create_intake_page", _create)
    out = _run(pipeline.mint_random_alias_endpoint(pipeline.MintAliasRequest()))
    assert out.notion_page_id == "notion-v"
    assert seen["password"] == expected


# ── submit_intake: CF rule lifecycle across Notion / sync failures ────────────
# A rule minted by /intake must not be orphaned in Cloudflare when the Notion
# write fails, and its id must reach the roster row even when the follow-up
# roster sync fails (Run Setup skips a remint only when it sees email_rule_id).


def _mint_result(alias_local, rule_id):
    async def _mint(pipeline=None, destination_override=None, desired_local=None):
        return {
            "alias": f"{alias_local}@risingtidesviral.com",
            "destination": "d@x.com",
            "rule_id": rule_id,
        }

    return _mint


def test_submit_intake_deletes_minted_rule_when_notion_create_fails(monkeypatch):
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    monkeypatch.setattr(pipeline, "list_all_pages", lambda: [])
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)

    async def _boom(**kwargs):
        raise RuntimeError("notion create 500")

    deleted = []

    async def _delete(rule_id):
        deleted.append(rule_id)
        return True

    def _no_set_page(*a, **k):
        raise AssertionError("roster must not change for a failed Notion write")

    monkeypatch.setattr(pipeline, "_mint_random_alias", _mint_result("acct-o", "rule-orphan-1"))
    monkeypatch.setattr(pipeline, "create_intake_page", _boom)
    monkeypatch.setattr(pipeline, "update_intake_page", _forbid("update_intake_page"))
    monkeypatch.setattr(pipeline, "sync_into_roster", _forbid("sync_into_roster"))
    monkeypatch.setattr(pipeline, "cf_delete_rule", _delete)

    import services.roster as roster_service

    monkeypatch.setattr(roster_service, "set_page", _no_set_page)

    req = pipeline.IntakeRequest(account_username="orphanhandle")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.submit_intake(req))
    assert ei.value.status_code == 500
    assert deleted == ["rule-orphan-1"]


def test_submit_intake_deletes_minted_rule_when_notion_update_fails(monkeypatch):
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    monkeypatch.setattr(pipeline, "list_all_pages", lambda: [])
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)
    monkeypatch.setattr(pipeline, "has_control_plane_credential", lambda *a: True)

    async def _boom(*a, **k):
        raise httpx.HTTPStatusError(
            "notion patch 502",
            request=httpx.Request("PATCH", "http://notion.test/pages/x"),
            response=httpx.Response(502, request=httpx.Request("PATCH", "http://notion.test/pages/x")),
        )

    deleted = []

    async def _delete(rule_id):
        deleted.append(rule_id)
        return True

    monkeypatch.setattr(pipeline, "_mint_random_alias", _mint_result("acct-u", "rule-orphan-2"))
    monkeypatch.setattr(pipeline, "update_intake_page", _boom)
    monkeypatch.setattr(pipeline, "create_intake_page", _forbid("create_intake_page"))
    monkeypatch.setattr(pipeline, "sync_into_roster", _forbid("sync_into_roster"))
    monkeypatch.setattr(pipeline, "cf_delete_rule", _delete)

    import services.roster as roster_service

    def _no_set_page(*a, **k):
        raise AssertionError("roster must not change for a failed Notion write")

    monkeypatch.setattr(roster_service, "set_page", _no_set_page)

    req = pipeline.IntakeRequest(
        account_username="updatehandle",
        notion_page_id="0123456789abcdef0123456789abcdef",
    )
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.submit_intake(req))
    assert ei.value.status_code == 502
    assert deleted == ["rule-orphan-2"]


def test_submit_intake_delete_failure_does_not_mask_notion_error(monkeypatch):
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    monkeypatch.setattr(pipeline, "list_all_pages", lambda: [])
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)

    async def _boom(**kwargs):
        raise RuntimeError("notion create 500")

    async def _delete(rule_id):
        raise RuntimeError("cf down")

    monkeypatch.setattr(pipeline, "_mint_random_alias", _mint_result("acct-d", "rule-orphan-3"))
    monkeypatch.setattr(pipeline, "create_intake_page", _boom)
    monkeypatch.setattr(pipeline, "cf_delete_rule", _delete)

    req = pipeline.IntakeRequest(account_username="deletefailhandle")
    with pytest.raises(HTTPException) as ei:
        _run(pipeline.submit_intake(req))
    assert ei.value.status_code == 500


def test_submit_intake_persists_rule_when_sync_fails(monkeypatch):
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    monkeypatch.setattr(pipeline, "list_all_pages", lambda: [])
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)

    async def _create(**kwargs):
        return {"id": "notion-s"}

    async def _sync():
        raise RuntimeError("notion sync 500")

    async def _no_delete(rule_id):
        raise AssertionError("a persisted rule must not be deleted")

    saved = {}

    def _set_page(iid, data):
        saved.setdefault(iid, {}).update(data)
        return saved[iid]

    monkeypatch.setattr(pipeline, "_mint_random_alias", _mint_result("acct-s", "rule-keep-1"))
    monkeypatch.setattr(pipeline, "create_intake_page", _create)
    monkeypatch.setattr(pipeline, "update_intake_page", _forbid("update_intake_page"))
    monkeypatch.setattr(pipeline, "sync_into_roster", _sync)
    monkeypatch.setattr(pipeline, "cf_delete_rule", _no_delete)

    import services.roster as roster_service

    monkeypatch.setattr(roster_service, "set_page", _set_page)

    # A handle with a dot: the Notion sync keys rows on mint_integration_id.
    req = pipeline.IntakeRequest(account_username="new.artist")
    out = _run(pipeline.submit_intake(req))
    assert out["ok"] is True
    assert out["synced"] is False
    row = saved.get(pipeline.mint_integration_id("new.artist"))
    assert row is not None
    assert row["email_alias"] == "acct-s@risingtidesviral.com"
    assert row["email_rule_id"] == "rule-keep-1"
    assert row["fwd_destination"] == "d@x.com"


def test_submit_intake_step1_alias_keeps_stored_rule_id(monkeypatch):
    """An alias minted in step 1 carries no rule id here; intake must not
    write a blank email_rule_id over the id Run Setup needs to skip a remint."""
    monkeypatch.setattr(pipeline, "notion_configured", lambda: True)
    monkeypatch.setattr(pipeline, "list_all_pages", lambda: [])
    monkeypatch.setattr(pipeline, "get_page", lambda iid: None)
    monkeypatch.setattr(pipeline, "_mint_random_alias", _forbid("_mint_random_alias"))

    async def _create(**kwargs):
        return {"id": "notion-k"}

    async def _sync():
        return {"added": 1, "updated": 0}

    written = {}

    def _set_page(iid, data):
        written.setdefault(iid, {}).update(data)
        return written[iid]

    monkeypatch.setattr(pipeline, "create_intake_page", _create)
    monkeypatch.setattr(pipeline, "update_intake_page", _forbid("update_intake_page"))
    monkeypatch.setattr(pipeline, "sync_into_roster", _sync)

    import services.roster as roster_service

    monkeypatch.setattr(roster_service, "set_page", _set_page)

    req = pipeline.IntakeRequest(
        account_username="step1handle",
        email_alias="acct-step1@risingtidesviral.com",
        fwd_destination="Jay <jay@x.com>",
    )
    out = _run(pipeline.submit_intake(req))
    assert out["ok"] is True and out["synced"] is True
    row = written.get(pipeline.mint_integration_id("step1handle"))
    assert row is not None
    assert row["email_alias"] == "acct-step1@risingtidesviral.com"
    assert row["fwd_destination"] == "Jay <jay@x.com>"
    assert "email_rule_id" not in row
