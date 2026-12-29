"""Invitations to a club (Bloque E, E3).

Two shapes, and the difference is the whole point of decision D2:

  * a SINGLE-USE link (the default) is handed to one person, lasts 7 days and
    puts an adult straight into the club;
  * a MULTI-USE link — the one shared in a WhatsApp group or shown as a QR at
    the meeting — only ever carries the STUDENT role, lasts 30 days and leaves
    whoever uses it waiting for the director. A leaked link must not put
    strangers next to minors, nor fill block A's review queue.

Staff roles are always single use AND nominal: only the account with that
e-mail can accept. A direction is one of them, of a ministry or JA (`post`).

An invitation belongs to a ministry of the club, or to the whole club (NULL):
whoever accepts is born in it, and staff who reach one ministry only make and
see its own (`app.reach`). Somebody who is already in the club may accept a
staff link too: their membership changes in place, if whoever invited them could
have made that change by hand.

The token is a URL secret: it is stored as SHA-256 only, travels in JSON bodies
only, and is shown exactly once to whoever created it.
"""
import urllib.parse
import uuid
from datetime import timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import ClubInvitation, ClubMembership, Organization, User
from app.people import is_minor_user
from app.rbac import can_act_on_membership, can_grant_club_role, can_manage_members
from app.reach import Reach, born_with, reach_of
from app.security import (
    CLUB_DIRECTOR,
    CLUB_SECRETARY,
    COUNSELOR,
    INSTRUCTOR,
    STUDENT,
    generate_url_token,
    sha256_hex,
    utcnow,
)
from app.services import ministries as ministry_service
from app.services import officers, units
from app.services.audit import record_audit

# E8 opened the last one: the director appoints the secretary with a NOMINAL,
# single-use link (it is a staff role) or from the roster (spec §5.7).
INVITABLE_ROLES = (STUDENT, COUNSELOR, INSTRUCTOR, CLUB_SECRETARY, CLUB_DIRECTOR)
# Roles that always need a named invitee: the club is handing out authority.
STAFF_ROLES = (COUNSELOR, INSTRUCTOR, CLUB_SECRETARY, CLUB_DIRECTOR)
# The `post` of the JA direction (and the title of its cargo), and its refusal for other roles.
DIRECTOR_JA = "DIRECTOR_JA"
POST_ONLY_FOR_DIRECTOR = "post_only_for_director"

SINGLE_USE_DAYS = 7
MULTI_USE_DAYS = 30
MAX_EXPIRY_DAYS = 90
MAX_USES = 200
# Enough for a whole club's intake, low enough that a forgotten link is noticed. Counted per
# ministry; the links without one count together.
MAX_LIVE_PER_CLUB = 20

# Computed states (nothing is stored: they are derived from the row).
ACTIVE, EXPIRED, REVOKED, EXHAUSTED = "ACTIVE", "EXPIRED", "REVOKED", "EXHAUSTED"

INVITATION = "INVITATION"
# ONE answer for "does not exist", "expired", "revoked" and "used up": a
# stranger poking at /join must learn nothing at all.
INVALID_DETAIL = "Invitación no válida o vencida"


def invalid_invitation() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, INVALID_DETAIL)


def state_of(invitation: ClubInvitation, now=None) -> str:
    now = now or utcnow()
    if invitation.revoked_at is not None:
        return REVOKED
    if invitation.expires_at <= now:
        return EXPIRED
    if invitation.uses >= invitation.max_uses:
        return EXHAUSTED
    return ACTIVE


def requires_approval(invitation: ClubInvitation) -> bool:
    """A multi-use link never activates anybody on its own (D2)."""
    return invitation.max_uses > 1


def join_url(token: str, origin: str | None = None) -> str:
    """`origin` is the club's own domain, when it has one."""
    return f"{origin or settings.frontend_url}/join?t={token}"


def whatsapp_url(club_name: str, token: str, origin: str | None = None) -> str:
    where = "" if origin else " en Adventist.Club"
    text = f"Te invito a unirte al club {club_name}{where}: {join_url(token, origin)}"
    return "https://wa.me/?text=" + urllib.parse.quote(text)


async def live_count(
    db: AsyncSession, club_id: uuid.UUID, ministry_id: uuid.UUID | None
) -> int:
    """The live links of that club and that ministry (None: those without one)."""
    now = utcnow()
    stmt = select(ClubInvitation).where(
        ClubInvitation.club_id == club_id,
        ClubInvitation.ministry_id.is_not_distinct_from(ministry_id),
        ClubInvitation.revoked_at.is_(None),
        ClubInvitation.expires_at > now,
    )
    rows = (await db.execute(stmt)).scalars().all()
    return len([row for row in rows if row.uses < row.max_uses])


