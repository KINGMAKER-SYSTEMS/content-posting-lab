"""Control Plane projection of Master Pages and commissioned format contracts."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

import anyio
from fastapi import APIRouter, Depends, Header, HTTPException

from routers.control_plane_recipes import (
    LANE as CONTROL_PLANE_LANE,
    list_registered_recipes,
    require_control_plane_bearer,
)
from services.content_engine_registry import load_content_engines, load_engine_registry
from services.content_format_contracts import load_format_contracts
from services.control_plane_generation import typed_recipe_spec
from services.control_plane_job_store import LANE_RE, RESPONSE_SCHEMA
from services.master_pages_contract import (
    canonical_intent,
    intent_hash,
    SCHEMA as MASTER_PAGES_SCHEMA,
)
from services.roster_public import require_roster_auth


router = APIRouter()


# The ONLY roster fields the snapshot may carry. The roster cache holds
# account credentials (password, signup_email, fwd_address, email aliases,
# drive folder ids) because other parts of the Lab need them; the control
# plane does not, and a fleet-wide machine endpoint that leaked them would be
# a credential dump with a schema version on it. Anything not listed here
# does not cross the boundary.
ROSTER_SNAPSHOT_FIELDS = (
    "pageId", "handle", "group", "groupLabel", "pageType", "accountType",
    "posterName", "status", "project", "tiktokUrl", "notionPageId", "source",
    "contentNiche", "contentEngine", "automationMode", "vaultUrl", "pipeline",
    "soundsReference", "archived",
)

MAX_ROSTER_PAGES = 500


_FORMAT_READ_LIMITER = anyio.CapacityLimiter(2)


@router.get("/v1/format-contracts")
async def format_contract_status(
    x_rt_lane: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Machine-readable creative definition and commissioning status.

    The response contains no prompt text or secrets. It is service-authenticated
    because it is a fleet-wide read model for the control plane and dossier UI,
    not a public recipe catalog. Incomplete formats remain present with exact
    missing dimensions so the UI never substitutes a similarly named engine.
    """
    if x_rt_lane != CONTROL_PLANE_LANE:
        raise HTTPException(status_code=400, detail="X-RT-Lane header is invalid")
    require_control_plane_bearer(authorization)
    return await anyio.to_thread.run_sync(
        _format_contract_snapshot, limiter=_FORMAT_READ_LIMITER,
    )


