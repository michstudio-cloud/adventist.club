"""Which club a domain belongs to, and which domain a request came from.

A host resolves only when its site is `active`, the club's brand is `published` and the club is
live. The answer also says which surface the host is (`door`, or the `admin` or `dash` space),
the club's active spaces and the domain its session belongs to. A slug resolves without looking
at domains or publication: it is a preview, for the web app's server only (the router checks).
`X-Site-Host` is believed only from that server.

The access e-mails take the club's brand from here: of the request's site, or of the club's
primary domain. A brand that cannot be read never fails the request: the mail is the platform's.
A club controls its own domain, so a password reset only goes there for the club's own accounts
(`brand_for_account`).
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ClubBrand, ClubSite, Organization, User
from app.rate_limit import proxy_authenticated
from app.rbac import effective_roles
from app.schemas.club_site import ClubSiteOut, SiteBrandOut, SiteClubOut, SiteSurfacesOut
from app.schemas.ministry import MinistryRef
from app.security import ADMIN_ROLES
from app.services import club_brand, club_logo, club_sites, memberships
from app.services import ministries as ministry_service
from app.services.email import EmailBrand

logger = logging.getLogger(__name__)

# Set by the web app's server on its calls to the API: the domain the visitor is on.
SITE_HOST_HEADER = "x-site-host"


@dataclass(frozen=True)
class ResolvedSite:
    club: Organization
    brand: ClubBrand
    site: ClubSite | None  # the one asked for; in a preview the primary one, if any
    canonical_host: str
    surface: str = "door"  # the one of the host asked for
    spaces: dict[str, str] = field(default_factory=dict)  # surface -> host, active ones only
    session_domain: str | None = None  # from the primary site, never from the request


def trusted_site_host(request: Request) -> str | None:
    """The domain the web app's server says the request is for, normalized; None without a
    valid `X-Proxy-Auth` or when it is not a domain. Never raises."""
    if not proxy_authenticated(request):
        return None
    try:
        return club_sites.clean_host(request.headers.get(SITE_HOST_HEADER) or "")
    except HTTPException:
        return None


def _live_clubs():
    return (Organization.type == club_logo.CLUB_TYPE,
            Organization.status.in_(club_logo.LIVE_STATUSES))


async def resolve_host(db: AsyncSession, host: str) -> ResolvedSite | None:
    """`host` must be clean (`club_sites.clean_host`)."""
    row = (await db.execute(
        select(ClubSite, ClubBrand, Organization)
        .join(ClubBrand, ClubBrand.club_id == ClubSite.club_id)
        .join(Organization, Organization.id == ClubSite.club_id)
        .where(ClubSite.host == host, ClubSite.status == "active", ClubBrand.published,
               *_live_clubs())
    )).first()
    if row is None:
        return None
    site, brand, club = row
    primary = await club_sites.primary_site(db, club.id)
    spaces = await club_sites.active_spaces(db, club.id)
    shared = spaces and primary is not None and primary.kind == "custom"
    return ResolvedSite(
        club, brand, site, primary.host if primary else site.host,
        surface=site.surface,
        spaces={surface: space.host for surface, space in spaces.items()},
        session_domain=primary.host if shared else None,
    )


async def resolve_slug(db: AsyncSession, slug: str) -> ResolvedSite | None:
    slug = slug.strip().lower()
    if not club_brand.SLUG_PATTERN.fullmatch(slug):
        return None
    row = (await db.execute(
        select(ClubBrand, Organization)
        .join(Organization, Organization.id == ClubBrand.club_id)
        .where(ClubBrand.slug == slug, *_live_clubs())
    )).first()
    if row is None:
        return None
    brand, club = row
    primary = await club_sites.primary_site(db, club.id)
    return ResolvedSite(club, brand, primary, primary.host if primary else "")


async def request_site(request: Request, db: AsyncSession) -> ResolvedSite | None:
    """The published site the request came from, if the web app's server named one."""
    host = trusted_site_host(request)
    return await resolve_host(db, host) if host else None


# ----------------------------------------------------------------------------
# The brand of an access e-mail
# ----------------------------------------------------------------------------
def email_brand(resolved: ResolvedSite | None) -> EmailBrand | None:
    if resolved is None:
        return None
    try:
        return EmailBrand(
            name=club_brand.public_name(resolved.club, resolved.brand),
            origin=f"https://{resolved.canonical_host}",
            logo_url=resolved.club.logo_url,
            color=resolved.brand.color,
        )
    except ValueError:
        logger.warning("club %s has no usable domain for its e-mails", resolved.club.id)
        return None


