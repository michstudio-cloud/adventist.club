"""A club's own brand (035_club_sites.sql, `club_brands`): at most one row per club.

Its images are stored at `clubs/<club_id>/brand-<kind>-<sha256[:16]>.<ext>` in the PUBLIC
media bucket (`IMAGE_KINDS` has each one's limits), so every new image is a new URL. They are
written again before that, so none carries its EXIF (GPS), XMP, ICC profile or comments.

Who changes it is who changes the club logo (`club_logo.require_logo_rights`; the router
checks), except `RESERVED_FIELDS`, which `apply_patch` keeps from the director.
Nothing here commits: the caller does, so the change and its audit row go together.
"""
from __future__ import annotations

import hashlib
import io
import itertools
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import anyio
from fastapi import HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import violated_constraint
from app.config import settings
from app.models import ClubBrand, Organization, User
from app.rbac import is_master
from app.schemas.club_site import ClubBrandOut, ClubBrandPatch
from app.security import utcnow
from app.services import club_logo, placement, storage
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
FIELD_FORBIDDEN = "club_brand_field_forbidden"
# They publish and rename the club's site: only the platform and the structure send them.
RESERVED_FIELDS = ("slug", "published")

IMAGE_CODES = "club_brand_image"
IMAGE_UNKNOWN_KIND = f"{IMAGE_CODES}_unknown_kind"
IMAGE_NOT_SQUARE = f"{IMAGE_CODES}_not_square"
IMAGE_TOO_SMALL = f"{IMAGE_CODES}_too_small"
STORAGE_NOT_CONFIGURED = "Almacenamiento no configurado"
# The smallest side of a square image (the icon is what a phone installs).
SQUARE_MIN_PX = 512


@dataclass(frozen=True)
class ImageRule:
    column: str
    max_px: tuple[int, int]  # width, height
    max_bytes: int
    square: bool


IMAGE_KINDS: dict[str, ImageRule] = {
    "icon": ImageRule("icon_url", (1024, 1024), 500 * 1024, square=True),
    "wordmark": ImageRule("wordmark_url", (1600, 600), 300 * 1024, square=False),
    "cover": ImageRule("cover_url", (2400, 2400), 900 * 1024, square=False),
    "share": ImageRule("share_image_url", (1600, 1600), 600 * 1024, square=False),
}

# How each one is written again: Pillow's format and options, by the extension it is stored with.
_FORMATS = {".jpg": ("JPEG", {"quality": 90, "optimize": True}), ".webp": ("WEBP", {"quality": 90}),
            ".png": ("PNG", {"optimize": True})}

# What `null` means for the columns that cannot be empty.
_DEFAULTS = {"font": "geist", "scheme": "auto", "published": False}


def is_ace_label(label: str) -> bool:
    """`xn--…` (punycode), or any label with `--` as 3rd and 4th characters: a browser may
    show it as other characters, so no slug or platform label of ours is one."""
    return label[2:4] == "--"


def clean_slug(value: str) -> str:
    """-> the slug, trimmed and lower-cased; 422 if it is not one or it is reserved."""
    slug = value.strip().lower()
    if not SLUG_PATTERN.fullmatch(slug) or is_ace_label(slug):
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
    """Applies the fields that were sent and audits the ones that changed. 403 for a patch
    that sends a reserved field, even with its current value, and then nothing is applied."""
    if (not patch.model_fields_set.isdisjoint(RESERVED_FIELDS)
            and not (is_master(actor) or placement.is_structure_admin(actor))):
        raise HTTPException(status.HTTP_403_FORBIDDEN, FIELD_FORBIDDEN)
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


def image_rule(kind: str) -> ImageRule:
    rule = IMAGE_KINDS.get(kind)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, IMAGE_UNKNOWN_KIND)
    return rule


def _check_square(data: bytes) -> None:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as image:
        width, height = image.size
    if width != height:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, IMAGE_NOT_SQUARE)
    if width < SQUARE_MIN_PX:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, IMAGE_TOO_SMALL)


