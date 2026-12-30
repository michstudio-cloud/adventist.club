"""Club membership (Bloque E): the ONLY writer of `users.organization_id` and
of the club role of an account.

    PENDING_CONSENT -> PENDING_APPROVAL -> ACTIVE -> ENDED
    REJECTED (the club said no) · CANCELLED (withdrawn or superseded)

Integrity rules (spec §6):
  1. `users.organization_id` of a club account = the club of its single ACTIVE
     membership, or NULL. Only `activate` and `end` write either of them.
  2. A minor never reaches ACTIVE without `consent_at` for THAT membership, and
     a minor only ever holds STUDENT.
  3. Nobody grants a role they do not outrank (app/rbac.py decides); nobody
     approves or removes themselves through the management path.
  6. One club at a time: a transfer ends A and activates B in one transaction,
     which the partial unique index enforces underneath.

Every function here only *stages* its change (rows and audit) on the caller's
session; the router commits, so a change and its audit row live or die together.
"""
import uuid
from datetime import timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import and_, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ClubInvitation,
    ClubMembership,
    ClubUnit,
    Guardianship,
    Organization,
    User,
)
from app.people import is_minor_user
from app.rbac import (
    CONSENT_GRANTED,
    can_act_on_membership,
    can_grant_club_role,
    ministry_change_refusal,
)
from app.reach import Reach, born_with, reach_of
from app.security import (
    CLUB_APPROVED,
    CLUB_APPROVED_BY_CLUB,
    CLUB_DIRECTOR,
    CLUB_LEVEL_ROLES,
    CLUB_SCOPED_ROLES,
    INSTRUCTOR,
    STUDENT,
    generate_url_token,
    sha256_hex,
    utcnow,
)
from app.schemas.ministry import MinistryRef
from app.services import join_rules, officers, units
from app.services import ministries as ministry_service
from app.services.audit import record_audit

CLUB_TYPE = "club"

PENDING_CONSENT = "PENDING_CONSENT"
PENDING_APPROVAL = "PENDING_APPROVAL"
ACTIVE = "ACTIVE"
ENDED = "ENDED"
REJECTED = "REJECTED"
CANCELLED = "CANCELLED"
OPEN_STATUSES = (PENDING_CONSENT, PENDING_APPROVAL)

# end_reason
LEFT, REMOVED, TRANSFERRED = "LEFT", "REMOVED", "TRANSFERRED"
CONSENT_REVOKED, DECLINED, EXPIRED = "CONSENT_REVOKED", "DECLINED", "EXPIRED"

# source
INVITATION, REQUEST, ADMIN, FOUNDER, BACKFILL = (
    "INVITATION",
    "REQUEST",
    "ADMIN",
    "FOUNDER",
    "BACKFILL",
)

MEMBERSHIP = "MEMBERSHIP"

NO_MEMBERSHIP_DETAIL = "No perteneces a ningún club."
ONLY_DIRECTOR_DETAIL = (
    "Eres el único director del club: el relevo lo hace la asociación antes de que puedas salir."
)
MINOR_ROLE_DETAIL = "Un menor de edad sólo puede tener el rol STUDENT."
MEMBERSHIP_NOT_FOUND = "Membresía no encontrada en este club"

# Naming a direction (D6).
MINISTRY_DIRECTION_NEEDS_MINISTRIES = "ministry_direction_needs_ministries"
DIRECTOR_KIND_REQUIRED = "director_kind_required"
# `via` of the audit row of a direction: named by the administration, or from inside the club.
VIA_ADMIN = "admin"
VIA_ROSTER = "club_roster"
VIA_INVITATION = "club_invitation"
# Approving a transfer that would leave the person's club without its direction.
LAST_CLUB_DIRECTION = "last_club_direction"


