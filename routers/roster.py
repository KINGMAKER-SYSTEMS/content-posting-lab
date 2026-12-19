"""
Page roster router.
Manages assignment of Postiz integrations (pages) to projects,
and linking of Google Drive folders to pages.

Credential boundary: the roster cache holds account credentials (signup
email, password, forwarding address, email alias/rule). None of them is ever
serialised by this router -- every row goes through
services.roster_public.public_page and every JSON body through
scrub_credentials (see _CredentialGuardRoute). Routes that no unauthenticated
UI calls require the machine credential (require_roster_auth).
"""

import os
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from project_manager import get_project, sanitize_project_name
from services.roster import (
    get_page,
    list_all_pages,
    list_pages_for_project,
    load_roster,
    mutate_roster,
    parse_drive_folder_id,
    remove_page,
    save_roster,
    set_page,
)
from services.master_pages_contract import EXTERNAL_PAGE_SOURCES
from services.roster_public import (
    CredentialGuardRoute,
    public_page,
    public_pages,
    require_roster_auth,
)

# Regex to strip emoji and other non-alphanumeric/space characters for dedup matching
_EMOJI_RE = re.compile(
    r"[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF\U0001F680-\U0001F6FF"
    r"\U0001F1E0-\U0001F1FF\U00002702-\U000027B0\U000024C2-\U0001F251"
    r"\U0001F900-\U0001F9FF\U0001FA00-\U0001FA6F\U0001FA70-\U0001FAFF"
    r"\U00002600-\U000026FF\U0000FE0F\U0000200D]+",
    re.UNICODE,
)


def _normalize_name(name: str) -> str:
    """Normalize a page name for dedup: lowercase, strip emoji, collapse whitespace."""
    name = _EMOJI_RE.sub("", name)
    return re.sub(r"\s+", " ", name).lower().strip()


# Kept under its original name for the tests that pin it.
_CredentialGuardRoute = CredentialGuardRoute


router = APIRouter(route_class=_CredentialGuardRoute)


# ── Roster CRUD ────────────────────────────────────────────────────────────


class UpdatePageRequest(BaseModel):
    project: str | None = None
    drive_folder_url: str | None = None


@router.get("/")
async def list_roster():
    """List all pages in the roster."""
    return {"pages": public_pages(list_all_pages())}


@router.get("/project/{project_name}")
async def get_project_pages(project_name: str):
    """List pages assigned to a specific project."""
    return {"pages": public_pages(list_pages_for_project(project_name))}


@router.put("/{integration_id}")
async def update_page(integration_id: str, req: UpdatePageRequest):
    """Update an existing page in the roster."""
    if get_page(integration_id) is None:
        raise HTTPException(status_code=404, detail="Page not found in roster")
    data: dict = {}
    if "project" in req.model_fields_set:
        project = (req.project or "").strip() or None
        if project is not None:
            try:
                project = sanitize_project_name(project)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if get_project(project) is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"project not found: {project}",
                )
        data["project"] = project
    if req.drive_folder_url is not None:
        data["drive_folder_url"] = req.drive_folder_url
        folder_id = parse_drive_folder_id(req.drive_folder_url)
        if req.drive_folder_url and not folder_id:
            raise HTTPException(
                status_code=400,
                detail="Could not parse Google Drive folder ID from URL",
            )
        data["drive_folder_id"] = folder_id
    entry = set_page(integration_id, data)
    return {"page": public_page(entry)}


