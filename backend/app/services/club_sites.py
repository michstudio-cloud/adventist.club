"""A club's domains (035_club_sites.sql, `club_sites`): the hosts that lead to it.

A site is `pending` until activated, and only `active` ones resolve. While a club has active
sites exactly one of them is its primary (the canonical address). MASTER_GC manages them (the
router checks). Nothing here commits: the caller does.

A site's `surface` (039_club_site_surface.sql) is set when it is created and never changes: a
`door` is the club's site, `admin` and `dash` are its two spaces. A space is a `custom` host
`<one label>.<primary domain>`, is never the primary, has at most one active row of its kind,
and while one is active the primary stays.

While a club has an active space, its session is shared with its whole primary domain, so no
other club's site may be under that domain (`_require_domain_apart`).

Every write locks the club's row first, so two requests cannot both pass the limit of sites or
both pick a primary; the unique indexes remain the last word. Creating or activating a site also
takes, after the club's row, one lock common to all clubs (`_lock_domains`).
"""
from __future__ import annotations

import re
import uuid

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.config import settings
from app.db import violated_constraint
from app.models import ClubSite, Organization, User
from app.security import utcnow
from app.services import club_brand
from app.services.audit import record_audit

MAX_SITES = 5  # doors; the spaces are limited by their host and by being one of each active
SPACES = ("admin", "dash")
SURFACES = ("door", *SPACES)
# Longest input `clean_host` looks at: a host (253) with room for a scheme and a port. The
# IDNA codec is quadratic on a long label, and anonymous requests reach it.
MAX_RAW_HOST = 512
_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")

# Error details the frontend reads as codes.
HOST_INVALID = "club_site_host_invalid"
HOST_RESERVED = "club_site_host_reserved"
HOST_TAKEN = "club_site_host_taken"
LIMIT = "club_site_limit"
NOT_ACTIVE = "club_site_not_active"
NOT_FOUND = "club_site_not_found"
PRIMARY_CONFLICT = "club_site_primary_conflict"
FORBIDDEN = "club_site_forbidden"
SURFACE_INVALID = "club_site_surface_invalid"
SURFACE_HOST = "club_site_surface_host"
SURFACE_TAKEN = "club_site_surface_taken"
PRIMARY_IN_USE = "club_site_primary_in_use"
DOMAIN_SHARED = "club_site_domain_shared"

_CONFLICTS = {"club_sites_host_key": HOST_TAKEN, "club_sites_primary_key": PRIMARY_CONFLICT,
              "club_sites_surface_key": SURFACE_TAKEN}


def _invalid() -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, HOST_INVALID)


def clean_host(raw: str) -> str:
    """-> the host as it is stored: lower case, punycode. Accepts what someone would paste (an
    `http(s)://` address with a port, one trailing slash or dot); 422 `club_site_host_invalid`
    for anything else, including a path, an IP address or a single label."""
    if len(raw) > MAX_RAW_HOST:
        raise _invalid()
    host = re.sub(r"^https?://", "", raw.strip(), flags=re.IGNORECASE).removesuffix("/")
    host = re.sub(r":[0-9]{1,5}\Z", "", host).removesuffix(".")
    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise _invalid()
    labels = host.split(".")
    if (not 4 <= len(host) <= 253 or len(labels) < 2 or not labels[-1].isalpha()
            or not all(_LABEL.fullmatch(label) for label in labels)):
        raise _invalid()
    return host


def check_host(host: str, kind: str) -> None:
    """Whether a club may have this (clean) host: a `custom` one is a domain of its own, a
    `platform` one is `<label>.<platform domain>`. 422 `club_site_host_reserved` for what is
    ours, `club_site_host_invalid` for a `platform` host of another shape."""
    reserved = HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, HOST_RESERVED)
    domains = settings.platform_domains
    if host in settings.own_hosts or host in domains:
        raise reserved
    under = next((domain for domain in domains if host.endswith(f".{domain}")), None)
    if kind == "custom":
        if under:
            raise reserved
        return
    label = host.removesuffix(f".{under}") if under else ""
    if not label or "." in label:
        raise _invalid()
    if label in club_brand.RESERVED_SLUGS or club_brand.is_ace_label(label):
        raise reserved


def is_space_host(host: str, primary_host: str) -> bool:
    """Whether `host` is exactly one label under `primary_host`."""
    label, _, parent = host.partition(".")
    return bool(label) and parent == primary_host


