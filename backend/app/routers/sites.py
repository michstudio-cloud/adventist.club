"""Marca blanca por club (035_club_sites.sql): a club's brand and its domains.

Thin: check the permission, call `app/services/club_brand.py` / `club_sites.py`, commit,
serialize. In this stage only MASTER_GC changes domains.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.deps import get_current_user
from app.models import User
from app.rate_limit import SITE_RESOLVE_LIMIT, client_ip, proxy_authenticated
from app.rbac import is_master
from app.schemas.club_site import (ClubBrandOut, ClubBrandPatch, ClubSiteCreate,
                                   ClubSiteOut, ClubSitePatch, ClubSiteRow)
from app.services import club_brand, club_logo, club_sites, site_context
from app.services import memberships as membership_service
from app.services import ministries as ministry_service

router = APIRouter(prefix="/api/v1", tags=["sites"])

# The web app reads the `Cache-Control` values and the code.
RESOLVE_FOUND_CACHE = "public, max-age=60"
RESOLVE_MISSING_CACHE = "public, max-age=15"
# Every answer to `?slug=`: it depends on `X-Proxy-Auth` and may show an unpublished brand.
RESOLVE_PREVIEW_CACHE = "no-store"
SITE_NOT_FOUND = "site_not_found"
SITE_QUERY_INVALID = "club_site_query_invalid"


@router.get("/sites/resolve", response_model=ClubSiteOut)
async def resolve_site(
    request: Request,
    response: Response,
    host: str | None = None,
    slug: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Public: the brand of the club a domain leads to. Give exactly one of `host` or `slug`
    (422 `club_site_query_invalid`); 404 `site_not_found` for anything that does not resolve.
    `slug` is a preview, answered only to the web app's server (`X-Proxy-Auth`), which is
    also the only caller without a rate limit. 304 when `If-None-Match` has the ETag; a
    preview is never cached and has no ETag. `surface` says whether the host is the club's
    door or one of its spaces (`admin`, `dash`); a preview is always the door, without spaces."""
    trusted = proxy_authenticated(request)
    if not trusted:
        SITE_RESOLVE_LIMIT.hit(client_ip(request))
    if (host is None) == (slug is None):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, SITE_QUERY_INVALID)

    resolved, requested_host = None, ""
    if slug is not None:
        if trusted:
            resolved = await site_context.resolve_slug(db, slug)
    else:
        try:
            requested_host = club_sites.clean_host(host)
        except HTTPException:
            pass  # not a domain: the same answer as an unknown one
        else:
            resolved = await site_context.resolve_host(db, requested_host)
    if resolved is None:
        cache = RESOLVE_PREVIEW_CACHE if slug is not None else RESOLVE_MISSING_CACHE
        raise HTTPException(status.HTTP_404_NOT_FOUND, SITE_NOT_FOUND,
                            headers={"Cache-Control": cache})

    ministries = await ministry_service.list_of(db, resolved.club)  # principal first
    out = site_context.as_site_out(resolved, requested_host=requested_host,
                                   ministry=ministries[0] if ministries else None,
                                   ministries=ministries, preview=slug is not None)
    if slug is not None:
        response.headers["Cache-Control"] = RESOLVE_PREVIEW_CACHE
        return out
    etag = f'"{out.version}"'
    headers = {"ETag": etag, "Cache-Control": RESOLVE_FOUND_CACHE}
    sent = request.headers.get("if-none-match", "")
    if etag in {tag.strip().removeprefix("W/") for tag in sent.split(",")}:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    response.headers.update(headers)
    return out