# ----------------------------------------------------------------------------
# Lookups
# ----------------------------------------------------------------------------
async def active_membership(db: AsyncSession, user_id: uuid.UUID) -> ClubMembership | None:
    stmt = select(ClubMembership).where(
        ClubMembership.user_id == user_id, ClubMembership.status == ACTIVE
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def open_memberships(db: AsyncSession, user_id: uuid.UUID) -> list[ClubMembership]:
    stmt = (
        select(ClubMembership)
        .where(ClubMembership.user_id == user_id, ClubMembership.status.in_(OPEN_STATUSES))
        .order_by(ClubMembership.created_at)
    )
    return list((await db.execute(stmt)).scalars().all())


async def get_club(db: AsyncSession, club_id: uuid.UUID) -> Organization:
    club = await db.get(Organization, club_id)
    if club is None or club.type != CLUB_TYPE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Club no encontrado")
    return club


async def get_membership_of_club(
    db: AsyncSession,
    club: Organization,
    membership_id: uuid.UUID,
    *,
    reach: Reach | None,
) -> ClubMembership:
    """404 for a membership of another club, and for one out of the caller's `reach` (None: the
    whole club): an outsider learns nothing."""
    stmt = select(ClubMembership).where(
        ClubMembership.id == membership_id, ClubMembership.club_id == club.id
    )
    membership = (await db.execute(stmt)).scalar_one_or_none()
    if membership is None or (reach is not None and not reach.covers(membership.ministry_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBERSHIP_NOT_FOUND)
    return membership


async def lock_membership(
    db: AsyncSession, membership: ClubMembership, *, reach: Reach | None
) -> None:
    """Read the row again and hold it until the commit; 404 when it left the caller's `reach`
    meanwhile (None: whoever calls answers for that). Whether somebody may change it depends
    on its role and its ministry, so neither may move between the check and the write: a
    promotion crossing a cleared ministry would make a direction of the whole club."""
    await db.refresh(membership, with_for_update=True)
    if reach is not None and not reach.covers(membership.ministry_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBERSHIP_NOT_FOUND)


async def lock_active(
    db: AsyncSession, membership: ClubMembership, member: User
) -> ClubMembership | None:
    """`lock_membership`, with the account read again too. None when they left the club while
    this waited: to the caller, somebody who is not a member any more."""
    # No reach: it is the person's own acceptance, or an act of the administration.
    await lock_membership(db, membership, reach=None)
    await db.refresh(member)
    return membership if membership.status == ACTIVE else None


async def member_known_to_club(db: AsyncSession, membership: ClubMembership) -> User:
    """The person behind a membership the club may act on.

    A minor nobody has authorized answers like an unknown id (§7): the club does not get to
    know the row exists, neither while the guardian decides nor once the request is over.
    """
    member = await db.get(User, membership.user_id)
    unauthorized_minor = membership.status == PENDING_CONSENT or (
        membership.status != ACTIVE
        and membership.consent_at is None
        and member is not None
        and is_minor_user(member)
    )
    if member is None or unauthorized_minor:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBERSHIP_NOT_FOUND)
    return member


def _active_directors(club_id: uuid.UUID):
    return select(ClubMembership.id).where(
        ClubMembership.club_id == club_id,
        ClubMembership.status == ACTIVE,
        ClubMembership.role == CLUB_DIRECTOR,
    )


async def counted_directions(db: AsyncSession, club_id: uuid.UUID) -> set[uuid.UUID]:
    """The memberships of the directors with the whole club in view that the administration
    named. The direction of a ministry does not count, nor a JA one the club invited: with
    those, a director would hand the club over without the association."""
    stmt = (
        _active_directors(club_id)
        .join(User, User.id == ClubMembership.user_id)
        .where(ClubMembership.ministry_id.is_(None), User.club_approval_via.is_(None))
    )
    return set((await db.execute(stmt)).scalars().all())


async def _lock_director(db: AsyncSession, membership: ClubMembership) -> None:
    """`lock_membership` for somebody who may be the last direction: it holds every director of the
    club, in one order, so two of them cannot go at the same time, each counting on the other."""
    await db.execute(
        _active_directors(membership.club_id).order_by(ClubMembership.id).with_for_update()
    )
    # No reach: a director who leaves does it themselves, maybe for a club whose direction is the
    # one deciding, and only somebody who reaches the whole club changes the ministry of one.
    await lock_membership(db, membership, reach=None)


def _is_club_direction(membership: ClubMembership) -> bool:
    return membership.role == CLUB_DIRECTOR and membership.ministry_id is None


async def _require_another_direction(
    db: AsyncSession, membership: ClubMembership, detail: str = ONLY_DIRECTOR_DETAIL
) -> None:
    """409 when `membership` is the last direction of the whole club that the administration
    named (D6). A club without one has nobody to certify or to decide. Whoever is not one of
    them goes freely. Lock it first: `_lock_director`."""
    if _is_club_direction(membership) and await counted_directions(db, membership.club_id) == {
        membership.id
    }:
        raise join_rules.JoinRefused(status.HTTP_409_CONFLICT, detail, join_rules.OTHER)


async def require_a_direction_stays(
    db: AsyncSession, current: ClubMembership, detail: str = ONLY_DIRECTOR_DETAIL
) -> None:
    """Asked before somebody's ACTIVE membership closes because they go to another club, or open
    one: an active club of several ministries is never left to its ministry directions alone.
    Any other club lets its director go, and so does a transfer the administration makes."""
    if current.role != CLUB_DIRECTOR:
        return
    await _lock_director(db, current)
    if current.status != ACTIVE or not _is_club_direction(current):
        return
    club = await get_club(db, current.club_id)
    if club.status == "active" and len(await ministry_service.list_of(db, club)) >= 2:
        await _require_another_direction(db, current, detail)


# ----------------------------------------------------------------------------
# The two writers
# ----------------------------------------------------------------------------
def _attached_elsewhere(member: User, club_id: uuid.UUID) -> bool:
    """Bloque I: somebody whose principal role (`users.role`) is administrative and on
    another node also holds this club membership (`role_assignments`). Their two
    columns belong to that principal, not to the club. Never true for a single-role
    account: a club account's `organization_id` IS its club (rule 1)."""
    return member.role not in CLUB_LEVEL_ROLES and member.organization_id != club_id


async def _mirror_roles(db: AsyncSession, user_id, club_id, actor: User | None) -> None:
    # Imported lazily: role_assignments reads memberships, never the other way round at import.
    from app.services import role_assignments

    await role_assignments.mirror_club_membership(db, user_id, club_id, actor=actor)


async def _on_club_changed(db: AsyncSession, user_id: uuid.UUID, club_id: uuid.UUID | None) -> None:
    """
    Move the member's open portfolio enrollments to their new club, so the
    review queue of block A does not wait for the next write. Imported lazily:
    block E must keep working on a database where 007 has not been applied.
    """
    try:
        from app.services import portfolio
    except Exception:  # pragma: no cover - portfolio is part of the same deploy
        return
    await portfolio.on_club_changed(db, user_id, club_id)


async def activate(
    db: AsyncSession,
    membership: ClubMembership,
    *,
    actor: User | None,
    member: User,
    request: Request | None = None,
    audit_action: str = "MEMBERSHIP_APPROVE",
) -> ClubMembership:
    """
    Turn a membership into the person's ACTIVE one: it writes
    `users.organization_id` and `users.role`, cancels their other open
    memberships and, if they were active elsewhere, ends that one as a
    TRANSFERRED transfer — all in the caller's transaction.
    """
    already_active = membership.status == ACTIVE
    if is_minor_user(member):
        if membership.role != STUDENT:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, MINOR_ROLE_DETAIL)
        if not already_active and membership.consent_at is None:
            # Rule 2. The consent flow (E3) is the only thing that sets it.
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Falta el consentimiento de un tutor para este club.",
            )

    now = utcnow()
    current = await active_membership(db, member.id)
    if current is not None and current.id != membership.id:
        if current.club_id == membership.club_id:
            raise HTTPException(status.HTTP_409_CONFLICT, "Ya eres miembro de este club.")
        _close(current, end_reason=TRANSFERRED, actor=actor, now=now)
        await _close_ja_cargo(db, current, actor=actor or member, request=request)
        # E7: the letter backs the person before the church of the club they
        # are leaving; the new club validates them again (integrity rule 7).
        member.leader_verified_until = None
        await units.release_counselor_posts(db, current.club_id, member.id)
        record_audit(
            db,
            action="MEMBERSHIP_TRANSFER",
            entity_type="USER",
            entity_id=member.id,
            actor=actor or member,
            details=f"Transfer to club {membership.club_id}",
            metadata={
                "from_club_id": str(current.club_id),
                "to_club_id": str(membership.club_id),
                "from_membership_id": str(current.id),
                "to_membership_id": str(membership.id),
            },
            request=request,
        )

    await _cancel_other_requests(db, membership)

    membership.status = ACTIVE
    membership.started_at = membership.started_at or now
    membership.ended_at = None
    membership.end_reason = None
    membership.updated_at = now
    # E5: an invitation may already point at a unit. A full unit never stops
    # somebody joining the club — they land without one and the club is told.
    if membership.unit_id is None and membership.invitation_id is not None:
        invitation = await db.get(ClubInvitation, membership.invitation_id)
        if invitation is not None:
            await units.place_on_activation(db, membership, invitation.unit_id)
    if actor is not None and membership.decided_by_id is None:
        membership.decided_by_id = actor.id
        membership.decided_at = now

    member.organization_id = membership.club_id
    member.role = membership.role
    await db.flush()
    await _on_club_changed(db, member.id, membership.club_id)
    # Bloque I: the club rows of `role_assignments` follow the membership.
    if current is not None and current.club_id != membership.club_id:
        await _mirror_roles(db, member.id, current.club_id, actor)
    await _mirror_roles(db, member.id, membership.club_id, actor)

    record_audit(
        db,
        action=audit_action,
        entity_type=MEMBERSHIP,
        entity_id=membership.id,
        actor=actor or member,
        details=f"{member.email} is now {membership.role} of club {membership.club_id}",
        metadata={"club_id": str(membership.club_id), "role": membership.role},
        request=request,
    )
    return membership


async def _cancel_other_requests(db: AsyncSession, membership: ClubMembership) -> None:
    """Anything else this person had pending dies with the decision."""
    now = utcnow()
    for other in await open_memberships(db, membership.user_id):
        if other.id != membership.id:
            other.status = CANCELLED
            other.end_reason = EXPIRED
            other.ended_at = now
            other.updated_at = now