async def create(
    db: AsyncSession,
    *,
    club: Organization,
    actor: User,
    reach: Reach,
    role: str,
    max_uses: int = 1,
    expires_in_days: int | None = None,
    email: str | None = None,
    unit_id: uuid.UUID | None = None,
    ministry: str | None = None,
    post: str | None = None,
    request: Request | None = None,
) -> tuple[ClubInvitation, str]:
    """Returns the row and the plain token, which the caller shows ONCE. `ministry`: a slug."""
    from app.services import memberships as membership_service

    if role not in INVITABLE_ROLES:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"No se puede invitar con el rol {role} todavía."
        )
    if not can_grant_club_role(actor, role, reach):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"No puedes conceder el rol {role} en este club."
        )
    if max_uses > 1 and role != STUDENT:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Un enlace multiuso sólo puede invitar con el rol STUDENT.",
        )
    email = (email or "").strip().lower() or None
    if role in STAFF_ROLES and (email is None or max_uses > 1):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Las invitaciones al personal del club son de un solo uso y necesitan el correo de la persona.",
        )
    if post is not None and role != CLUB_DIRECTOR:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, POST_ONLY_FOR_DIRECTOR)
    born_in = await born_with(db, reach, club, ministry)
    ministry_id = uuid.UUID(born_in.id) if born_in else None
    if role == CLUB_DIRECTOR:
        # The direction of a ministry or the JA one: never both, never neither.
        if (ministry_id is None) == (post is None):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, membership_service.DIRECTOR_KIND_REQUIRED
            )
        if ministry_id is not None:
            await membership_service.require_ministry_to_direct(db, club, ministry_id)
    # E5: a link may already point at a unit, and only at one of this club's, within reach and
    # of the ministry the person will be in.
    unit = await units.unit_of_club_or_400(db, club, unit_id, reach=reach)
    if unit is not None and not units.takes(unit, ministry_id):
        raise HTTPException(status.HTTP_409_CONFLICT, units.UNIT_MINISTRY_MISMATCH)
    if await live_count(db, club.id, ministry_id) >= MAX_LIVE_PER_CLUB:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"El club ya tiene {MAX_LIVE_PER_CLUB} invitaciones vigentes; revoca alguna antes de crear otra.",
        )

    default_days = MULTI_USE_DAYS if max_uses > 1 else SINGLE_USE_DAYS
    days = expires_in_days or default_days
    token = generate_url_token()
    invitation = ClubInvitation(
        id=uuid.uuid4(),
        club_id=club.id,
        created_by_id=actor.id,
        role=role,
        unit_id=unit_id,
        ministry_id=ministry_id,
        post=post,
        email=email,
        token_hash=sha256_hex(token),
        max_uses=max_uses,
        uses=0,
        expires_at=utcnow() + timedelta(days=days),
        created_at=utcnow(),
    )
    db.add(invitation)
    record_audit(
        db,
        action="INVITATION_CREATE",
        entity_type=INVITATION,
        entity_id=invitation.id,
        actor=actor,
        details=f"{role} invitation for club {club.id} ({max_uses} use(s))",
        # No token and no guest address in the audit trail.
        metadata={
            "club_id": str(club.id),
            "role": role,
            "max_uses": max_uses,
            "unit_id": str(unit_id) if unit_id else None,
            "ministry": born_in.slug if born_in else None,
            "post": post,
        },
        request=request,
    )
    return invitation, token


async def by_token(db: AsyncSession, token: str) -> ClubInvitation:
    """Look one up WITHOUT consuming it. Raises the single 404 when unusable."""
    stmt = select(ClubInvitation).where(ClubInvitation.token_hash == sha256_hex(token or ""))
    invitation = (await db.execute(stmt)).scalar_one_or_none()
    if invitation is None or state_of(invitation) != ACTIVE:
        raise invalid_invitation()
    return invitation


async def claim(db: AsyncSession, invitation: ClubInvitation) -> bool:
    """
    Spend one use, atomically. A single UPDATE ... RETURNING (the pattern of
    `verification._claim`): two people accepting the last place of a link at
    the same time cannot both win.
    """
    now = utcnow()
    stmt = (
        update(ClubInvitation)
        .where(
            ClubInvitation.id == invitation.id,
            ClubInvitation.uses < ClubInvitation.max_uses,
            ClubInvitation.revoked_at.is_(None),
            ClubInvitation.expires_at > now,
        )
        .values(uses=ClubInvitation.uses + 1)
        .returning(ClubInvitation.id)
    )
    # The ORM-enabled UPDATE also synchronizes the in-session object, so the
    # count must NOT be incremented again in Python.
    return (await db.execute(stmt)).scalars().first() is not None


