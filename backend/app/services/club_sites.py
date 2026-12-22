"""A club's domains (035_club_sites.sql, `club_sites`): the hosts that lead to it.

A site is `pending` until activated, and only `active` ones resolve. While a club has active
sites exactly one of them is its primary (the canonical address). MASTER_GC manages them (the
router checks). Nothing here commits: the caller does, and then calls `forget_hosts()`.

Every write locks the club's row first, so two requests cannot both pass the limit of sites or
both pick a primary; the unique indexes remain the last word.
"""
from __future__ import annotations

import re
import uuid
from time import monotonic

from fastapi import HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import violated_constraint
from app.models import ClubSite, Organization, User
from app.security import utcnow
from app.services import club_brand
from app.services.audit import record_audit

MAX_SITES = 5
HOSTS_TTL_SECONDS = 60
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

_CONFLICTS = {"club_sites_host_key": HOST_TAKEN, "club_sites_primary_key": PRIMARY_CONFLICT}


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


_hosts: tuple[float, frozenset[str]] | None = None  # (read at, active hosts)
_generation = 0  # bumped by `forget_hosts`, so a read that started before it is not kept


def forget_hosts() -> None:
    global _hosts, _generation
    _hosts = None
    _generation += 1


async def active_hosts(db: AsyncSession) -> frozenset[str]:
    """Every active host, cached in memory for 60 s (per process)."""
    global _hosts
    if _hosts is not None and monotonic() - _hosts[0] < HOSTS_TTL_SECONDS:
        return _hosts[1]
    read_at, generation = monotonic(), _generation
    hosts = frozenset(await db.scalars(select(ClubSite.host).where(ClubSite.status == "active")))
    if generation == _generation:
        _hosts = (read_at, hosts)
    return hosts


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
                 metadata={"host": site.host}, request=request)


async def _replace_primary(db: AsyncSession, club_id: uuid.UUID, actor: User,
                           request: Request | None) -> None:
    """After the primary is gone: the oldest active site takes over, if there is one."""
    heir = await db.scalar(select(ClubSite)
                           .where(ClubSite.club_id == club_id, ClubSite.status == "active")
                           .order_by(ClubSite.created_at, ClubSite.id).limit(1))
    if heir is None:
        return
    heir.is_primary = True
    await _flush(db)
    _audit(db, "PRIMARY", heir, actor, request)


async def create(db: AsyncSession, club: Organization, host: str, kind: str, actor: User,
                 request: Request | None) -> ClubSite:
    """A new `pending` site. 422 `club_site_host_invalid` / `_reserved`, 409 `club_site_limit`
    / `club_site_host_taken`."""
    host = clean_host(host)
    check_host(host, kind)
    await _lock_club(db, club.id)
    count = await db.scalar(
        select(func.count()).select_from(ClubSite).where(ClubSite.club_id == club.id))
    if count >= MAX_SITES:
        raise HTTPException(status.HTTP_409_CONFLICT, LIMIT)
    site = ClubSite(club_id=club.id, host=host, kind=kind, created_by=actor.id)
    db.add(site)
    await _flush(db)
    await db.refresh(site)  # the columns the database filled in
    _audit(db, "CREATE", site, actor, request)
    return site


async def set_status(db: AsyncSession, site: ClubSite, status: str, actor: User,
                     request: Request | None) -> ClubSite:
    """`active` or `disabled`; a site that is already there is left as it is."""
    site = await _locked(db, site)
    if site.status == status:
        return site
    was_primary = site.is_primary
    site.status = status
    if status == "active":
        site.activated_at, site.activated_by, site.disabled_at = utcnow(), actor.id, None
        site.is_primary = await primary_site(db, site.club_id) is None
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
    """409 `club_site_not_active` unless the site is active."""
    site = await _locked(db, site)
    if site.status != "active":
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_ACTIVE)
    if site.is_primary:
        return site
    previous = await primary_site(db, site.club_id)
    if previous is not None:
        # Flushed on its own: `club_sites_primary_key` allows one primary at every instant.
        previous.is_primary = False
        await _flush(db)
    site.is_primary = True
    await _flush(db)
    _audit(db, "PRIMARY", site, actor, request)
    return site


async def remove(db: AsyncSession, site: ClubSite, actor: User, request: Request | None) -> None:
    site = await _locked(db, site)
    await db.delete(site)
    await _flush(db)
    _audit(db, "DELETE", site, actor, request)
    if site.is_primary:
        await _replace_primary(db, site.club_id, actor, request)