async def end(
    db: AsyncSession,
    membership: ClubMembership,
    *,
    end_reason: str,
    actor: User | None,
    member: User,
    reason: str | None = None,
    request: Request | None = None,
    audit_action: str = "MEMBERSHIP_REMOVE",
) -> ClubMembership:
    """
    Close an ACTIVE membership and detach the account: no organization, no
    club-only role, and the open portfolio enrollments lose their club (flow 5
    of block A: nobody can review until there is a club again). A direction that
    was the club's to give falls to STUDENT and may join again.
    """
    now = utcnow()
    _close(membership, end_reason=end_reason, actor=actor, now=now, reason=reason)
    await _close_ja_cargo(db, membership, actor=actor or member, request=request)

    # E5: leaving the club leaves its unit, and whoever is gone leads none of
    # the club's units any more.
    await units.detach_member(db, membership)
    await units.release_counselor_posts(db, membership.club_id, member.id)
    # E7: the church letter vouches for the person before THAT church, so
    # leaving the club leaves the verification behind (integrity rule 7).
    member.leader_verified_until = None

    if _attached_elsewhere(member, membership.club_id):
        # Bloque I: the principal role of this person is an administrative one on
        # another node (`role_assignments`); leaving the club leaves it alone.
        await db.flush()
    else:
        member.organization_id = None
        if member.role in CLUB_SCOPED_ROLES:
            # These two only exist inside a club; INSTRUCTOR and STUDENT are the
            # person's own and survive the exit.
            member.role = STUDENT
        if _is_the_clubs_to_give(member, membership):
            member.role = STUDENT
            await release_direction(db, member, membership, actor=actor, request=request)
        await db.flush()
        await _on_club_changed(db, member.id, None)
    await _mirror_roles(db, member.id, membership.club_id, actor)

    record_audit(
        db,
        action=audit_action,
        entity_type=MEMBERSHIP,
        entity_id=membership.id,
        actor=actor or member,
        details=f"Membership of {member.email} ended ({end_reason})",
        metadata={"club_id": str(membership.club_id), "end_reason": end_reason, "reason": reason},
        request=request,
    )
    return membership


def _close(
    membership: ClubMembership,
    *,
    end_reason: str,
    actor: User | None,
    now,
    reason: str | None = None,
) -> None:
    """Mark the row as finished. Split out so `activate` can close the previous
    membership of a transfer without detaching the account in between."""
    membership.status = ENDED
    membership.end_reason = end_reason
    membership.ended_at = now
    membership.ended_by_id = actor.id if actor else None
    membership.updated_at = now
    if reason:
        membership.decision_reason = reason


# ----------------------------------------------------------------------------
# Directions (D6): CLUB_DIRECTOR with a ministry, or without one (the whole club)
# ----------------------------------------------------------------------------
def _is_the_clubs_to_give(member: User, membership: ClubMembership) -> bool:
    """A direction that is released when it ends: that of a ministry, whoever named it, and any
    the club itself named (the JA one). One the administration named is the administration's."""
    return membership.role == CLUB_DIRECTOR and (
        membership.ministry_id is not None or member.club_approval_via == CLUB_APPROVED_BY_CLUB
    )


async def _close_ja_cargo(
    db: AsyncSession, membership: ClubMembership, *, actor: User, request: Request | None = None
) -> None:
    """The JA cargo lasts as long as its direction. Called after every change of the role, the
    ministry or the state of a membership; it does nothing while it directs the whole club."""
    if membership.status != ACTIVE or not _is_club_direction(membership):
        await officers.close_ja(db, membership.id, actor=actor, request=request)


async def stage_direction(
    db: AsyncSession,
    member: User,
    membership: ClubMembership,
    *,
    actor: User,
    via: str,
    request: Request | None = None,
) -> None:
    """What naming a direction leaves on the account, whoever names it: `club_approval`
    APPROVED and its audit row. It starts the grace period of decision D4 only when the
    administration names: `club_approval_via` says when it was the club."""
    club = await db.get(Organization, membership.club_id)
    member.club_approval = CLUB_APPROVED
    member.club_approval_reason = None
    member.club_approval_at = utcnow()
    member.club_approval_via = (
        CLUB_APPROVED_BY_CLUB if via in (VIA_ROSTER, VIA_INVITATION) else None
    )
    record_audit(
        db,
        action="CLUB_DIRECTOR_ASSIGN",
        entity_type="ORGANIZATION",
        entity_id=club.id,
        actor=actor,
        details=f"{member.email} appointed director of CLUB {club.name}",
        metadata={"via": via, "director_id": str(member.id), "membership_id": str(membership.id)},
        request=request,
    )


async def release_direction(
    db: AsyncSession,
    member: User,
    membership: ClubMembership,
    *,
    actor: User | None,
    request: Request | None = None,
) -> None:
    """Undo `stage_direction`: with `club_approval` left, no club would take them again."""
    member.club_approval = None
    member.club_approval_reason = None
    member.club_approval_at = None
    member.club_approval_via = None
    record_audit(
        db,
        action="CLUB_DIRECTOR_RELEASE",
        entity_type="ORGANIZATION",
        entity_id=membership.club_id,
        actor=actor or member,
        details=f"{member.email} no longer directs club {membership.club_id}",
        metadata={"director_id": str(member.id), "membership_id": str(membership.id)},
        request=request,
    )


def _write_role(
    db: AsyncSession,
    membership: ClubMembership,
    role: str,
    *,
    actor: User,
    request: Request | None = None,
    audit_extra: dict | None = None,
) -> None:
    """The role of the row, with its audit row. The account's own role is the caller's."""
    previous = membership.role
    membership.role = role
    membership.updated_at = utcnow()
    record_audit(
        db,
        action="MEMBERSHIP_ROLE_CHANGE",
        entity_type=MEMBERSHIP,
        entity_id=membership.id,
        actor=actor,
        details=f"{previous} -> {role}",
        metadata={
            "club_id": str(membership.club_id),
            "from": previous,
            "to": role,
            **(audit_extra or {}),
        },
        request=request,
    )


async def change_in_place(
    db: AsyncSession,
    membership: ClubMembership,
    *,
    member: User,
    role: str,
    ministry: MinistryRef | None,
    actor: User,
    via: str,
    request: Request | None = None,
    audit_extra: dict | None = None,
) -> ClubMembership:
    """Role and ministry of an ACTIVE membership, with everything that follows from them. It
    checks no permission: the caller has, on the row it holds (`lock_membership`).

    `via`: how a direction was named; `audit_extra`: more metadata for both audit rows."""
    if is_minor_user(member) and role != STUDENT:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, MINOR_ROLE_DETAIL)
    before = (membership.role, membership.ministry_id)
    if role != membership.role:
        _write_role(
            db, membership, role, actor=actor, request=request, audit_extra=audit_extra
        )
        if not _attached_elsewhere(member, membership.club_id):
            member.role = role
        await db.flush()
        await _mirror_roles(db, member.id, membership.club_id, actor)
    await _set_ministry(
        db, membership, ministry, actor=actor, request=request, audit_extra=audit_extra
    )
    if role == CLUB_DIRECTOR and before != (membership.role, membership.ministry_id):
        # Nobody directs a club while asking to move to another one.
        await _cancel_other_requests(db, membership)
        await stage_direction(db, member, membership, actor=actor, via=via, request=request)
    elif before[0] == CLUB_DIRECTOR and role != CLUB_DIRECTOR:
        await release_direction(db, member, membership, actor=actor, request=request)
        await _close_ja_cargo(db, membership, actor=actor, request=request)
    return membership