def _format_contract_snapshot() -> dict[str, Any]:
    try:
        contracts, contracts_hash = load_format_contracts()
        profiles, registry_hash = load_engine_registry()
        engines, engines_hash = load_content_engines()
    except (OSError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(
            status_code=503, detail="content format contracts are unavailable",
        ) from error

    formats = []
    for format_slug in sorted(contracts):
        contract = contracts[format_slug]
        profile = profiles[format_slug]
        formats.append({
            "formatSlug": format_slug,
            "contentNiche": contract.content_niche,
            "contentEngine": contract.content_engine,
            "materialSource": contract.material_source,
            "assetType": contract.asset_type,
            "definitionStatus": contract.definition_status,
            "executionStatus": profile.execution_status,
            "creativeAuthority": (
                {
                    "kind": contract.creative_authority.kind,
                    "id": contract.creative_authority.authority_id,
                    "version": contract.creative_authority.version,
                }
                if contract.creative_authority is not None else None
            ),
            "dimensions": contract.dimensions,
            "output": contract.output,
            "reviewAuthority": contract.review_authority,
            "reviewGates": list(contract.review_gates),
            "distribution": contract.distribution,
            "definitionGaps": list(contract.definition_gaps),
            "formatContractVersion": profile.format_contract_version,
            "executor": (
                {
                    "kind": profile.executor_kind,
                    "id": profile.executor_id,
                    "version": profile.executor_version,
                    "maxQuantity": profile.max_quantity,
                }
                if profile.execution_status == "commissioned" else None
            ),
        })
    return {
        "schema": "content-lab.format-contract-status.v1",
        "contractsRegistryVersion": "sha256:" + contracts_hash,
        "engineRegistryVersion": "sha256:" + registry_hash,
        # THE ONE ENGINE LIST (B9). The Worker takes its engine names and
        # labels from here, recomputes contentEnginesVersion over `engines`
        # and fails closed when it differs (scheduler/formatAuthority.js).
        "contentEnginesVersion": engines_hash,
        "engines": [
            {
                "engine": engine.engine,
                "label": engine.label,
                "materialSource": engine.material_source,
                "executorKind": engine.executor_kind,
            }
            for engine in sorted(engines.values(), key=lambda entry: entry.engine)
        ],
        "formats": formats,
    }


def _snapshot_page(page: dict[str, Any]) -> dict[str, Any] | None:
    """One roster row, reduced to exactly the ontology the plane reconciles.

    Every field is explicit — a null is a true statement ("Notion does not
    say"), never a dropped key, so the plane can tell "unknown" from
    "absent" and raise a blocker instead of guessing a lane or page type.
    """
    page_id = str(page.get("integration_id") or "").strip()
    # TikTok handles are lowercase, and ShipStream's vault registration refuses
    # any other spelling. Notion titles are typed by hand ("Oceaneyes7764"),
    # so the handle crosses in the spelling TikTok and the vault use.
    handle = str(page.get("name") or "").strip().lower()
    if not page_id or not handle:
        # A row with no stable identity cannot be reconciled to anything —
        # including it would give the plane a page it can never address.
        return None
    snapshot = {
        "pageId": page_id,
        "handle": handle,
        "group": page.get("group") or None,
        "groupLabel": page.get("group_label") or None,
        "pageType": page.get("page_type") or None,
        # The page's niche from Master Pages — the routing vocabulary the
        # plane's caption themes and campaign routing intersect with.
        "contentNiche": page.get("content_niche") or None,
        "accountType": page.get("account_type") or None,
        # Master Pages declares which existing Content Lab backend creates new
        # clips and where that page's output belongs. These are ontology, not
        # Railway-volume media pointers.
        "contentEngine": page.get("content_engine") or None,
        "automationMode": page.get("automation_mode") or None,
        "vaultUrl": page.get("vault_url") or None,
        "pipeline": page.get("pipeline") or None,
        "soundsReference": page.get("sounds_reference") or None,
        "archived": bool(page.get("archived")),
        "posterName": page.get("poster_name") or None,
        "status": page.get("status") or None,
        # Historical Content Lab project linkage. It is roster context, never
        # an execution grant: only a hash-bound dossier publication resolved
        # through the content-engine registry becomes a capability.
        "project": page.get("project") or None,
        "tiktokUrl": page.get("tiktok_url") or None,
        "notionPageId": page.get("notion_page_id") or None,
        # "notion" for CRM-synced rows; null for legacy rows that predate the
        # Notion sync. The plane needs to know whose ontology a row speaks.
        "source": page.get("source") or None,
    }

    return {key: value for key, value in snapshot.items() if key in ROSTER_SNAPSHOT_FIELDS}


def _roster_projection() -> tuple[dict[str, Any], bool]:
    """Build the one canonical Master Pages projection shared by both routes.

    Refresh returns only its count and content hash, while GET returns the rows.
    A consumer can therefore prove the snapshot it read is the exact projection
    produced by the completed refresh without comparing it to raw Notion rows.
    """
    from services.roster import ROSTER_PATH, list_all_pages

    pages: list[dict[str, Any]] = []
    for raw in list_all_pages():
        if raw.get("source") != "notion":
            continue
        page = _snapshot_page(raw)
        if page is not None:
            pages.append(page)
    pages.sort(key=lambda page: page["pageId"])
    projection_complete = len(pages) <= MAX_ROSTER_PAGES
    pages = pages[:MAX_ROSTER_PAGES]

    canonical = json.dumps(pages, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    version = "r" + digest[:12]

    captured_at = None
    try:
        captured_at = datetime.fromtimestamp(
            ROSTER_PATH.stat().st_mtime, timezone.utc
        ).isoformat()
    except OSError:
        # No cache, no freshness claim. The snapshot is empty in that case
        # anyway; the plane's reconcile treats an empty snapshot as "say
        # nothing", never as "the fleet is gone".
        pass

    return (
        {
            "schema": RESPONSE_SCHEMA,
            "snapshotVersion": version,
            "projectionHash": "sha256:" + digest,
            "capturedAt": captured_at,
            "pages": pages,
        },
        projection_complete,
    )


def _current_master_pages_intent(
    page_id: str,
    asserted: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str] | None:
    """Resolve current Notion intent onto one operational control-plane id.

    Content Lab's roster cache mints a stable local integration id, while the
    posting Rail already owns the durable page id used by policies, slots and
    buckets. When those ids differ, the immutable Notion page id plus handle
    are the source identity; the caller's page id is only the operational
    binding. All other Master Pages fields must still match exactly.
    """
    from services.roster import list_all_pages

    matches = []
    for raw in list_all_pages():
        snapshot = _snapshot_page(raw)
        if snapshot is None:
            continue
        exact_id = str(raw.get("integration_id") or "").strip() == page_id
        asserted_identity = (
            isinstance(asserted, dict)
            and isinstance(asserted.get("notionPageId"), str)
            and bool(asserted["notionPageId"].strip())
            and snapshot.get("notionPageId") == asserted.get("notionPageId")
            and str(snapshot.get("handle") or "").casefold()
                == str(asserted.get("handle") or "").casefold()
        )
        if not exact_id and not asserted_identity:
            continue
        candidate = {"schema": MASTER_PAGES_SCHEMA, **snapshot}
        candidate["pageId"] = page_id
        matches.append(candidate)
    if len(matches) != 1:
        return None
    canonical = canonical_intent(matches[0], expected_page_id=page_id)
    if canonical is None:
        return None
    return canonical, intent_hash(canonical)


def _current_intent_for_capabilities(
    page_id: str,
) -> tuple[dict[str, Any], str] | None:
    """Resolve canonical and pre-canonical operational capability callers.

    Canonical ids resolve directly from the roster.  An older operational id
    has no standalone roster row, so its own registered publication supplies
    only the immutable Notion identity needed to ask the same roster resolver.
    The returned intent is still rebuilt from the current roster and stale
    publication fields remain unable to pass the later binding check.
    """
    direct = _current_master_pages_intent(page_id)
    if direct is not None:
        return direct
    candidates: dict[str, tuple[dict[str, Any], str]] = {}
    for publication in list_registered_recipes(page_id):
        spec = typed_recipe_spec(publication)
        asserted = spec.get("masterPages") if isinstance(spec, dict) else None
        resolved = _current_master_pages_intent(page_id, asserted)
        if resolved is not None:
            candidates[resolved[1]] = resolved
    return next(iter(candidates.values())) if len(candidates) == 1 else None


@router.get("/v1/roster", dependencies=[Depends(require_roster_auth)])
def roster_snapshot(
    x_rt_lane: str | None = Header(default=None),
) -> dict[str, Any]:
    """Versioned snapshot of the Notion-informed roster, for plane reconcile.

    This is the ONLY door the Master Pages ontology walks through on its way
    to the control plane — the plane runs no Notion client of its own, by
    design. Notion syncs into the roster cache (services/notion_pages.py),
    and this answers with what that cache currently says, content-hashed so
    the plane can tell "the fleet changed" from "it did not" without
    diffing 100+ rows.

    The snapshot speaks the Lab's own vocabulary (group: WARNER / ATLANTIC /
    INTERNAL; project = recipe id). Mapping groups to the plane's lanes is
    the plane's business — a contract that answered in the consumer's
    vocabulary would couple every other consumer to it too.

    `capturedAt` is the roster cache's own mtime: the honest answer to "how
    fresh is this" is "when the last Notion sync landed", not "when you
    asked". X-RT-Lane is required for the same reason capabilities requires
    a page id — these endpoints answer scoped machine callers, not bare
    crawlers.
    """
    if not x_rt_lane or not LANE_RE.match(x_rt_lane):
        raise HTTPException(status_code=400, detail="X-RT-Lane header is required")

    projection, _ = _roster_projection()
    return projection


@router.post("/v1/roster/refresh")
async def refresh_roster_snapshot(
    x_rt_lane: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Refresh the Notion cache without returning credential-bearing rows.

    The control-plane cron calls this immediately before reading the sanitized
    snapshot above. The existing operator sync response includes the full
    internal roster, so it is intentionally not reused as a machine contract.
    """
    if not x_rt_lane or not LANE_RE.match(x_rt_lane):
        raise HTTPException(status_code=400, detail="X-RT-Lane header is required")
    require_control_plane_bearer(authorization)

    from services.notion_pages import is_configured, sync_into_roster

    if not is_configured():
        raise HTTPException(status_code=503, detail="Notion roster is not configured")
    try:
        result = await sync_into_roster()
    except Exception:
        raise HTTPException(status_code=502, detail="Notion roster refresh failed")

    errors = result.get("errors") if isinstance(result, dict) else None
    error_count = len(errors) if isinstance(errors, list) else 0
    projection, projection_complete = _roster_projection()
    return {
        "schema": RESPONSE_SCHEMA,
        "added": int(result.get("added", 0)),
        "updated": int(result.get("updated", 0)),
        "totalInNotion": int(result.get("total_in_notion", 0)),
        "projectedCount": len(projection["pages"]),
        "snapshotVersion": projection["snapshotVersion"],
        "projectionHash": projection["projectionHash"],
        "complete": error_count == 0 and projection_complete,
        "errorCount": error_count,
    }