def _reencode(data: bytes, extension: str) -> bytes:
    """-> the same picture, upright, in the same format and with nothing else in the file: a
    photo's EXIF can say where a club's children were. 415 for an animated or broken image."""
    from PIL import Image, ImageOps

    image_format, options = _FORMATS[extension]
    out = io.BytesIO()
    try:
        with Image.open(io.BytesIO(data)) as image:
            # Of a JPEG with several pictures (a phone's MPO) only the first, the photo, is kept.
            animated = image_format != "JPEG" and getattr(image, "is_animated", False)
            if not animated:
                clean = ImageOps.exif_transpose(image)
                # `save` copies the ICC profile and the comment from here. The transparent
                # colour of a palette PNG is part of the picture.
                clean.info = {key: value for key, value in clean.info.items()
                              if key == "transparency"}
                clean.save(out, format=image_format, **options)
    except Exception:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"{IMAGE_CODES}_unreadable")
    if animated:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"{IMAGE_CODES}_images_only")
    return out.getvalue()


async def store_image(db: AsyncSession, actor: User, club: Organization, brand: ClubBrand,
                      kind: str, file: UploadFile, request: Request | None) -> str | None:
    """Stores the image without its metadata and points the brand at it. The limits hold for
    the upload, and the weight also for what is stored. -> the previous key (to delete after
    the commit)."""
    rule = image_rule(kind)
    if not settings.storage_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STORAGE_NOT_CONFIGURED)
    content_type = (file.content_type or "").split(";")[0].strip().lower()
    if file.size is not None and file.size > rule.max_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"{IMAGE_CODES}_too_large")
    data = await file.read(rule.max_bytes + 1)
    extension = club_logo.validate(data, content_type, codes=IMAGE_CODES,
                                   max_bytes=rule.max_bytes, max_px=rule.max_px)
    if rule.square:
        _check_square(data)
    data = await anyio.to_thread.run_sync(_reencode, data, extension)
    if len(data) > rule.max_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"{IMAGE_CODES}_too_large")
    key = f"clubs/{club.id}/brand-{kind}-{hashlib.sha256(data).hexdigest()[:16]}{extension}"
    try:
        url, key = await storage.upload_bytes_at(key, data, content_type)
    except storage.StorageNotConfigured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, STORAGE_NOT_CONFIGURED)
    except storage.StorageError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc))
    previous = club_logo.own_key(club, getattr(brand, rule.column))
    setattr(brand, rule.column, url)
    brand.updated_at = utcnow()
    brand.updated_by = actor.id
    record_audit(db, action="CLUB_BRAND_IMAGE_UPDATE", entity_type="ORGANIZATION",
                 entity_id=club.id, actor=actor, details=f"Brand image of {club.name} updated",
                 metadata={"kind": kind, "key": key}, request=request)
    return previous if previous != key else None


def clear_image(db: AsyncSession, actor: User, club: Organization, brand: ClubBrand,
                kind: str, request: Request | None) -> str | None:
    """Removes the image, if there is one. -> its key (to delete after the commit)."""
    rule = image_rule(kind)
    url = getattr(brand, rule.column)
    if url is None:
        return None
    previous = club_logo.own_key(club, url)
    setattr(brand, rule.column, None)
    brand.updated_at = utcnow()
    brand.updated_by = actor.id
    record_audit(db, action="CLUB_BRAND_IMAGE_DELETE", entity_type="ORGANIZATION",
                 entity_id=club.id, actor=actor, details=f"Brand image of {club.name} removed",
                 metadata={"kind": kind, "key": previous}, request=request)
    return previous


def public_name(club: Organization, brand: ClubBrand) -> str:
    return brand.display_name or club.name


def public_short_name(club: Organization, brand: ClubBrand) -> str:
    return brand.short_name or public_name(club, brand)[:12].strip()


def as_out(club: Organization, brand: ClubBrand) -> ClubBrandOut:
    stored = {field: getattr(brand, field) for field in ClubBrandOut.model_fields if field != "logo_url"}
    return ClubBrandOut(logo_url=club.logo_url, **stored)