# ----------------------------------------------------------------------------
# What the routers call
# ----------------------------------------------------------------------------
def stage_membership(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    club_id: uuid.UUID,
    role: str,
    status_name: str,
    source: str,
    invitation_id: uuid.UUID | None = None,
    message: str | None = None,
    guardian_email: str | None = None,
    ministry_id: uuid.UUID | None = None,
    requested_post: str | None = None,
) -> ClubMembership:
    """Add a membership row to the session. The caller decides its state."""
    now = utcnow()
    membership = ClubMembership(
        id=uuid.uuid4(),
        user_id=user_id,
        club_id=club_id,
        role=role,
        status=status_name,
        source=source,
        invitation_id=invitation_id,
        message=message,
        guardian_email=guardian_email,
        ministry_id=ministry_id,
        requested_post=requested_post,
        created_at=now,
        updated_at=now,
    )
    db.add(membership)
    return membership


async def close_active_for_move(
    db: AsyncSession, member: User, *, end_reason: str = TRANSFERRED, actor: User | None = None
) -> ClubMembership | None:
    """
    Close the ACTIVE membership WITHOUT detaching the account: the caller is
    attaching it somewhere else in the same transaction. Used by the founder
    path, where a director whose club was refused opens a corrected one.
    """
    current = await active_membership(db, member.id)
    if current is not None:
        _close(current, end_reason=end_reason, actor=actor, now=utcnow())
        await _close_ja_cargo(db, current, actor=actor or member)
        await db.flush()
    return current


async def leave(
    db: AsyncSession, member: User, request: Request | None = None
) -> ClubMembership:
    """`DELETE /memberships/me`. A minor may leave on their own."""
    membership = await active_membership(db, member.id)
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_MEMBERSHIP_DETAIL)
    await _lock_director(db, membership)
    if membership.status != ACTIVE:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_MEMBERSHIP_DETAIL)
    # They may have been named a direction while this waited: `end` reads it from the account.
    await db.refresh(member)
    await _require_another_direction(db, membership)
    return await end(
        db,
        membership,
        end_reason=LEFT,
        actor=member,
        member=member,
        request=request,
        audit_action="MEMBERSHIP_LEAVE",
    )


async def change_role(
    db: AsyncSession,
    membership: ClubMembership,
    *,
    new_role: str,
    actor: User,
    reach: Reach,
    request: Request | None = None,
) -> ClubMembership:
    """`PATCH /clubs/{club_id}/members/{id}`: the role inside the club, which
    is also the account's role while the membership lasts."""
    await lock_membership(db, membership, reach=reach)
    member = await member_known_to_club(db, membership)
    if member.id == actor.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No puedes cambiar tu propio rol.")
    if is_minor_user(member) and new_role != STUDENT:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, MINOR_ROLE_DETAIL)
    if not can_grant_club_role(actor, new_role, reach):
        raise _cannot_grant(new_role)
    # You cannot act on somebody whose role you do not outrank (a secretary
    # never touches an instructor, a director never touches another director).
    if not can_act_on_membership(actor, membership, reach):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "No puedes gestionar a esta persona en el club."
        )
    if new_role == CLUB_DIRECTOR:
        await _require_a_ministry_to_direct(db, membership)

    if membership.status != ACTIVE or new_role == membership.role:
        # A request that waits, or nothing to change: only the row.
        _write_role(db, membership, new_role, actor=actor, request=request)
        return membership
    own = await ministry_service.refs_by_id(db, [membership.ministry_id])
    return await change_in_place(
        db,
        membership,
        member=member,
        role=new_role,
        ministry=own.get(membership.ministry_id),
        actor=actor,
        via=VIA_ADMIN if reach.administration else VIA_ROSTER,
        request=request,
    )


def _cannot_grant(role: str) -> HTTPException:
    return HTTPException(
        status.HTTP_403_FORBIDDEN, f"No puedes conceder el rol {role} en este club."
    )


async def _require_a_ministry_to_direct(db: AsyncSession, membership: ClubMembership) -> None:
    """The roster only names the direction of a ministry, among the people who are in the club.
    A club without ministries has none to direct: the answer it always gave."""
    club = await get_club(db, membership.club_id)
    ministries = await ministry_service.list_of(db, club)
    if membership.status != ACTIVE or not ministries:
        raise _cannot_grant(CLUB_DIRECTOR)
    if membership.ministry_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, DIRECTOR_KIND_REQUIRED)
    await require_ministry_to_direct(db, club, membership.ministry_id)


async def require_ministry_to_direct(
    db: AsyncSession, club: Organization, ministry_id: uuid.UUID
) -> None:
    """A ministry has a direction of its own only in a club of two or more, and one of them."""
    ministries = await ministry_service.list_of(db, club)
    if len(ministries) < 2:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, MINISTRY_DIRECTION_NEEDS_MINISTRIES
        )
    if str(ministry_id) not in {ref.id for ref in ministries}:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, join_rules.MINISTRY_NOT_IN_CLUB
        )


async def remove_member(
    db: AsyncSession,
    membership: ClubMembership,
    *,
    reason: str,
    actor: User,
    reach: Reach,
    request: Request | None = None,
) -> tuple[ClubMembership, User]:
    """`POST /clubs/{club_id}/members/{id}/remove`, always with a reason."""
    await lock_membership(db, membership, reach=reach)
    member = await db.get(User, membership.user_id)
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBERSHIP_NOT_FOUND)
    if member.id == actor.id:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "No puedes darte de baja por esta vía; sal del club."
        )
    if membership.status != ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta membresía ya no está activa.")
    if not can_act_on_membership(actor, membership, reach):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "No puedes dar de baja a esta persona en el club."
        )
    await end(
        db,
        membership,
        end_reason=REMOVED,
        actor=actor,
        member=member,
        reason=reason,
        request=request,
    )
    return membership, member


# ----------------------------------------------------------------------------
# Joining: an invitation accepted, with the guardian's consent when the person
# is a minor (spec §5.9). The state a membership starts in:
#
#   origin                     adult              minor
#   single-use invitation      ACTIVE             PENDING_CONSENT -> ACTIVE
#   multi-use link / request   PENDING_APPROVAL   PENDING_CONSENT -> PENDING_APPROVAL
# ----------------------------------------------------------------------------
CONSENT_DAYS = 14


def _is_administrative(user: User) -> bool:
    return user.role not in CLUB_LEVEL_ROLES


def already_a_member() -> join_rules.JoinRefused:
    return join_rules.JoinRefused(
        status.HTTP_409_CONFLICT, "Ya eres miembro de este club.", join_rules.ALREADY_MEMBER
    )