@router.delete("/{integration_id}", dependencies=[Depends(require_roster_auth)])
async def delete_page(integration_id: str):
    """Remove a page from the roster. Machine credential required: no UI calls this."""
    removed = remove_page(integration_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Page not found in roster")
    return {"deleted": True}


# ── Dedup ────────────────────────────────────────────────────────────────


@router.get("/duplicates")
async def find_duplicates():
    """Audit roster for duplicate page names."""
    from collections import defaultdict

    roster = load_roster()
    pages = roster["pages"]

    # Group by normalized name (strips emoji, lowercases, collapses whitespace)
    by_name: dict[str, list[str]] = defaultdict(list)
    for ig_id, page in pages.items():
        key = _normalize_name(page.get("name") or ig_id)
        by_name[key].append(ig_id)

    duplicates = []
    for name, ids in sorted(by_name.items()):
        if len(ids) <= 1:
            continue

        entries = []
        for ig_id in ids:
            page = pages[ig_id]
            entries.append({
                "integration_id": ig_id,
                "name": page.get("name", ""),
                "provider": page.get("provider", ""),
                "has_project": bool(page.get("project")),
                "has_drive": bool(page.get("drive_folder_id")),
            })

        duplicates.append({"name": name, "count": len(ids), "entries": entries})

    return {
        "total_pages": len(pages),
        "duplicate_names": len(duplicates),
        "duplicates": duplicates,
    }


@router.post("/dedup", dependencies=[Depends(require_roster_auth)])
async def dedup_roster():
    """Remove duplicate roster entries, keeping the most complete record."""
    from collections import defaultdict

    removed_ids: list[str] = []
    removed_names: list[str] = []

    # One locked load-mutate-save transaction: reading the roster for the
    # decision and deleting the losers happen under ROSTER_PATH's lock, so
    # concurrent set_page / remove_page callers (email_routing, pipeline,
    # notion sync) are serialized against the whole decision instead of being
    # clobbered by one remove_page per row.
    with mutate_roster() as roster_data:
        pages = roster_data["pages"]

        by_name: dict[str, list[str]] = defaultdict(list)
        for ig_id, page in pages.items():
            # External rows are exact machine-owned identities, not alternate
            # provider integrations. Never merge their assets or delete by name.
            if page.get("source") in EXTERNAL_PAGE_SOURCES:
                continue
            key = _normalize_name(page.get("name") or ig_id)
            by_name[key].append(ig_id)

        for name, ids in by_name.items():
            if len(ids) <= 1:
                continue

            # Prefer entries with a project and a Drive folder.
            def score(ig_id: str) -> int:
                s = 0
                p = pages[ig_id]
                if p.get("project"):
                    s += 10
                if p.get("drive_folder_id"):
                    s += 5
                return s

            ids_sorted = sorted(ids, key=score, reverse=True)
            keep_id = ids_sorted[0]

            for dupe_id in ids_sorted[1:]:
                removed_names.append(pages[dupe_id].get("name", dupe_id))
                del pages[dupe_id]
                removed_ids.append(dupe_id)

    return {
        "removed": len(removed_ids),
        "removed_names": removed_names,
        "remaining": len(list_all_pages()),
    }


# ── Sync with Postiz ──────────────────────────────────────────────────────


@router.get("/sync-notion/status")
async def notion_sync_status():
    """Check if Notion Master Pages sync is configured."""
    from services.notion_pages import is_configured
    return {"configured": is_configured()}


@router.post("/sync-notion")
async def sync_from_notion():
    """Pull account roster from Notion Master Pages DB.

    Notion is the source of truth for: username, signup email, password,
    forwarding address, poster name, group, account type, TikTok URL.
    Roster JSON keeps app-only fields (project, drive folder, CF email alias).
    The response carries only public_page rows -- never those credentials.
    """
    from services.notion_pages import is_configured, sync_into_roster

    if not is_configured():
        raise HTTPException(
            status_code=503,
            detail="Notion not configured — set NOTION_API_KEY and NOTION_PAGES_DB",
        )

    try:
        result = await sync_into_roster()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=f"Notion API error: {exc.response.text[:500]}",
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Notion sync failed: {exc}")
    # Explicit keys only: the service result carries the full internal roster.
    return {
        "added": result.get("added", 0),
        "updated": result.get("updated", 0),
        "total_in_notion": result.get("total_in_notion", 0),
        "errors": list(result.get("errors") or []),
        "pages": public_pages(result.get("pages")),
    }


@router.post("/sync")
async def sync_integrations():
    """[DEPRECATED] Postiz sync — kept as alias to /sync-notion for backwards compat.

    Notion is now the source of truth. The legacy 'Sync from Postiz' button
    transparently routes here, which redirects to the Notion sync.
    """
    from services.notion_pages import is_configured, sync_into_roster

    if not is_configured():
        raise HTTPException(
            status_code=503,
            detail="Notion not configured — set NOTION_API_KEY and NOTION_PAGES_DB",
        )

    try:
        result = await sync_into_roster()
        # Match legacy response shape so old callers don't break
        return {
            "added": result.get("added", 0),
            "removed": 0,  # Notion-driven — we don't auto-remove anything
            "updated": result.get("updated", 0),
            "pages": public_pages(result.get("pages")),
        }
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=exc.response.status_code,
            detail=f"Notion API error: {exc.response.text[:500]}",
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Notion sync failed: {exc}")