async def _inviter_of(db: AsyncSession, invitation: ClubInvitation) -> User | None:
    return await db.get(User, invitation.created_by_id) if invitation.created_by_id else None


async def _could_still_make(
    db: AsyncSession, inviter: User | None, invitation: ClubInvitation, club: Organization
) -> bool:
    """May whoever made this link make it today: that role, in that ministry?"""
    if inviter is None or inviter.status != "ACTIVE":
        return False
    if not await can_manage_members(db, inviter, club):
        return False
    reach = await reach_of(db, inviter, club)
    return can_grant_club_role(inviter, invitation.role, reach) and reach.covers(
        invitation.ministry_id
    )


async def require_makers_authority(
    db: AsyncSession, invitation: ClubInvitation, club: Organization
) -> None:
    """A staff or direction link lasts as long as its maker could make it; after that it is one
    more link that does not work, and its holder is not told why. A STUDENT link does not ask."""
    if invitation.role in STAFF_ROLES and not await _could_still_make(
        db, await _inviter_of(db, invitation), invitation, club
    ):
        raise invalid_invitation()


async def _may_change_in_place(
    db: AsyncSession,
    invitation: ClubInvitation,
    *,
    club: Organization,
    current: ClubMembership,
    member: User,
    inviter: User | None,
) -> bool:
    """Could whoever invited them make this change by hand, today, on the row of somebody who is
    already in the club (D5, D6, D7)? `current` is locked. Never with a STUDENT link."""
    if invitation.role == STUDENT or inviter is None or inviter.id == member.id:
        return False
    if inviter.status != "ACTIVE" or not await can_manage_members(db, inviter, club):
        return False
    if is_minor_user(member):
        return False
    reach = await reach_of(db, inviter, club)
    if not can_grant_club_role(inviter, invitation.role, reach) or not can_act_on_membership(
        inviter, current, reach
    ):
        return False
    if invitation.ministry_id == current.ministry_id:
        return reach.covers(current.ministry_id)
    # From here on their ministry changes: only the whole club does that, and that of the
    # staff only whoever names directions.
    if not reach.club_wide or (current.role != STUDENT and not reach.names_directions):
        return False
    offered = {ref.id for ref in await ministry_service.list_of(db, club)}
    return invitation.ministry_id is None or str(invitation.ministry_id) in offered


async def accept(
    db: AsyncSession,
    *,
    member: User,
    token: str,
    guardian_email: str | None = None,
    confirm_transfer: bool = False,
    request: Request | None = None,
) -> tuple[object, Organization, str | None]:
    """
    Use a link. Shared by `POST /memberships/invitations/accept` and by
    `POST /auth/register`, which runs the whole thing in ONE transaction so a
    bad token leaves no account behind.

    Returns the membership, its club and, for a minor, the consent token to
    e-mail. Every refusal comes before the link is spent. Nothing here commits.
    """
    from app.services import clubs as club_service
    from app.services import memberships as membership_service

    invitation = await by_token(db, token)
    club = await db.get(Organization, invitation.club_id)
    if club is None or club.status != "active":
        raise invalid_invitation()
    if invitation.email and invitation.email.lower() != member.email.lower():
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Esta invitación es para otra cuenta de correo."
        )
    current = await membership_service.active_membership(db, member.id)
    if current is not None and current.club_id == club.id:
        # Held until the commit. None: they left the club while this waited.
        current = await membership_service.lock_active(db, current, member)
    else:
        current = None
    # Read after the wait: whoever invited may have changed meanwhile.
    inviter = await _inviter_of(db, invitation)
    if current is not None:
        if not await _may_change_in_place(
            db, invitation, club=club, current=current, member=member, inviter=inviter
        ):
            raise membership_service.already_a_member()
    else:
        await require_makers_authority(db, invitation, club)
        await membership_service.check_can_join(
            db, member, club, confirm_transfer=confirm_transfer
        )
        if invitation.role == CLUB_DIRECTOR and await club_service.leads_a_club(db, member):
            raise HTTPException(status.HTTP_409_CONFLICT, club_service.DIRECTOR_HAS_CLUB)
        await membership_service.check_can_start(
            db, member, role=invitation.role, guardian_email=guardian_email
        )
    if invitation.role == CLUB_DIRECTOR and invitation.ministry_id is not None:
        # The club may have dropped it since.
        await membership_service.require_ministry_to_direct(db, club, invitation.ministry_id)

    # Spend the use BEFORE creating anything: two people racing for the last
    # place of a link must not both get in.
    if not await claim(db, invitation):
        raise invalid_invitation()

    consent_token = None
    if current is not None:
        membership = await _accept_in_place(
            db, invitation, current=current, member=member, inviter=inviter, request=request
        )
    else:
        membership, consent_token = await membership_service.start_membership(
            db,
            member=member,
            club=club,
            role=invitation.role,
            source=membership_service.INVITATION,
            needs_approval=requires_approval(invitation),
            invitation_id=invitation.id,
            guardian_email=guardian_email,
            request=request,
            audit_action="MEMBERSHIP_INVITE_ACCEPT",
            ministry_id=invitation.ministry_id,
        )
        if invitation.role == CLUB_DIRECTOR:
            # Named by whoever invited them: `require_makers_authority` found them.
            await membership_service.stage_direction(
                db,
                member,
                membership,
                actor=inviter,
                via=membership_service.VIA_INVITATION,
                request=request,
            )
    if invitation.post == DIRECTOR_JA:
        await officers.ensure_open(
            db, club=club, membership=membership, title=DIRECTOR_JA, actor=inviter, request=request
        )
    return membership, club, consent_token