async def check_can_join(
    db: AsyncSession, member: User, club: Organization, *, confirm_transfer: bool
) -> ClubMembership | None:
    """The refusals that are the same however somebody is trying to join."""
    if _is_administrative(member):
        raise join_rules.JoinRefused(
            status.HTTP_409_CONFLICT,
            "Las cuentas administrativas no pertenecen a un club; su organización es su jurisdicción.",
            join_rules.OTHER,
        )
    if member.role == CLUB_DIRECTOR and member.club_approval is not None:
        raise join_rules.JoinRefused(
            status.HTTP_409_CONFLICT,
            "Ya tienes un club propio; no puedes unirte a otro.",
            join_rules.OTHER,
        )
    current = await active_membership(db, member.id)
    if current is not None:
        if current.club_id == club.id:
            raise already_a_member()
        if not confirm_transfer:
            raise join_rules.JoinRefused(
                status.HTTP_409_CONFLICT,
                "Ya perteneces a otro club: confirma el traslado para cambiarte.",
                join_rules.ALREADY_MEMBER,
            )
        await require_a_direction_stays(db, current)
    existing = [row for row in await open_memberships(db, member.id) if row.club_id == club.id]
    if existing:
        raise join_rules.JoinRefused(
            status.HTTP_409_CONFLICT,
            "Ya tienes una solicitud pendiente en este club.",
            join_rules.OTHER,
        )
    return current


async def approved_guardians(db: AsyncSession, child_id: uuid.UUID) -> list[User]:
    stmt = (
        select(User)
        .join(Guardianship, Guardianship.guardian_id == User.id)
        .where(
            Guardianship.child_id == child_id,
            Guardianship.consent_status == CONSENT_GRANTED,
        )
    )
    return list((await db.execute(stmt)).scalars().all())


def stage_consent_token(membership: ClubMembership) -> str:
    """A fresh consent link for this membership. Single purpose, 14 days, and
    the previous one dies the moment this is called: only the hash is kept."""
    token = generate_url_token()
    membership.consent_token_hash = sha256_hex(token)
    membership.consent_expires_at = utcnow() + timedelta(days=CONSENT_DAYS)
    membership.updated_at = utcnow()
    return token


async def check_can_start(
    db: AsyncSession, member: User, *, role: str, guardian_email: str | None
) -> None:
    """What `start_membership` asks of a minor: only STUDENT, and somebody to authorize them."""
    if not is_minor_user(member):
        return
    if role != STUDENT:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, MINOR_ROLE_DETAIL)
    if not (guardian_email or "").strip() and not await approved_guardians(db, member.id):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Indica el correo de tu madre, padre o tutor para pedir su autorización.",
        )


async def start_membership(
    db: AsyncSession,
    *,
    member: User,
    club: Organization,
    role: str,
    source: str,
    needs_approval: bool,
    invitation_id: uuid.UUID | None = None,
    guardian_email: str | None = None,
    message: str | None = None,
    actor: User | None = None,
    request: Request | None = None,
    audit_action: str,
    ministry_id: uuid.UUID | None = None,
    requested_post: str | None = None,
) -> tuple[ClubMembership, str | None]:
    """
    Create the membership in the state its origin and the member's age dictate.
    Returns the row and, for a minor, the plain consent token to e-mail.
    """
    await check_can_start(db, member, role=role, guardian_email=guardian_email)
    minor = is_minor_user(member)
    guardian_email = (guardian_email or "").strip().lower() or None

    # The row is always born pending and only `activate` turns it ACTIVE: that
    # is what closes a previous membership first, so the "one active club"
    # index is never hit by a transfer.
    membership = stage_membership(
        db,
        user_id=member.id,
        club_id=club.id,
        role=role,
        status_name=PENDING_CONSENT if minor else PENDING_APPROVAL,
        source=source,
        invitation_id=invitation_id,
        message=message,
        guardian_email=guardian_email,
        ministry_id=ministry_id,
        requested_post=requested_post,
    )
    consent_token = stage_consent_token(membership) if minor else None
    await db.flush()

    record_audit(
        db,
        action=audit_action,
        entity_type=MEMBERSHIP,
        entity_id=membership.id,
        actor=actor or member,
        details=f"{member.email} joins club {club.id} as {role} ({membership.status})",
        metadata={"club_id": str(club.id), "role": role, "status": membership.status},
        request=request,
    )
    if not minor and not needs_approval:
        # An adult with a single-use link is in, right now.
        await activate(
            db,
            membership,
            actor=actor,
            member=member,
            request=request,
            audit_action="MEMBERSHIP_APPROVE",
        )
    return membership, consent_token


async def consent_by_token(db: AsyncSession, token: str) -> ClubMembership:
    """The one 404 for any consent link that does not work."""
    stmt = select(ClubMembership).where(
        ClubMembership.consent_token_hash == sha256_hex(token or ""),
        ClubMembership.status == PENDING_CONSENT,
        ClubMembership.consent_expires_at > utcnow(),
    )
    membership = (await db.execute(stmt)).scalar_one_or_none()
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Solicitud no válida o vencida")
    return membership


async def decide_consent(
    db: AsyncSession,
    membership: ClubMembership,
    *,
    guardian: User,
    approve: bool,
    relationship: str = "PARENT",
    request: Request | None = None,
) -> ClubMembership:
    """
    An adult authorizes (or refuses) this minor joining THIS club. The platform
    cannot verify a family tie: the human control is the director, who sees in
    the roster who authorized each minor.
    """
    member = await db.get(User, membership.user_id)
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Solicitud no válida o vencida")
    if guardian.id == member.id or is_minor_user(guardian):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Sólo una persona adulta puede autorizar a un menor."
        )
    if guardian.verification_status != "VERIFIED":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Verifica tu correo antes de autorizar a un menor."
        )
    if membership.status != PENDING_CONSENT:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta solicitud ya fue decidida.")

    now = utcnow()
    # The link is single purpose and single use, whichever way it is answered.
    membership.consent_token_hash = None
    membership.updated_at = now

    if not approve:
        membership.status = CANCELLED
        membership.end_reason = DECLINED
        membership.ended_at = now
        membership.ended_by_id = guardian.id
        record_audit(
            db,
            action="CONSENT_REJECT",
            entity_type=MEMBERSHIP,
            entity_id=membership.id,
            actor=guardian,
            metadata={"club_id": str(membership.club_id)},
            request=request,
        )
        return membership

    await _upsert_guardianship(db, guardian=guardian, child=member, relationship=relationship)
    membership.consent_at = now
    membership.consent_by_id = guardian.id
    record_audit(
        db,
        action="CONSENT_GRANT",
        entity_type=MEMBERSHIP,
        entity_id=membership.id,
        actor=guardian,
        # Ids only: no names of minors and no addresses of guardians.
        metadata={"club_id": str(membership.club_id), "child_id": str(member.id)},
        request=request,
    )

    if await _needs_club_approval(db, membership):
        membership.status = PENDING_APPROVAL
        return membership
    await activate(
        db,
        membership,
        actor=None,
        member=member,
        request=request,
        audit_action="MEMBERSHIP_APPROVE",
    )
    return membership


