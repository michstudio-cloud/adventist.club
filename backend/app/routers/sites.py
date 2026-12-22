"""Marca blanca por club (035_club_sites.sql).

Thin: check the permission, call `app/services/club_brand.py`, serialize.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas.club_site import ClubBrandOut, ClubBrandPatch
from app.services import club_brand, club_logo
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