@router.get("/clubs/{club_id}/brand", response_model=ClubBrandOut)
async def get_club_brand(
    club_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The club's brand, for its ACTIVE members and whoever may change its logo (403
    `club_brand_forbidden`). 404 `club_brand_not_set` while the club has none."""
    club = await club_logo.get_club(db, club_id)
    if not await club_logo.can_change_logo(db, current_user, club):
        membership = await membership_service.active_membership(db, current_user.id)
        if membership is None or membership.club_id != club.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, club_brand.FORBIDDEN)
    brand = await club_brand.get(db, club.id)
    if brand is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, club_brand.NOT_SET)
    return club_brand.as_out(club, brand)


@router.patch("/clubs/{club_id}/brand", response_model=ClubBrandOut)
async def update_club_brand(
    club_id: uuid.UUID,
    payload: ClubBrandPatch,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Changes the fields sent (creating the brand if the club had none). Same rights as the
    club logo (403 `club_logo_forbidden`, 409 `club_not_active`); `slug` and `published` only
    for the platform and the structure (403 `club_brand_field_forbidden`, nothing applied). 422
    `club_brand_slug_invalid` / `club_brand_slug_reserved` / `club_brand_color_required`,
    409 `club_brand_slug_taken`."""
    club = await club_logo.get_club(db, club_id)
    await club_logo.require_logo_rights(db, current_user, club)
    brand = await club_brand.ensure(db, club, current_user)
    brand = await club_brand.apply_patch(db, club, brand, payload, current_user, request)
    await db.commit()
    return club_brand.as_out(club, brand)


# ----------------------------------------------------------------------------
# Domains
# ----------------------------------------------------------------------------
async def _master(current_user: User = Depends(get_current_user)) -> User:
    if not is_master(current_user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, club_sites.FORBIDDEN)
    return current_user


@router.get("/clubs/{club_id}/sites", response_model=list[ClubSiteRow])
async def list_club_sites(
    club_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The club's domains, oldest first. Same rights as the club logo (403
    `club_logo_forbidden`, 409 `club_not_active`)."""
    club = await club_logo.get_club(db, club_id)
    await club_logo.require_logo_rights(db, current_user, club)
    return await club_sites.list_for_club(db, club.id)


@router.post("/clubs/{club_id}/sites", response_model=ClubSiteRow,
             status_code=status.HTTP_201_CREATED)
async def add_club_site(
    club_id: uuid.UUID,
    payload: ClubSiteCreate,
    request: Request,
    current_user: User = Depends(_master),
    db: AsyncSession = Depends(get_db),
):
    """A new domain, `pending` until activated; `surface` (`door`, `admin`, `dash`) is set
    here for good. MASTER_GC (403 `club_site_forbidden`). 422 `club_site_host_invalid` /
    `club_site_host_reserved` / `club_site_surface_invalid` / `club_site_surface_host`, 409
    `club_site_host_taken` / `club_site_limit` / `club_site_domain_shared`."""
    club = await club_logo.get_club(db, club_id)
    site = await club_sites.create(db, club, payload.host, payload.kind, current_user, request,
                                   surface=payload.surface)
    await db.commit()
    return site


@router.patch("/club-sites/{site_id}", response_model=ClubSiteRow)
async def update_club_site(
    site_id: uuid.UUID,
    payload: ClubSitePatch,
    request: Request,
    current_user: User = Depends(_master),
    db: AsyncSession = Depends(get_db),
):
    """Activate, disable or make primary (in that order, all or nothing). MASTER_GC. 404
    `club_site_not_found`, 422 `club_site_surface_host` / `club_site_surface_invalid`, 409
    `club_site_not_active` / `club_site_primary_conflict` / `club_site_surface_taken` /
    `club_site_primary_in_use` / `club_site_domain_shared`."""
    site = await club_sites.get(db, site_id)
    if payload.status is not None:
        site = await club_sites.set_status(db, site, payload.status, current_user, request)
    if payload.is_primary:
        site = await club_sites.make_primary(db, site, current_user, request)
    await db.commit()
    return site


@router.delete("/club-sites/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_club_site(
    site_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(_master),
    db: AsyncSession = Depends(get_db),
):
    """MASTER_GC. If it was the primary, the oldest active door takes over; 409
    `club_site_primary_in_use` while a space is active."""
    site = await club_sites.get(db, site_id)
    await club_sites.remove(db, site, current_user, request)
    await db.commit()