async def _needs_club_approval(db: AsyncSession, membership: ClubMembership) -> bool:
    """A request always does; a multi-use link does (D2); a single-use link
    was already the club's own decision."""
    if membership.source != INVITATION or membership.invitation_id is None:
        return True
    invitation = await db.get(ClubInvitation, membership.invitation_id)
    return invitation is None or invitation.max_uses > 1


async def _upsert_guardianship(
    db: AsyncSession, *, guardian: User, child: User, relationship: str
) -> Guardianship:
    stmt = select(Guardianship).where(
        Guardianship.guardian_id == guardian.id, Guardianship.child_id == child.id
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        row = Guardianship(
            id=uuid.uuid4(),
            guardian_id=guardian.id,
            child_id=child.id,
            relationship=relationship,
            created_at=utcnow(),
        )
        db.add(row)
    row.consent_status = CONSENT_GRANTED
    row.consent_granted_at = utcnow()
    await db.flush()
    return row


async def revoke_consent(
    db: AsyncSession,
    membership: ClubMembership,
    *,
    guardian: User,
    request: Request | None = None,
) -> ClubMembership:
    """The guardian withdraws the authorization: the club loses access at once
    (block A computes its permissions live, so nothing else has to be undone)."""
    member = await db.get(User, membership.user_id)
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Membresía no encontrada")
    if not any(row.id == guardian.id for row in await approved_guardians(db, member.id)):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Sólo un tutor autorizado puede retirar el permiso."
        )
    if membership.status not in (ACTIVE, PENDING_APPROVAL, PENDING_CONSENT):
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta membresía ya no está vigente.")

    if membership.status != ACTIVE:
        now = utcnow()
        membership.status = CANCELLED
        membership.end_reason = CONSENT_REVOKED
        membership.ended_at = now
        membership.ended_by_id = guardian.id
        membership.updated_at = now
    else:
        await end(
            db,
            membership,
            end_reason=CONSENT_REVOKED,
            actor=guardian,
            member=member,
            request=request,
            audit_action="CONSENT_REVOKE",
        )
    return membership


# ----------------------------------------------------------------------------
# Join requests from `/clubs` (E4): the other door, the one the person opens
# from outside. The club decides; nobody walks in.
# ----------------------------------------------------------------------------
MAX_OPEN_REQUESTS = 3
REQUEST_STALE_DAYS = 30
REJECTION_COOLDOWN_DAYS = 30


def accepts_requests(club: Organization) -> bool:
    """A club may close its door; the default is open (spec §5.2)."""
    profile = (club.metadata_json or {}).get("profile") or {}
    return profile.get("accepts_requests", True) is not False


def is_stale_request(membership: ClubMembership) -> bool:
    """Is it one that `expire_stale_requests` gives up the next time the queue is read?"""
    return membership.source == REQUEST and membership.created_at < utcnow() - timedelta(
        days=REQUEST_STALE_DAYS
    )


async def expire_stale_requests(
    db: AsyncSession, *, club_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None
) -> None:
    """
    A request nobody decided in 30 days is given up as CANCELLED when somebody
    reads the queue. No scheduled task: the read that would show a stale row is
    exactly the moment to close it.
    """
    stmt = select(ClubMembership).where(
        ClubMembership.status.in_(OPEN_STATUSES),
        ClubMembership.source == REQUEST,
        ClubMembership.created_at < utcnow() - timedelta(days=REQUEST_STALE_DAYS),
    )
    if club_id is not None:
        stmt = stmt.where(ClubMembership.club_id == club_id)
    if user_id is not None:
        stmt = stmt.where(ClubMembership.user_id == user_id)
    now = utcnow()
    for membership in (await db.execute(stmt)).scalars().all():
        membership.status = CANCELLED
        membership.end_reason = EXPIRED
        membership.ended_at = now
        membership.updated_at = now


def requested_role(member: User) -> str:
    """What somebody asks to be. An adult who already holds the INSTRUCTOR role
    asks as an instructor; everybody else asks as a member. The club may grant
    something else when it approves."""
    if member.role == INSTRUCTOR and not is_minor_user(member):
        return INSTRUCTOR
    return STUDENT


async def _recent_rejection(db: AsyncSession, member: User, club_id: uuid.UUID) -> bool:
    stmt = select(ClubMembership).where(
        ClubMembership.user_id == member.id,
        ClubMembership.club_id == club_id,
        ClubMembership.status == REJECTED,
        ClubMembership.decided_at > utcnow() - timedelta(days=REJECTION_COOLDOWN_DAYS),
    )
    return (await db.execute(stmt)).scalars().first() is not None


async def request_to_join(
    db: AsyncSession,
    *,
    member: User,
    club: Organization,
    message: str | None = None,
    guardian_email: str | None = None,
    confirm_transfer: bool = False,
    request: Request | None = None,
    ministry: str | None = None,
    post: str | None = None,
    strict_ministry: bool = True,
) -> tuple[ClubMembership, str | None]:
    """`POST /memberships/requests`. Returns the row and, for a minor, the
    consent token to e-mail. `ministry` is a slug; see `join_rules.choose`."""
    if member.verification_status != "VERIFIED":
        raise join_rules.JoinRefused(
            status.HTTP_403_FORBIDDEN,
            "Verifica tu correo antes de solicitar unirte a un club.",
            join_rules.OTHER,
        )
    if club.status != "active":
        raise join_rules.JoinRefused(
            status.HTTP_404_NOT_FOUND, "Club no encontrado", join_rules.CLUB_NOT_FOUND
        )
    if not accepts_requests(club):
        raise join_rules.JoinRefused(
            status.HTTP_409_CONFLICT,
            "Este club no recibe solicitudes por ahora.",
            join_rules.CLUB_CLOSED,
        )
    await check_can_join(db, member, club, confirm_transfer=confirm_transfer)

    await expire_stale_requests(db, user_id=member.id)
    if len(await open_memberships(db, member.id)) >= MAX_OPEN_REQUESTS:
        raise join_rules.JoinRefused(
            status.HTTP_409_CONFLICT,
            f"Ya tienes {MAX_OPEN_REQUESTS} solicitudes abiertas; espera una respuesta o cancela alguna.",
            join_rules.TOO_MANY_REQUESTS,
        )
    if await _recent_rejection(db, member, club.id):
        raise join_rules.JoinRefused(
            status.HTTP_409_CONFLICT,
            f"Este club rechazó tu solicitud hace poco; puedes volver a pedirlo {REJECTION_COOLDOWN_DAYS} días después.",
            join_rules.RECENT_REJECTION,
        )

    chosen = await join_rules.choose(
        db,
        club,
        ministry=ministry,
        post=post,
        minor=is_minor_user(member),
        strict=strict_ministry,
    )
    return await start_membership(
        db,
        member=member,
        club=club,
        role=requested_role(member),
        source=REQUEST,
        needs_approval=True,  # a request is ALWAYS the club's decision
        guardian_email=guardian_email,
        message=message,
        request=request,
        audit_action="MEMBERSHIP_REQUEST",
        ministry_id=uuid.UUID(chosen.id) if chosen else None,
        requested_post=post,
    )


