"""A club's own brand (035_club_sites.sql, `club_brands`): at most one row per club.

Who changes it is who changes the club logo (`club_logo.require_logo_rights`; the router
checks). Nothing here commits: the caller does, so the change and its audit row go together.
"""
from __future__ import annotations

import itertools
import re
import uuid
from collections.abc import Iterator

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import violated_constraint
from app.models import ClubBrand, Organization, User
from app.schemas.club_site import ClubBrandOut, ClubBrandPatch
from app.security import utcnow
from app.services.audit import record_audit
from app.text import slugify

SLUG_MAX = 40
# 3–40 of [a-z0-9-], no hyphen at either end (the same rule as `club_brands_slug_ck`).
SLUG_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{1,38}[a-z0-9]")
RESERVED_SLUGS: frozenset[str] = frozenset({
    "www", "admin", "api", "app", "events", "eventos", "dash", "media", "mail", "static",
    "assets", "cdn", "home", "styleguide", "localhost", "adventist", "conquistadores",
    "aventureros", "guias-mayores", "club", "clubs", "clubes", "test", "staging", "preview",
})

# Error details the frontend reads as codes.
SLUG_INVALID = "club_brand_slug_invalid"
SLUG_RESERVED = "club_brand_slug_reserved"
SLUG_TAKEN = "club_brand_slug_taken"
COLOR_REQUIRED = "club_brand_color_required"
NOT_SET = "club_brand_not_set"
FORBIDDEN = "club_brand_forbidden"

# What `null` means for the columns that cannot be empty.
_DEFAULTS = {"font": "geist", "scheme": "auto", "published": False}


def clean_slug(value: str) -> str:
    """-> the slug, trimmed and lower-cased; 422 if it is not one or it is reserved."""
    slug = value.strip().lower()
    if not SLUG_PATTERN.fullmatch(slug):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, SLUG_INVALID)
    if slug in RESERVED_SLUGS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, SLUG_RESERVED)
    return slug


def slug_candidates(name: str) -> Iterator[str]:
    """The slugs a club called `name` could get, best first: without the `club-` prefix, never
    a reserved one, then `-2`, `-3`… — all of them valid and at most 40 characters."""
    base = slugify(name, fallback="").removeprefix("club-")
    if len(base) < 3:
        base = f"club-{base}".rstrip("-")
    for number in itertools.count(1):
        suffix = "" if number == 1 else f"-{number}"
        candidate = base[: SLUG_MAX - len(suffix)].rstrip("-") + suffix
        if candidate not in RESERVED_SLUGS:
            yield candidate


async def get(db: AsyncSession, club_id: uuid.UUID) -> ClubBrand | None:
    return await db.get(ClubBrand, club_id)


async def ensure(db: AsyncSession, club: Organization, actor: User) -> ClubBrand:
    """The club's row, creating it with a slug from its name if it has none."""
    brand = await get(db, club.id)
    if brand is not None:
        return brand
    for slug in slug_candidates(club.name):
        # DO NOTHING covers both conflicts: the slug is taken, or another request has just
        # created this club's row.
        created = await db.scalar(
            insert(ClubBrand)
            .values(club_id=club.id, slug=slug, updated_by=actor.id)
            .on_conflict_do_nothing()
            .returning(ClubBrand.club_id)
        )
        brand = await get(db, club.id)
        if brand is not None:
            # Read by `apply_patch`: the slug of a new row is part of what changed.
            brand.just_created = created is not None
            return brand


async def _slug_in_use(db: AsyncSession, slug: str) -> bool:
    return await db.scalar(select(ClubBrand.club_id).where(ClubBrand.slug == slug)) is not None


async def apply_patch(db: AsyncSession, club: Organization, brand: ClubBrand,
                      patch: ClubBrandPatch, actor: User, request: Request | None) -> ClubBrand:
    """Applies the fields that were sent and audits the ones that changed."""
    changes = {}
    for field in ClubBrandPatch.model_fields:
        if field not in patch.model_fields_set:
            continue
        value = getattr(patch, field)
        if field == "slug":
            value = clean_slug(value or "")
        elif value is None:
            value = _DEFAULTS.get(field)
        if value != getattr(brand, field):
            changes[field] = value

    if changes.get("published", brand.published) and not changes.get("color", brand.color):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, COLOR_REQUIRED)
    if "slug" in changes and await _slug_in_use(db, changes["slug"]):
        raise HTTPException(status.HTTP_409_CONFLICT, SLUG_TAKEN)

    changed = list(changes)
    if getattr(brand, "just_created", False) and "slug" not in changed:
        changed.insert(0, "slug")
    if not changed:
        return brand

    action = "CLUB_BRAND_UPDATE"
    if "published" in changes:
        action = "CLUB_BRAND_PUBLISH" if changes["published"] else "CLUB_BRAND_UNPUBLISH"
    for field, value in changes.items():
        setattr(brand, field, value)
    brand.updated_at = utcnow()
    brand.updated_by = actor.id
    try:
        await db.flush()
    except IntegrityError as exc:
        # Another club took the slug between the check above and this write.
        if violated_constraint(exc) != "club_brands_slug_key":
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, SLUG_TAKEN)
    record_audit(db, action=action, entity_type="ORGANIZATION", entity_id=club.id, actor=actor,
                 details=f"Brand of {club.name} updated", metadata={"changed": changed},
                 request=request)
    return brand


def public_name(club: Organization, brand: ClubBrand) -> str:
    return brand.display_name or club.name


def public_short_name(club: Organization, brand: ClubBrand) -> str:
    return brand.short_name or public_name(club, brand)[:12].strip()


def as_out(club: Organization, brand: ClubBrand) -> ClubBrandOut:
    stored = {field: getattr(brand, field) for field in ClubBrandOut.model_fields if field != "logo_url"}
    return ClubBrandOut(logo_url=club.logo_url, **stored)