# ----------------------------------------------------------------------------
# Reading
# ----------------------------------------------------------------------------
async def list_for_club(db: AsyncSession, club_id: uuid.UUID) -> list[ClubSite]:
    rows = await db.scalars(select(ClubSite).where(ClubSite.club_id == club_id)
                            .order_by(ClubSite.created_at, ClubSite.id))
    return list(rows)


async def get(db: AsyncSession, site_id: uuid.UUID) -> ClubSite:
    """-> the site as it is in the database now; 404 `club_site_not_found`."""
    site = await db.get(ClubSite, site_id, populate_existing=True)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
    return site


async def primary_site(db: AsyncSession, club_id: uuid.UUID) -> ClubSite | None:
    """The club's primary site, which is always an active one."""
    return await db.scalar(select(ClubSite).where(
        ClubSite.club_id == club_id, ClubSite.is_primary, ClubSite.status == "active"))


async def active_spaces(db: AsyncSession, club_id: uuid.UUID) -> dict[str, ClubSite]:
    """The club's active `admin` and `dash` sites, by surface."""
    rows = await db.scalars(select(ClubSite).where(
        ClubSite.club_id == club_id, ClubSite.surface.in_(SPACES), ClubSite.status == "active"))
    return {site.surface: site for site in rows}


async def is_active_host_of(db: AsyncSession, club_id: uuid.UUID, host: str) -> bool:
    """Whether `host` is an active site of this very club."""
    return await db.scalar(select(ClubSite.id).where(
        ClubSite.host == host, ClubSite.status == "active", ClubSite.club_id == club_id)
    ) is not None


# ----------------------------------------------------------------------------
# Writing
# ----------------------------------------------------------------------------
async def _lock_club(db: AsyncSession, club_id: uuid.UUID) -> None:
    # NO KEY UPDATE: one writer of this club's sites at a time, without holding back the rows
    # that merely reference the club.
    await db.execute(select(Organization.id).where(Organization.id == club_id)
                     .with_for_update(key_share=True))


async def _locked(db: AsyncSession, site: ClubSite) -> ClubSite:
    await _lock_club(db, site.club_id)
    return await get(db, site.id)


async def _lock_domains(db: AsyncSession) -> None:
    """One creation or activation at a time across every club, until the transaction ends. The
    clubs' rows are not enough: a site that is not committed yet names no club to lock. Always
    after `_lock_club`, and whoever holds it locks no other club, so it cannot deadlock."""
    await db.execute(select(func.pg_advisory_xact_lock(
        func.hashtextextended("club_sites:domains", 0))))


async def _require_space_host(db: AsyncSession, club_id: uuid.UUID, host: str) -> ClubSite:
    """-> the club's primary, which `host` hangs from."""
    primary = await primary_site(db, club_id)
    if primary is None or not is_space_host(host, primary.host):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, SURFACE_HOST)
    return primary


async def _require_domain_apart(db: AsyncSession, club_id: uuid.UUID, host: str,
                                shares: str | None = None) -> None:
    """409 `club_site_domain_shared` if `host` is under the primary domain of another club with
    an active space or, when the club is about to share `shares`, if another club has a site
    under it, whatever its status. Under `_lock_domains`."""
    labels = host.split(".")
    parents = [".".join(labels[start:]) for start in range(1, len(labels))]
    space = aliased(ClubSite)
    clash = await db.scalar(select(ClubSite.id).where(
        ClubSite.club_id != club_id, ClubSite.host.in_(parents), ClubSite.is_primary,
        select(space.id).where(space.club_id == ClubSite.club_id, space.surface.in_(SPACES),
                               space.status == "active").exists()).limit(1))
    if clash is None and shares is not None:
        clash = await db.scalar(select(ClubSite.id).where(
            ClubSite.club_id != club_id,
            ClubSite.host.endswith(f".{shares}", autoescape=True)).limit(1))
    if clash is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, DOMAIN_SHARED)


async def _require_no_spaces(db: AsyncSession, club_id: uuid.UUID) -> None:
    """Before the primary goes: its spaces hang from it."""
    if await active_spaces(db, club_id):
        raise HTTPException(status.HTTP_409_CONFLICT, PRIMARY_IN_USE)


async def _flush(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError as exc:
        detail = _CONFLICTS.get(violated_constraint(exc))
        if detail is None:
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, detail)


def _audit(db: AsyncSession, action: str, site: ClubSite, actor: User,
           request: Request | None) -> None:
    record_audit(db, action=f"CLUB_SITE_{action}", entity_type="ORGANIZATION",
                 entity_id=site.club_id, actor=actor,
                 details=f"Club site {site.host}: {action.lower()}",
                 metadata={"host": site.host, "surface": site.surface}, request=request)