async def cancel_request(
    db: AsyncSession, membership: ClubMembership, *, member: User, request: Request | None = None
) -> ClubMembership:
    if membership.status not in OPEN_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta solicitud ya fue decidida.")
    now = utcnow()
    membership.status = CANCELLED
    membership.ended_at = now
    membership.ended_by_id = member.id
    membership.updated_at = now
    record_audit(
        db,
        action="MEMBERSHIP_CANCEL",
        entity_type=MEMBERSHIP,
        entity_id=membership.id,
        actor=member,
        metadata={"club_id": str(membership.club_id)},
        request=request,
    )
    return membership


async def _set_ministry(
    db: AsyncSession,
    membership: ClubMembership,
    ministry: MinistryRef | None,
    *,
    actor: User,
    request: Request | None = None,
    audit_extra: dict | None = None,
) -> None:
    """The one writer of a membership's ministry. When it changes: its audit row, and the person
    leaves the unit, and the posts of counselor, of another ministry. A unit without one is
    never «of another»."""
    ministry_id = uuid.UUID(ministry.id) if ministry else None
    if ministry_id == membership.ministry_id:
        return
    previous = (await ministry_service.refs_by_id(db, [membership.ministry_id])).get(
        membership.ministry_id
    )
    membership.ministry_id = ministry_id
    membership.updated_at = utcnow()
    record_audit(
        db,
        action="MEMBERSHIP_MINISTRY",
        entity_type=MEMBERSHIP,
        entity_id=membership.id,
        actor=actor,
        metadata={
            "club_id": str(membership.club_id),
            "from": previous.slug if previous else None,
            "to": ministry.slug if ministry else None,
            **(audit_extra or {}),
        },
        request=request,
    )
    await _close_ja_cargo(db, membership, actor=actor, request=request)

    if membership.unit_id is not None:
        unit = await db.get(ClubUnit, membership.unit_id)
        if not units.fits(unit, membership):
            club = await get_club(db, membership.club_id)
            await units.assign_member(
                db,
                club=club,
                membership=membership,
                unit_id=None,
                actor=actor,
                reach=None,  # they only leave a unit: none is looked up
                request=request,
            )
    led = select(ClubUnit).where(
        ClubUnit.club_id == membership.club_id, ClubUnit.counselor_id == membership.user_id
    )
    for unit in (await db.execute(led)).scalars().all():
        if not units.may_lead(unit, membership):
            await units.set_counselor(db, unit, membership=None, actor=actor, request=request)


async def change_ministry(
    db: AsyncSession,
    membership: ClubMembership,
    *,
    club: Organization,
    slug: str | None,
    actor: User,
    reach: Reach,
    request: Request | None = None,
) -> ClubMembership:
    """`PATCH /clubs/{club_id}/members/{id}/ministry`; `None` clears it. The ministry of the
    staff is how far they reach, so who may change it depends on the row (D5)."""
    if membership.role == CLUB_DIRECTOR:
        await _lock_director(db, membership)
    else:
        await lock_membership(db, membership, reach=reach)
    await member_known_to_club(db, membership)
    refusal = ministry_change_refusal(actor, membership, reach)
    if refusal is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, refusal)
    if membership.status != ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta persona no es miembro activo del club.")
    ministry = None if slug is None else await join_rules.club_ministry(db, club, slug)
    if ministry is not None:
        await _require_another_direction(db, membership)
    await _set_ministry(db, membership, ministry, actor=actor, request=request)
    return membership


async def decide_request(
    db: AsyncSession,
    membership: ClubMembership,
    *,
    actor: User,
    reach: Reach,
    approve: bool,
    role: str | None = None,
    reason: str | None = None,
    request: Request | None = None,
    ministry: str | None = None,
) -> tuple[ClubMembership, User]:
    """Approve or reject what is waiting. A minor whose guardian has not
    answered yet is not in this queue at all, so approving cannot bypass rule 2.
    `ministry`, a slug, corrects the requested one on approval; `None` keeps it. Only the
    whole club may correct it to another ministry than the caller's."""
    member = await db.get(User, membership.user_id)
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBERSHIP_NOT_FOUND)
    if member.id == actor.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No puedes decidir tu propia solicitud.")
    if membership.status != PENDING_APPROVAL:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta solicitud ya fue decidida.")

    new_role = role or membership.role
    # A direction is named by invitation or from the roster, never by approving a request.
    if new_role == CLUB_DIRECTOR or not can_grant_club_role(actor, new_role, reach):
        raise _cannot_grant(new_role)

    if not approve:
        now = utcnow()
        membership.status = REJECTED
        membership.decided_by_id = actor.id
        membership.decided_at = now
        membership.decision_reason = reason
        membership.updated_at = now
        record_audit(
            db,
            action="MEMBERSHIP_REJECT",
            entity_type=MEMBERSHIP,
            entity_id=membership.id,
            actor=actor,
            metadata={"club_id": str(membership.club_id), "reason": reason},
            request=request,
        )
        return membership, member

    # Checked before anything is written: a refusal leaves the request as it was.
    corrected = None
    if ministry is not None:
        club = await get_club(db, membership.club_id)
        corrected = await born_with(db, reach, club, ministry)
    current = await active_membership(db, member.id)
    if current is not None and current.club_id != membership.club_id:
        await require_a_direction_stays(db, current, LAST_CLUB_DIRECTION)

    membership.role = new_role
    if corrected is not None:
        await _set_ministry(db, membership, corrected, actor=actor, request=request)
    await activate(db, membership, actor=actor, member=member, request=request)
    return membership, member


async def pending_requests(
    db: AsyncSession, club_id: uuid.UUID, *, reach: Reach | None
) -> list[ClubMembership]:
    """What the club has to decide, cut by the caller's `reach` (None: all of it). Minors appear ONLY once
    their guardian authorized: a minor who asks is invisible to the club until then (§7)."""
    await expire_stale_requests(db, club_id=club_id)
    stmt = (
        select(ClubMembership)
        .where(
            ClubMembership.club_id == club_id,
            ClubMembership.status == PENDING_APPROVAL,
        )
        .order_by(ClubMembership.created_at)
    )
    if reach is not None:
        stmt = stmt.where(reach.where(ClubMembership.ministry_id))
    return list((await db.execute(stmt)).scalars().all())


def _directors_of(club_id: uuid.UUID):
    return (
        select(User)
        .join(ClubMembership, ClubMembership.user_id == User.id)
        .where(
            ClubMembership.club_id == club_id,
            ClubMembership.status == ACTIVE,
            ClubMembership.role == CLUB_DIRECTOR,
        )
    )


async def directors_reaching(
    db: AsyncSession, club: Organization, ministry_id: uuid.UUID | None
) -> list[tuple[User, Reach]]:
    """The directors who see a row of `ministry_id` (None: of no ministry), each with their
    reach: whoever tells them something counts only what they see."""
    directors = (await db.execute(_directors_of(club.id))).scalars().all()
    reaches = [(director, await reach_of(db, director, club)) for director in directors]
    return [(director, reach) for director, reach in reaches if reach.covers(ministry_id)]


