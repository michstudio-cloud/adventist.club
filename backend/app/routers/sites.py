"""Marca blanca por club (035_club_sites.sql): a club's brand and its domains.

Thin: check the permission, call `app/services/club_brand.py` / `club_sites.py`, commit,
serialize. In this stage only MASTER_GC changes domains.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.deps import get_current_user
from app.models import User
from app.rbac import is_master
from app.schemas.club_site import (ClubBrandOut, ClubBrandPatch, ClubSiteCreate,
                                   ClubSitePatch, ClubSiteRow)
from app.services import club_brand, club_logo, club_sites
from app.services import memberships as membership_service

router = APIRouter(prefix="/api/v1", tags=["sites"])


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
    club logo (403 `club_logo_forbidden`, 409 `club_not_active`). 422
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
    """A new domain, `pending` until activated. MASTER_GC (403 `club_site_forbidden`). 422
    `club_site_host_invalid` / `club_site_host_reserved`, 409 `club_site_host_taken` /
    `club_site_limit`."""
    club = await club_logo.get_club(db, club_id)
    site = await club_sites.create(db, club, payload.host, payload.kind, current_user, request)
    await db.commit()
    club_sites.forget_hosts()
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
    `club_site_not_found`, 409 `club_site_not_active` / `club_site_primary_conflict`."""
    site = await club_sites.get(db, site_id)
    if payload.status is not None:
        site = await club_sites.set_status(db, site, payload.status, current_user, request)
    if payload.is_primary:
        site = await club_sites.make_primary(db, site, current_user, request)
    await db.commit()
    club_sites.forget_hosts()
    return site


@router.delete("/club-sites/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_club_site(
    site_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(_master),
    db: AsyncSession = Depends(get_db),
):
    """MASTER_GC. If it was the primary, the oldest active one takes over."""
    site = await club_sites.get(db, site_id)
    await club_sites.remove(db, site, current_user, request)
    await db.commit()
    club_sites.forget_hosts()