async def _replace_primary(db: AsyncSession, club_id: uuid.UUID, actor: User,
                           request: Request | None) -> None:
    """After the primary is gone: the oldest active door takes over, if there is one."""
    heir = await db.scalar(select(ClubSite)
                           .where(ClubSite.club_id == club_id, ClubSite.status == "active",
                                  ClubSite.surface == "door")
                           .order_by(ClubSite.created_at, ClubSite.id).limit(1))
    if heir is None:
        return
    heir.is_primary = True
    await _flush(db)
    _audit(db, "PRIMARY", heir, actor, request)


async def create(db: AsyncSession, club: Organization, host: str, kind: str, actor: User,
                 request: Request | None, surface: str = "door") -> ClubSite:
    """A new `pending` site. 422 `club_site_surface_invalid` / `_host`,
    `club_site_host_invalid` / `_reserved`, 409 `club_site_limit` / `club_site_domain_shared` /
    `club_site_host_taken`."""
    if surface not in SURFACES or (surface in SPACES and kind != "custom"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, SURFACE_INVALID)
    host = clean_host(host)
    check_host(host, kind)
    await _lock_club(db, club.id)
    if surface in SPACES:
        await _require_space_host(db, club.id, host)
    else:
        doors = await db.scalar(select(func.count()).select_from(ClubSite).where(
            ClubSite.club_id == club.id, ClubSite.surface == "door"))
        if doors >= MAX_SITES:
            raise HTTPException(status.HTTP_409_CONFLICT, LIMIT)
    await _lock_domains(db)
    await _require_domain_apart(db, club.id, host)
    site = ClubSite(club_id=club.id, host=host, kind=kind, surface=surface, created_by=actor.id)
    db.add(site)
    await _flush(db)
    await db.refresh(site)  # the columns the database filled in
    _audit(db, "CREATE", site, actor, request)
    return site


async def set_status(db: AsyncSession, site: ClubSite, status: str, actor: User,
                     request: Request | None) -> ClubSite:
    """`active` or `disabled`; a site that is already there is left as it is. 422
    `club_site_surface_host`, 409 `club_site_domain_shared` / `club_site_surface_taken` /
    `club_site_primary_in_use`."""
    site = await _locked(db, site)
    if site.status == status:
        return site
    was_primary = site.is_primary
    # Every check comes before the change: a query would flush it.
    if status == "active":
        if site.surface in SPACES:
            shares = (await _require_space_host(db, site.club_id, site.host)).host
            becomes_primary = False
        else:
            shares = None
            becomes_primary = await primary_site(db, site.club_id) is None
        await _lock_domains(db)
        await _require_domain_apart(db, site.club_id, site.host, shares)
    elif was_primary:
        await _require_no_spaces(db, site.club_id)
    site.status = status
    if status == "active":
        site.activated_at, site.activated_by, site.disabled_at = utcnow(), actor.id, None
        site.is_primary = becomes_primary
    else:
        # In the same UPDATE: only an active site can be primary (`club_sites_primary_ck`).
        site.disabled_at, site.is_primary = utcnow(), False
    await _flush(db)
    _audit(db, "ACTIVATE" if status == "active" else "DISABLE", site, actor, request)
    if was_primary:
        await _replace_primary(db, site.club_id, actor, request)
    return site


async def make_primary(db: AsyncSession, site: ClubSite, actor: User,
                       request: Request | None) -> ClubSite:
    """422 `club_site_surface_invalid` for a space, 409 `club_site_not_active` unless the site
    is active, 409 `club_site_primary_in_use` while the current primary has active spaces."""
    site = await _locked(db, site)
    if site.surface in SPACES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, SURFACE_INVALID)
    if site.status != "active":
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_ACTIVE)
    if site.is_primary:
        return site
    previous = await primary_site(db, site.club_id)
    if previous is not None:
        await _require_no_spaces(db, site.club_id)
        # Flushed on its own: `club_sites_primary_key` allows one primary at every instant.
        previous.is_primary = False
        await _flush(db)
    site.is_primary = True
    await _flush(db)
    _audit(db, "PRIMARY", site, actor, request)
    return site


async def remove(db: AsyncSession, site: ClubSite, actor: User, request: Request | None) -> None:
    """409 `club_site_primary_in_use` for the primary while a space is active."""
    site = await _locked(db, site)
    if site.is_primary:
        await _require_no_spaces(db, site.club_id)
    await db.delete(site)
    await _flush(db)
    _audit(db, "DELETE", site, actor, request)
    if site.is_primary:
        await _replace_primary(db, site.club_id, actor, request)