async def _accept_in_place(
    db: AsyncSession,
    invitation: ClubInvitation,
    *,
    current: ClubMembership,
    member: User,
    inviter: User,
    request: Request | None,
) -> ClubMembership:
    """The role and the ministry of the link, on the membership they already have. Its unit is
    not applied."""
    from app.services import memberships as membership_service

    refs = await ministry_service.refs_by_id(db, [invitation.ministry_id])
    record_audit(
        db,
        action="MEMBERSHIP_INVITE_ACCEPT",
        entity_type=membership_service.MEMBERSHIP,
        entity_id=current.id,
        actor=member,
        metadata={
            "club_id": str(current.club_id),
            "role": invitation.role,
            "status": current.status,
            "invitation_id": str(invitation.id),
        },
        request=request,
    )
    return await membership_service.change_in_place(
        db,
        current,
        member=member,
        role=invitation.role,
        ministry=refs.get(invitation.ministry_id),
        actor=inviter,
        via=membership_service.VIA_INVITATION,
        request=request,
        audit_extra={"invitation_id": str(invitation.id), "accepted_by": str(member.id)},
    )


async def revoke(
    db: AsyncSession, invitation: ClubInvitation, *, actor: User, request: Request | None = None
) -> ClubInvitation:
    """Idempotent: revoking a dead link answers the same as revoking a live one."""
    if invitation.revoked_at is None:
        invitation.revoked_at = utcnow()
        invitation.revoked_by_id = actor.id
        record_audit(
            db,
            action="INVITATION_REVOKE",
            entity_type=INVITATION,
            entity_id=invitation.id,
            actor=actor,
            metadata={"club_id": str(invitation.club_id), "role": invitation.role},
            request=request,
        )
    return invitation


RENEW_MULTI_ONLY = "Sólo se renuevan los enlaces multiuso del club"


async def renew(
    db: AsyncSession,
    invitation: ClubInvitation,
    *,
    club: Organization,
    actor: User,
    reach: Reach,
    request: Request | None = None,
) -> tuple[ClubInvitation, str]:
    """Bloque H §4: the club's multi-use link, again. A NEW link with the same rules (role,
    uses, unit, ministry and the same length, never beyond `MAX_EXPIRY_DAYS`) and the old one
    revoked, whatever state it was in. Returns the new row and its plain token, shown ONCE."""
    if invitation.max_uses <= 1:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, RENEW_MULTI_ONLY)
    refs = await ministry_service.refs_by_id(db, [invitation.ministry_id])
    ministry = refs.get(invitation.ministry_id)
    lasted = round((invitation.expires_at - invitation.created_at).total_seconds() / 86400)
    days = min(max(lasted, 1), MAX_EXPIRY_DAYS)
    await revoke(db, invitation, actor=actor, request=request)
    await db.flush()  # the old link stops counting against MAX_LIVE_PER_CLUB
    renewed, token = await create(
        db,
        club=club,
        actor=actor,
        reach=reach,
        role=invitation.role,
        max_uses=invitation.max_uses,
        expires_in_days=days,
        email=invitation.email,
        unit_id=invitation.unit_id,
        ministry=ministry.slug if ministry else None,
        post=invitation.post,
        request=request,
    )
    record_audit(
        db,
        action="INVITATION_RENEW",
        entity_type=INVITATION,
        entity_id=renewed.id,
        actor=actor,
        metadata={"club_id": str(club.id), "role": renewed.role, "renewed_from": str(invitation.id)},
        request=request,
    )
    return renewed, token