@dataclass(frozen=True)
class SiteBrand:
    """The brand of a club's site and whose it is: plain values, safe in a background task."""

    brand: EmailBrand
    club_id: uuid.UUID


async def _brand_or_none(
    db: AsyncSession, lookup: Callable[[], Awaitable[ResolvedSite | None]]
) -> SiteBrand | None:
    await db.flush()  # a failure of the caller's own writes stays the caller's
    try:
        # A savepoint: a failed query must not abort the caller's transaction.
        async with db.begin_nested():
            resolved = await lookup()
            brand = email_brand(resolved)
            return SiteBrand(brand, resolved.club.id) if brand else None
    except Exception:
        logger.exception("could not resolve the club brand of an e-mail")
        return None


async def site_brand_for_request(request: Request, db: AsyncSession) -> SiteBrand | None:
    """The brand, and the club, of the site the request came from, if it came from one."""
    if trusted_site_host(request) is None:
        return None  # no query for who does not use a club site
    return await _brand_or_none(db, lambda: request_site(request, db))


async def email_brand_for_request(request: Request, db: AsyncSession) -> EmailBrand | None:
    """`site_brand_for_request` for a mail that carries nothing of value outside that club."""
    site = await site_brand_for_request(request, db)
    return site.brand if site else None


async def brand_for_account(
    db: AsyncSession, site: SiteBrand | None, user: User
) -> EmailBrand | None:
    """The site's brand for a mail with a secret that opens `user`'s account; None (the
    platform's mail) unless the account is the club's own.

    The link leads to the club's domain, and whoever controls that domain can read it. So: an
    ACTIVE member of that club, none of whose roles, principal or not, is administrative."""
    if site is None:
        return None
    try:
        async with db.begin_nested():
            membership = await memberships.active_membership(db, user.id)
            if membership is None or membership.club_id != site.club_id:
                return None
            if any(scoped.role in ADMIN_ROLES for scoped in await effective_roles(db, user)):
                return None
            return site.brand
    except Exception:
        logger.exception("could not tell whether an account is the club's own")
        return None


async def email_brand_for_club(db: AsyncSession, club_id: uuid.UUID) -> EmailBrand | None:
    """The brand of a club with a published brand and an active primary domain."""

    async def lookup() -> ResolvedSite | None:
        primary = await club_sites.primary_site(db, club_id)
        return await resolve_host(db, primary.host) if primary else None

    site = await _brand_or_none(db, lookup)
    return site.brand if site else None


def brand_kwargs(brand: EmailBrand | None) -> dict:
    """For the `send_*` calls: without a club's brand they are called as they always were."""
    return {"brand": brand} if brand else {}


def version_of(out: ClubSiteOut) -> str:
    """Changes whenever anything else in the answer does (it is also its ETag)."""
    canonical = json.dumps(out.model_dump(mode="json", exclude={"version"}), sort_keys=True,
                           separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def as_site_out(resolved: ResolvedSite, *, requested_host: str, ministry: MinistryRef | None,
                ministries: list[MinistryRef], preview: bool) -> ClubSiteOut:
    club, brand = resolved.club, resolved.brand
    copied = {field: getattr(brand, field) for field in SiteBrandOut.model_fields
              if field not in ("name", "short_name", "logo_url")}
    out = ClubSiteOut(
        club=SiteClubOut(id=club.id, name=club.name),
        ministry=ministry,
        ministries=ministry_service.sorted_refs(ministries),
        # A pending club's site resolves too, and a request there would be refused.
        accepts_requests=club.status == "active" and memberships.accepts_requests(club),
        slug=brand.slug,
        host=resolved.canonical_host,
        requested_host=requested_host,
        # A space is an address of its own: the web does not send it to the primary.
        is_canonical=(preview or requested_host == resolved.canonical_host
                      or resolved.surface in club_sites.SPACES),
        preview=preview,
        version="",
        brand=SiteBrandOut(name=club_brand.public_name(club, brand),
                           short_name=club_brand.public_short_name(club, brand),
                           logo_url=club.logo_url, **copied),
        surface=resolved.surface,
        surfaces=SiteSurfacesOut(door=resolved.canonical_host,
                                 admin=resolved.spaces.get("admin"),
                                 dash=resolved.spaces.get("dash")),
        session_domain=resolved.session_domain,
    )
    return out.model_copy(update={"version": version_of(out)})