async def director_for(
    db: AsyncSession, club_id: uuid.UUID, ministry_id: uuid.UUID | None
) -> User | None:
    """Who answers for somebody of `ministry_id`: the direction of that ministry, or else the
    direction of the whole club; the oldest of them. In a club with fewer than two ministries
    every direction is of the whole club (D1), whatever its membership says. Never a suspended
    account nor one whose club is not approved."""
    stmt = _directors_of(club_id).where(
        User.status == "ACTIVE",
        or_(User.club_approval.is_(None), User.club_approval == CLUB_APPROVED),
    )
    oldest = (ClubMembership.started_at, ClubMembership.id)
    club = await db.get(Organization, club_id)
    if club is not None and len(await ministry_service.list_of(db, club)) >= 2:
        stmt = stmt.where(
            or_(ClubMembership.ministry_id.is_(None), ClubMembership.ministry_id == ministry_id)
        ).order_by(ClubMembership.ministry_id.is_(None), *oldest)
    else:
        stmt = stmt.order_by(*oldest)
    return (await db.execute(stmt.limit(1))).scalars().first()


async def listed_directors(
    db: AsyncSession, ministries: dict[uuid.UUID, list[MinistryRef]]
) -> dict[uuid.UUID, User]:
    """Who the administration's list names as the director of each club of a page, in one query.
    `ministries`: those of each club.

    Not `director_for`: here a pending or rejected club still shows its founder, and a suspended
    director is better than none. Of the directions of the whole club, one the administration
    named goes before one the club invited; then an ACTIVE account; then the oldest. A club
    without any lists the oldest director's account attached to it."""
    directs = (ClubMembership.status == ACTIVE, ClubMembership.role == CLUB_DIRECTOR)
    people = union_all(
        select(ClubMembership.user_id).where(ClubMembership.club_id.in_(ministries), *directs),
        select(User.id).where(User.organization_id.in_(ministries), User.role == CLUB_DIRECTOR),
    )
    stmt = (
        select(User, ClubMembership)
        .outerjoin(ClubMembership, and_(ClubMembership.user_id == User.id, *directs))
        .where(User.id.in_(people))
        .order_by(User.created_at, User.id)
    )
    rows = (await db.execute(stmt)).all()

    directions = [
        (person, row)
        for person, row in rows
        if row is not None
        and row.club_id in ministries
        and (row.ministry_id is None or len(ministries[row.club_id]) < 2)
    ]
    directions.sort(
        key=lambda pair: (
            pair[0].club_approval_via is not None,
            pair[0].status != "ACTIVE",
            pair[1].started_at or pair[1].created_at,
            pair[1].id,
        )
    )
    found: dict[uuid.UUID, User] = {}
    for person, row in directions:
        found.setdefault(row.club_id, person)
    for person, _ in rows:
        if person.role == CLUB_DIRECTOR and person.organization_id in ministries:
            found.setdefault(person.organization_id, person)
    return found


# ----------------------------------------------------------------------------
# `PATCH /users/{id}` delegates here (spec §5.3: no router writes these two
# columns on a club account by itself).
# ----------------------------------------------------------------------------
async def apply_admin_change(
    db: AsyncSession,
    *,
    actor: User,
    target: User,
    changes: dict,
    request: Request | None = None,
) -> bool:
    """
    Keep `club_memberships` in step with an administrator's `PATCH /users/{id}`.

    Returns True when this function already wrote `organization_id` and `role`,
    so the router must not assign them again.
    """
    wants_org = "organization_id" in changes
    wants_role = "role" in changes
    if not wants_org and not wants_role:
        return False

    current = await active_membership(db, target.id)
    if current is not None:
        # Before anything is read from the account: they may have left while this waited.
        current = await lock_active(db, current, target)
    new_role = changes.get("role", target.role)
    new_org_id = changes["organization_id"] if wants_org else target.organization_id

    # Asked before anything is written: whatever they directed ends with the role.
    released = (
        current is not None
        and _is_the_clubs_to_give(target, current)
        and new_role != CLUB_DIRECTOR
    )

    club = None
    if new_org_id is not None and new_role in CLUB_LEVEL_ROLES:
        node = await db.get(Organization, new_org_id)
        if node is not None and node.type == CLUB_TYPE:
            club = node

    if club is None:
        # Administrative account, or a club-level role attached to a field
        # office: neither has a membership. Whatever it had is closed.
        if current is not None:
            await end(
                db,
                current,
                end_reason=REMOVED,
                actor=actor,
                member=target,
                reason="Cambio administrativo",
                request=request,
            )
        target.organization_id = new_org_id
        target.role = new_role
        return True

    if current is not None and current.club_id == club.id:
        # Same club: only the role can have moved. No transfer, no re-activation.
        # A form that sends back the role they already have names nobody.
        named = (
            wants_role
            and new_role == CLUB_DIRECTOR
            and (
                current.role != CLUB_DIRECTOR
                or target.role != CLUB_DIRECTOR
                or target.organization_id != club.id
            )
        )
        if current.role != new_role:
            current.role = new_role
            current.updated_at = utcnow()
            record_audit(
                db,
                action="MEMBERSHIP_ROLE_CHANGE",
                entity_type=MEMBERSHIP,
                entity_id=current.id,
                actor=actor,
                details=f"{target.role} -> {new_role}",
                metadata={"club_id": str(club.id), "from": target.role, "to": new_role},
                request=request,
            )
            await _close_ja_cargo(db, current, actor=actor, request=request)
        target.organization_id = club.id
        target.role = new_role
        await db.flush()
        await _mirror_roles(db, target.id, club.id, actor)
        if named:
            # The administration names the direction of the club, never that of a ministry (D6).
            target.club_approval_via = None
            await _set_ministry(db, current, None, actor=actor, request=request)
        elif released:
            await release_direction(db, target, current, actor=actor, request=request)
        return True

    membership = stage_membership(
        db,
        user_id=target.id,
        club_id=club.id,
        role=new_role if new_role in CLUB_LEVEL_ROLES else STUDENT,
        status_name=PENDING_APPROVAL,
        source=ADMIN,
    )
    await db.flush()
    await activate(
        db, membership, actor=actor, member=target, request=request, audit_action="MEMBERSHIP_APPROVE"
    )
    if new_role == CLUB_DIRECTOR:
        # Whoever named them before, now it is the administration.
        target.club_approval_via = None
    elif released:
        await release_direction(db, target, current, actor=actor, request=request)
    return True


async def membership_out(db: AsyncSession, membership, club, *, unit=None, counselor=None):
    """`MembershipOut` with the club's ministries (019/022), principal first: what the
    selector of the desk shell and every «my club» screen show instead of assuming one.
    `ministry` is the membership's own; `scope`, how far its holder reaches in the club, and
    `titles`, their open cargos."""
    from app.schemas.membership import as_membership_out

    ministries = await ministry_service.list_of(db, club) if club is not None else []
    own = await ministry_service.refs_by_id(db, [membership.ministry_id])
    scope = "club"
    if membership.status == ACTIVE and club is not None:
        holder = await db.get(User, membership.user_id)
        scope = (await reach_of(db, holder, club)).scope
    titles = await officers.titles_by_membership(db, [membership.id])
    return as_membership_out(
        membership,
        club,
        unit=unit,
        counselor=counselor,
        ministries=ministries,
        ministry=own.get(membership.ministry_id),
        scope=scope,
        titles=titles.get(membership.id, []),
    )
