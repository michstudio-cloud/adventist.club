"""Managing a club: its roster and its control data (Bloque E).

Thin: check the permission in `app/rbac.py`, call `app/services/memberships.py`,
serialize. The roster is the one read of this API that shows minors, so its
serializer is deliberately narrow (spec §7): years of age, never a birth date,
never an e-mail, and `guardian_email` only for the director and the
administrators above them — not even for the club's own secretary.
"""
import csv
import io
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.deps import get_current_user
from app.models import ClubInvitation, ClubMembership, Guardianship, Organization, User
from app.people import age_in_years, is_minor_user
from app.rbac import (
    CONSENT_GRANTED,
    TIME_ZONE_FORBIDDEN,
    can_appoint_counselor,
    can_grant_club_role,
    can_manage_members,
    can_set_time_zone,
    can_view_guardian_contact,
    can_view_roster,
    is_admin_role,
    is_master,
    profile_is_minor,
    visible_avatar,
)
from app.reach import Reach, born_with, reach_of, require_club_wide
from app.schemas.membership import (
    BulkApproval,
    ClubProfileOut,
    ClubProfileUpdate,
    ClubRole,
    ConsentSummary,
    InvitationCreate,
    InvitationCreated,
    InvitationOut,
    ManagedMemberRow,
    MemberMinistryUpdate,
    MemberRemoval,
    MemberRoleUpdate,
    MemberRow,
    MembershipEnded,
    MembershipOut,
    MembershipStatus,
    RequestDecision,
    RequestRow,
    as_invitation_out,
)
from app.schemas.secretaria import Completeness
from app.schemas.unit import (
    CounselorAssign,
    MemberUnitAssign,
    MemberUnitOut,
    UnitCreate,
    UnitOut,
    UnitUpdate,
)
from app.security import CLUB_DIRECTOR, STUDENT, utcnow
from app.services import attendance as attendance_service
from app.services import club_logo
from app.services import email as email_service
from app.services import invitations as invitation_service
from app.services import join_rules
from app.services import memberships as membership_service
from app.services import ministries as ministry_service
from app.services import notifications
from app.services import officers as officer_service
from app.services import site_context
from app.services import units as unit_service
from app.services.audit import record_audit

router = APIRouter(prefix="/api/v1/clubs", tags=["clubs"])

NOT_MANAGER_DETAIL = "No tienes permiso para gestionar los miembros de este club"
NOT_ROSTER_DETAIL = "No tienes permiso para ver la nómina de este club"


async def _club_for_manager(
    db: AsyncSession, actor: User, club_id: uuid.UUID
) -> tuple[Organization, Reach]:
    """The club, and how far the caller reaches inside it. Managing it comes first: the reach
    only narrows."""
    club = await membership_service.get_club(db, club_id)
    if not await can_manage_members(db, actor, club):
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_MANAGER_DETAIL)
    return club, await reach_of(db, actor, club)


# ----------------------------------------------------------------------------
# Roster
# ----------------------------------------------------------------------------
@router.get("/{club_id}/members", response_model=None)
async def list_members(
    club_id: uuid.UUID,
    status_filter: MembershipStatus | None = Query(None, alias="status"),
    role: ClubRole | None = None,
    unit_id: uuid.UUID | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[MemberRow | ManagedMemberRow]:
    """`response_model` is left off on purpose: each row is serialized by its
    own class, so `guardian_email` is missing — not null — for the rest of the
    staff. Declaring one model would put the key back into every payload."""
    club = await membership_service.get_club(db, club_id)
    if not await can_view_roster(db, current_user, club):
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_ROSTER_DETAIL)
    if (
        status_filter not in (None, membership_service.ACTIVE, membership_service.PENDING_APPROVAL)
        and not (is_master(current_user) or is_admin_role(current_user))
    ):
        # SEC-07: a minor waiting for consent is invisible to the club until a guardian says
        # yes, and one whose guardian withdrew it leaves the club "at once". The club's own
        # staff list who is in, or asking to be; the history stays with the hierarchy.
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_ROSTER_DETAIL)
    reading = await attendance_service.reading_scope(db, current_user, club)
    sees_guardians = await can_view_guardian_contact(db, current_user, club)

    stmt = (
        # `has_guardian` rides along (the profile's minor rule for accounts without a birth
        # date), so the photo of every row costs no query of its own.
        select(ClubMembership, User, _HAS_GUARDIAN, _HAS_APPROVED_GUARDIAN)
        .join(User, User.id == ClubMembership.user_id)
        .where(
            ClubMembership.club_id == club.id,
            # The roster is the people who are IN the club unless asked otherwise.
            ClubMembership.status == (status_filter or membership_service.ACTIVE),
        )
    )
    # A counselor sees the members of THEIR units and nobody else (D7); staff with a
    # ministry, those of that ministry.
    stmt = attendance_service.narrowed(stmt, reading)
    if role:
        stmt = stmt.where(ClubMembership.role == role)
    if unit_id:
        stmt = stmt.where(ClubMembership.unit_id == unit_id)
    rows = (await db.execute(stmt.order_by(User.name, User.id))).all()
    units = await unit_service.units_by_id(db, club.id)
    # E7: for an INSTRUCTOR or a COUNSELOR the rows of MINORS only come through
    # when they may handle minors. Whoever manages the club (director in grace,
    # secretary, administrators) reads the whole roster: that is how a club is
    # run and how an unverified instructor is noticed in the first place.
    rows = [row for row in rows if not (reading.hide_minors and is_minor_user(row[1]))]
    # Bloque H: cargos and attendance for the whole page in two queries, never one per row.
    extras = await _roster_extras(db, club.id, [row[0].id for row in rows])
    ministries = await ministry_service.refs_by_id(db, [row[0].ministry_id for row in rows])

    return [
        await _member_row(
            db,
            membership,
            member,
            include_guardian_email=sees_guardians,
            units=units,
            has_guardian=has_guardian,
            has_approved_guardian=has_approved_guardian,
            extras=extras,
            ministries=ministries,
        )
        for membership, member, has_guardian, has_approved_guardian in rows
    ]


_HAS_GUARDIAN = (
    exists().where(Guardianship.child_id == User.id).correlate(User).label("has_guardian")
)
# Bloque H: the «guardian» flag of the roster's completeness.
_HAS_APPROVED_GUARDIAN = (
    exists()
    .where(Guardianship.child_id == User.id, Guardianship.consent_status == CONSENT_GRANTED)
    .correlate(User)
    .label("has_approved_guardian")
)


async def _roster_extras(
    db: AsyncSession, club_id: uuid.UUID, membership_ids: list[uuid.UUID]
) -> tuple[dict, dict]:
    """(cargos by membership, attendance % of the last 90 days by membership)."""
    return (
        await officer_service.titles_by_membership(db, membership_ids),
        await attendance_service.pct_90d(db, club_id, membership_ids),
    )


def _completeness(
    membership: ClubMembership, member: User, *, minor: bool, has_approved_guardian: bool
) -> Completeness:
    """Flags, never the data. Consent and guardian only apply to a minor."""
    return Completeness(
        birth_date=member.birth_date is not None,
        consent=not minor or membership.consent_at is not None,
        guardian=not minor or has_approved_guardian,
        email_verified=member.verification_status == "VERIFIED",
    )


async def _member_row(
    db: AsyncSession,
    membership: ClubMembership,
    member: User,
    *,
    include_guardian_email: bool,
    units: dict | None = None,
    has_guardian: bool | None = None,
    has_approved_guardian: bool | None = None,
    extras: tuple[dict, dict] | None = None,
    ministries: dict | None = None,
) -> MemberRow | ManagedMemberRow:
    minor = is_minor_user(member)
    if extras is None:
        # A single row (after a role change): the same data, for one membership.
        extras = await _roster_extras(db, membership.club_id, [membership.id])
    if has_approved_guardian is None:
        has_approved_guardian = bool(
            await db.scalar(
                select(
                    exists().where(
                        Guardianship.child_id == member.id,
                        Guardianship.consent_status == CONSENT_GRANTED,
                    )
                )
            )
        )
    titles, attendance = extras
    if has_guardian is None:
        # A single row (after a role change): ask only when it can change the answer.
        has_guardian = (
            not minor
            and member.birth_date is None
            and bool(await db.scalar(select(exists().where(Guardianship.child_id == member.id))))
        )
    consent = None
    if minor:
        consent = ConsentSummary(
            status="APPROVED" if membership.consent_at else None,
            guardian_name=await _guardian_name(db, membership, member),
        )
    if units is None:
        units = await unit_service.units_by_id(db, membership.club_id)
    if ministries is None:
        ministries = await ministry_service.refs_by_id(db, [membership.ministry_id])
    fields = dict(
        membership_id=str(membership.id),
        user_id=str(member.id),
        name=member.name,
        handle=member.handle,
        avatar_url=visible_avatar(member, is_minor=profile_is_minor(member, has_guardian)),
        role=membership.role,
        status=membership.status,
        is_minor=minor,
        # Years, never the date: the roster is read by the whole staff.
        age=age_in_years(member.birth_date),
        since=membership.started_at,
        consent=consent,
        unit=unit_service.unit_ref(units.get(membership.unit_id)),
        officer_titles=titles.get(membership.id, []),
        completeness=_completeness(
            membership, member, minor=minor, has_approved_guardian=has_approved_guardian
        ),
        attendance_pct_90d=attendance.get(membership.id),
        ministry=ministries.get(membership.ministry_id),
    )
    if not include_guardian_email:
        return MemberRow(**fields)
    return ManagedMemberRow(**fields, guardian_email=membership.guardian_email)


async def _guardian_name(db: AsyncSession, membership: ClubMembership, member: User) -> str | None:
    """Who authorized this minor. The club's human control: the director sees
    that a real adult said yes."""
    if membership.consent_by_id is not None:
        guardian = await db.get(User, membership.consent_by_id)
        return guardian.name if guardian else None
    stmt = (
        select(User.name)
        .join(Guardianship, Guardianship.guardian_id == User.id)
        .where(
            Guardianship.child_id == member.id,
            Guardianship.consent_status == CONSENT_GRANTED,
        )
        .limit(1)
    )
    return (await db.execute(stmt)).scalars().first()


# ----------------------------------------------------------------------------
# The roster as a spreadsheet (Bloque H §3)
# ----------------------------------------------------------------------------
CSV_COLUMNS = [
    "Nombre", "Cargo", "Rol", "Unidad", "Edad", "Estado", "Fecha de ingreso", "Asistencia 90 d (%)",
]
CSV_CONTACT_COLUMNS = ["Correo", "Tutor"]
# A cell that starts like a formula is neutralized (CSV injection).
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _cell(value) -> str:
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(_FORMULA_START) else text


async def _guardian_names(db: AsyncSession, rows: list) -> dict[uuid.UUID, str]:
    """Who authorized each minor of the page, in two queries (see `_guardian_name`)."""
    minors = [(membership, member) for membership, member in rows if is_minor_user(member)]
    if not minors:
        return {}
    by_consent = {m.consent_by_id for m, _ in minors if m.consent_by_id is not None}
    consent_names = (
        dict((await db.execute(select(User.id, User.name).where(User.id.in_(by_consent)))).all())
        if by_consent
        else {}
    )
    approved: dict[uuid.UUID, str] = {}
    stmt = (
        select(Guardianship.child_id, User.name)
        .join(User, User.id == Guardianship.guardian_id)
        .where(
            Guardianship.child_id.in_([member.id for _, member in minors]),
            Guardianship.consent_status == CONSENT_GRANTED,
        )
        .order_by(Guardianship.created_at, Guardianship.id)
    )
    for child_id, name in (await db.execute(stmt)).all():
        approved.setdefault(child_id, name)
    out = {}
    for membership, member in minors:
        name = consent_names.get(membership.consent_by_id) or approved.get(member.id)
        if name:
            out[member.id] = name
    return out


@router.get("/{club_id}/members/export.csv", response_class=Response)
async def export_members(
    club_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The ACTIVE roster as CSV (UTF-8 with BOM, so a spreadsheet opens the accents right),
    within the caller's reach.
    The director and the administrators above also get the adult member's e-mail and the
    name of a minor's guardian; the secretary never does (spec §5.7). Audited."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    with_contact = await can_view_guardian_contact(db, current_user, club)
    # Whoever manages the club reads every unit, minors included (`reading_scope`).
    reading = attendance_service.Reading(units=None, hide_minors=False, reach=reach)
    rows = await attendance_service.active_members(db, club, reading)
    titles, attendance = await _roster_extras(db, club.id, [row[0].id for row in rows])
    units = await unit_service.units_by_id(db, club.id)
    guardians = await _guardian_names(db, rows) if with_contact else {}

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS + (CSV_CONTACT_COLUMNS if with_contact else []))
    for membership, member in rows:
        unit = units.get(membership.unit_id)
        pct = attendance.get(membership.id)
        line = [
            member.name,
            "; ".join(titles.get(membership.id, [])),
            membership.role,
            unit.name if unit is not None else "",
            age_in_years(member.birth_date),
            membership.status,
            membership.started_at.date().isoformat() if membership.started_at else "",
            f"{pct:.1f}" if pct is not None else "",
        ]
        if with_contact:
            # A minor's e-mail never leaves the backend (spec E §7).
            line += ["" if is_minor_user(member) else member.email, guardians.get(member.id, "")]
        writer.writerow([_cell(value) for value in line])

    record_audit(
        db,
        action="EXPORT",
        entity_type="CLUB_ROSTER",
        entity_id=club.id,
        actor=current_user,
        details=f"Roster of club {club.id} as CSV ({len(rows)} rows)",
        metadata={"rows": len(rows), "with_contact": with_contact},
        request=request,
    )
    await db.commit()
    filename = f"nomina-{utcnow().date().isoformat()}.csv"
    return Response(
        content="\ufeff" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ----------------------------------------------------------------------------
# Roles and removals
# ----------------------------------------------------------------------------
@router.patch("/{club_id}/members/{membership_id}", response_model=None)
async def change_member_role(
    club_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: MemberRoleUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MemberRow | ManagedMemberRow:
    club, reach = await _club_for_manager(db, current_user, club_id)
    membership = await membership_service.get_membership_of_club(
        db, club, membership_id, reach=reach
    )
    await membership_service.change_role(
        db, membership, new_role=payload.role, actor=current_user, reach=reach, request=request
    )
    await db.commit()
    return await _changed_member_row(db, current_user, club, membership)


@router.patch("/{club_id}/members/{membership_id}/ministry", response_model=None)
async def change_member_ministry(
    club_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: MemberMinistryUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MemberRow | ManagedMemberRow:
    """Which of the club's ministries a member belongs to: an act of the whole club, refused
    before the row is looked up. Whose ministry, in `rbac.ministry_change_refusal`."""
    club, _ = await _club_for_manager(db, current_user, club_id)
    reach = await require_club_wide(db, current_user, club)
    membership = await membership_service.get_membership_of_club(
        db, club, membership_id, reach=reach
    )
    await membership_service.change_ministry(
        db,
        membership,
        club=club,
        slug=payload.ministry,
        actor=current_user,
        reach=reach,
        request=request,
    )
    await db.commit()
    return await _changed_member_row(db, current_user, club, membership)


async def _changed_member_row(
    db: AsyncSession, actor: User, club: Organization, membership: ClubMembership
) -> MemberRow | ManagedMemberRow:
    """The roster row of a membership just changed, as `actor` may see it."""
    member = await db.get(User, membership.user_id)
    sees_guardians = await can_view_guardian_contact(db, actor, club)
    return await _member_row(db, membership, member, include_guardian_email=sees_guardians)


@router.post("/{club_id}/members/{membership_id}/remove", response_model=MembershipEnded)
async def remove_member(
    club_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: MemberRemoval,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Take somebody off the roster, always with a reason: it reaches them."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    membership = await membership_service.get_membership_of_club(
        db, club, membership_id, reach=reach
    )
    membership, member = await membership_service.remove_member(
        db, membership, reason=payload.reason, actor=current_user, reach=reach, request=request
    )
    await notifications.queue_membership_decision(
        db,
        background,
        membership=membership,
        member=member,
        club=club,
        approved=False,
        reason=payload.reason,
    )
    await db.commit()
    return MembershipEnded(
        membership_id=str(membership.id),
        club_id=str(membership.club_id),
        status=membership.status,
        end_reason=membership.end_reason,
    )


# ----------------------------------------------------------------------------
# The queue of people asking to join (E4)
# ----------------------------------------------------------------------------
@router.get("/{club_id}/requests", response_model=list[RequestRow])
async def list_requests(
    club_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """What the club has to decide. A minor who asked is NOT here until their
    guardian authorized: the club does not get to know about them first (§7)."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    rows = await membership_service.pending_requests(db, club.id, reach=reach)
    # `pending_requests` gives up on stale ones; that write belongs to this read.
    await db.commit()
    ministries = await ministry_service.refs_by_id(db, [row.ministry_id for row in rows])

    out = []
    for membership in rows:
        member = await db.get(User, membership.user_id)
        if member is None:
            continue
        minor = is_minor_user(member)
        out.append(
            RequestRow(
                membership_id=str(membership.id),
                user_id=str(member.id),
                name=member.name,
                role=membership.role,
                status=membership.status,
                is_minor=minor,
                age=age_in_years(member.birth_date),
                message=membership.message,
                source=membership.source,
                created_at=membership.created_at,
                consent=(
                    ConsentSummary(
                        status="APPROVED" if membership.consent_at else None,
                        guardian_name=await _guardian_name(db, membership, member),
                    )
                    if minor
                    else None
                ),
                ministry=ministries.get(membership.ministry_id),
                requested_post=membership.requested_post,
            )
        )
    return out


async def _decide(
    db: AsyncSession,
    background: BackgroundTasks,
    *,
    club: Organization,
    reach: Reach,
    membership_id: uuid.UUID,
    actor: User,
    approve: bool,
    role: str | None,
    reason: str | None,
    request: Request,
    ministry: str | None = None,
) -> ClubMembership:
    membership = await membership_service.get_membership_of_club(
        db, club, membership_id, reach=reach
    )
    membership, member = await membership_service.decide_request(
        db,
        membership,
        actor=actor,
        reach=reach,
        approve=approve,
        role=role,
        reason=reason,
        request=request,
        ministry=ministry,
    )
    await notifications.queue_membership_decision(
        db,
        background,
        membership=membership,
        member=member,
        club=club,
        approved=approve,
        reason=reason,
    )
    await db.commit()
    return membership


@router.post("/{club_id}/requests/{membership_id}/approve", response_model=MembershipOut)
async def approve_request(
    club_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: RequestDecision,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Let somebody in, with the role they asked for or another the actor may
    grant, and the requested ministry unless the body corrects it. If they belonged
    to another club, this is the transfer."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    membership = await _decide(
        db,
        background,
        club=club,
        reach=reach,
        membership_id=membership_id,
        actor=current_user,
        approve=True,
        role=payload.role,
        reason=None,
        request=request,
        ministry=payload.ministry,
    )
    return await membership_service.membership_out(db, membership, club)


@router.post("/{club_id}/requests/{membership_id}/reject", response_model=MembershipOut)
async def reject_request(
    club_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: RequestDecision,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    club, reach = await _club_for_manager(db, current_user, club_id)
    membership = await _decide(
        db,
        background,
        club=club,
        reach=reach,
        membership_id=membership_id,
        actor=current_user,
        approve=False,
        role=None,
        reason=payload.reason,
        request=request,
    )
    return await membership_service.membership_out(db, membership, club)


@router.post("/{club_id}/requests/approve-all", response_model=BulkApproval)
async def approve_all_requests(
    club_id: uuid.UUID,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """One touch per intake (decision D2). Only STUDENT requests: a role that
    carries authority over minors is always decided one by one, and so is somebody
    who says they come to serve (`requested_post`)."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    approved = 0
    for membership in await membership_service.pending_requests(db, club.id, reach=reach):
        if membership.role != STUDENT or membership.requested_post is not None:
            continue
        try:
            membership, member = await membership_service.decide_request(
                db, membership, actor=current_user, reach=reach, approve=True, request=request
            )
        except HTTPException as refusal:
            # The last direction of another club cannot come yet: refused before anything is
            # written, so theirs waits and the rest of the queue does not.
            if refusal.detail != membership_service.LAST_CLUB_DIRECTION:
                raise
            continue
        await notifications.queue_membership_decision(
            db, background, membership=membership, member=member, club=club, approved=True
        )
        approved += 1
    await db.commit()
    return BulkApproval(approved=approved)


# ----------------------------------------------------------------------------
# Invitations (E3)
# ----------------------------------------------------------------------------
async def _invitation_in_reach(
    db: AsyncSession, club: Organization, reach: Reach, invitation_id: uuid.UUID
) -> ClubInvitation:
    """404 for an invitation of another club, and for one out of the caller's reach."""
    stmt = select(ClubInvitation).where(
        ClubInvitation.id == invitation_id,
        ClubInvitation.club_id == club.id,
        reach.where(ClubInvitation.ministry_id),
    )
    invitation = (await db.execute(stmt)).scalar_one_or_none()
    if invitation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitación no encontrada en este club")
    return invitation


async def _invitations_out(
    db: AsyncSession, invitations: list[ClubInvitation]
) -> list[InvitationOut]:
    refs = await ministry_service.refs_by_id(db, [row.ministry_id for row in invitations])
    return [
        as_invitation_out(
            row,
            state=invitation_service.state_of(row),
            requires_approval=invitation_service.requires_approval(row),
            ministry=refs.get(row.ministry_id),
        )
        for row in invitations
    ]


@router.post(
    "/{club_id}/invitations",
    response_model=InvitationCreated,
    status_code=status.HTTP_201_CREATED,
)
async def create_invitation(
    club_id: uuid.UUID,
    payload: InvitationCreate,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The link the club shares. Its token comes back ONCE: it is never stored
    in the clear and no later read can show it again."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    brand = await site_context.email_brand_for_club(db, club.id)
    origin = brand.origin if brand else None
    invitation, token = await invitation_service.create(
        db,
        club=club,
        actor=current_user,
        reach=reach,
        role=payload.role,
        max_uses=payload.max_uses,
        expires_in_days=payload.expires_in_days,
        email=payload.email,
        unit_id=payload.unit_id,
        ministry=payload.ministry,
        post=payload.post,
        request=request,
    )
    log = None
    if invitation.email:
        log = notifications.stage_log(
            db,
            kind=notifications.CLUB_INVITATION,
            email=invitation.email,
            entity_type=notifications.INVITATION,
            entity_id=invitation.id,
        )
    await db.commit()
    out = (await _invitations_out(db, [invitation]))[0]

    if log is not None:
        # What a direction directs, so the mail can say it. Other invitations: as always.
        direction = {}
        if out.role == CLUB_DIRECTOR:
            ref = out.ministry
            direction = {
                "ministry_name": email_service.ministry_label(ref.slug, ref.name) if ref else None,
                "post": out.post,
            }
        # After the commit, and never able to fail the request (pattern of org.py).
        background.add_task(
            notifications.send_and_record,
            email_service.send_club_invitation_email,
            log.id,
            invitation.email,
            club.name,
            invitation.role,
            invitation_service.join_url(token, origin),
            current_user.name,
            **site_context.brand_kwargs(brand),
            **direction,
        )
    return InvitationCreated(
        invitation=out,
        token=token,
        url=invitation_service.join_url(token, origin),
        whatsapp_url=invitation_service.whatsapp_url(club.name, token, origin),
    )


@router.get("/{club_id}/invitations", response_model=list[InvitationOut])
async def list_invitations(
    club_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    club, reach = await _club_for_manager(db, current_user, club_id)
    stmt = (
        select(ClubInvitation)
        .where(ClubInvitation.club_id == club.id, reach.where(ClubInvitation.ministry_id))
        .order_by(ClubInvitation.created_at.desc())
    )
    return await _invitations_out(db, list((await db.execute(stmt)).scalars().all()))


@router.delete("/{club_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    club_id: uuid.UUID,
    invitation_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Kill a link. Idempotent: a link that was already dead answers the same."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    invitation = await _invitation_in_reach(db, club, reach, invitation_id)
    if not can_grant_club_role(current_user, invitation.role, reach):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "No puedes revocar invitaciones de ese rol."
        )
    await invitation_service.revoke(db, invitation, actor=current_user, request=request)
    await db.commit()


@router.post(
    "/{club_id}/invitations/{invitation_id}/renew",
    response_model=InvitationCreated,
    status_code=status.HTTP_201_CREATED,
)
async def renew_invitation(
    club_id: uuid.UUID,
    invitation_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Bloque H §4: a new multi-use link with the same rules (role, uses, unit, ministry, length,
    within the 90-day maximum); the old one is revoked. Its token comes back ONCE."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    invitation = await _invitation_in_reach(db, club, reach, invitation_id)
    if not can_grant_club_role(current_user, invitation.role, reach):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "No puedes renovar invitaciones de ese rol."
        )
    brand = await site_context.email_brand_for_club(db, club.id)
    origin = brand.origin if brand else None
    renewed, token = await invitation_service.renew(
        db, invitation, club=club, actor=current_user, reach=reach, request=request
    )
    await db.commit()
    return InvitationCreated(
        invitation=(await _invitations_out(db, [renewed]))[0],
        token=token,
        url=invitation_service.join_url(token, origin),
        whatsapp_url=invitation_service.whatsapp_url(club.name, token, origin),
    )


# ----------------------------------------------------------------------------
# Control data of the club
# ----------------------------------------------------------------------------
@router.patch("/{club_id}/profile", response_model=ClubProfileOut)
async def update_club_profile(
    club_id: uuid.UUID,
    payload: ClubProfileUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Meeting day and time, contact, whether the club takes join requests and (Bloque H)
    the description and logo of its public page (`GET /clubs/{id}/profile`).
    A whitelist inside `metadata_json.profile`: it never touches the name, the
    location or the place of the club in the tree. An act of the whole club: 403
    `club_wide_only` for whoever reaches one ministry. The time zone is a column, and only
    the direction of the whole club sets it: 403 `club_direction_only` for its secretary."""
    club, _ = await _club_for_manager(db, current_user, club_id)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No hay nada que actualizar")
    if "logo_url" in changes:
        # 022: the logo is a column, and only the director or the association (or above)
        # changes it — the secretary edits the rest of the profile, never the logo.
        await club_logo.require_logo_rights(db, current_user, club)
    reach = await require_club_wide(db, current_user, club)
    if "time_zone" in changes and not can_set_time_zone(reach, current_user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, TIME_ZONE_FORBIDDEN)
    if "logo_url" in changes:
        club.logo_url = changes["logo_url"]
    if "time_zone" in changes:
        club.time_zone = changes["time_zone"]

    metadata = dict(club.metadata_json or {})
    profile = {**metadata.get("profile", {}), **changes}
    profile.pop("logo_url", None)
    profile.pop("time_zone", None)
    # Reassign a new dict: in-place JSONB mutations are not tracked.
    club.metadata_json = {**metadata, "profile": profile}
    club.updated_at = utcnow()
    record_audit(
        db,
        action="CLUB_PROFILE_UPDATE",
        entity_type="ORGANIZATION",
        entity_id=club.id,
        actor=current_user,
        details=f"Updated fields: {', '.join(sorted(changes))}",
        metadata={"fields": sorted(changes)},
        request=request,
    )
    await db.commit()
    ministries = await ministry_service.list_of(db, club)
    return ClubProfileOut(
        club_id=str(club.id),
        name=club.name,
        profile={**profile, "logo_url": club.logo_url, "time_zone": club.time_zone},
        ministry=ministries[0] if ministries else None,
        ministries=ministries,
        logo_url=club.logo_url,
    )


# ----------------------------------------------------------------------------
# Units (E5). A unit is a light table, not a node of the tree: the member keeps
# hanging from the club, which is what the whole RBAC reads.
# ----------------------------------------------------------------------------
@router.get("/{club_id}/units", response_model=list[UnitOut])
async def list_units(
    club_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Active units with their headcount, cap, age bracket, counselor and ministry: those
    within the caller's reach."""
    club = await membership_service.get_club(db, club_id)
    if not await can_view_roster(db, current_user, club):
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_ROSTER_DETAIL)
    units = await unit_service.active_units(
        db, club.id, reach=await reach_of(db, current_user, club)
    )
    counts = await unit_service.member_counts(db, club.id)
    ministries = await ministry_service.refs_by_id(db, [unit.ministry_id for unit in units])
    return [
        await unit_service.as_out(
            db, unit, members=counts.get(unit.id, 0), ministries=ministries
        )
        for unit in units
    ]


@router.post("/{club_id}/units", response_model=UnitOut, status_code=status.HTTP_201_CREATED)
async def create_unit(
    club_id: uuid.UUID,
    payload: UnitCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    club, reach = await _club_for_manager(db, current_user, club_id)
    unit = await unit_service.create(
        db,
        club=club,
        actor=current_user,
        name=payload.name,
        min_age=payload.min_age,
        max_age=payload.max_age,
        capacity=payload.capacity,
        ministry=await born_with(db, reach, club, payload.ministry),
        request=request,
    )
    await db.commit()
    return await unit_service.as_out(db, unit, members=0)


@router.patch("/{club_id}/units/{unit_id}", response_model=UnitOut)
async def update_unit(
    club_id: uuid.UUID,
    unit_id: uuid.UUID,
    payload: UnitUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The cap is hard, so it never drops below the people already inside. Which ministry a
    unit belongs to is decided by whoever reaches the whole club."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    changes = payload.model_dump(exclude_unset=True)
    if "ministry" in changes:
        await require_club_wide(db, current_user, club)
    # Locked, so nobody enters or takes charge of it while its ministry changes.
    unit = await unit_service.get_unit(db, club, unit_id, lock=True, reach=reach)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No hay nada que actualizar")
    if changes.get("ministry") is not None:
        changes["ministry"] = await join_rules.club_ministry(db, club, changes["ministry"])
    await unit_service.update(
        db, unit, club=club, actor=current_user, changes=changes, request=request
    )
    await db.commit()
    return await unit_service.as_out(db, unit)


@router.delete("/{club_id}/units/{unit_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive_unit(
    club_id: uuid.UUID,
    unit_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Archive, never delete: the year's history stays and the name is freed."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    unit = await unit_service.get_unit(db, club, unit_id, reach=reach)
    await unit_service.archive(db, unit, actor=current_user, request=request)
    await db.commit()


@router.put("/{club_id}/units/{unit_id}/counselor", response_model=UnitOut)
async def set_unit_counselor(
    club_id: uuid.UUID,
    unit_id: uuid.UUID,
    payload: CounselorAssign,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The director's act, not the secretary's: whoever leads a unit is alone
    with a group of minors (spec §5.7)."""
    club = await membership_service.get_club(db, club_id)
    if not await can_appoint_counselor(db, current_user, club):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Sólo la dirección del club nombra consejeros de unidad"
        )
    reach = await reach_of(db, current_user, club)
    unit = await unit_service.get_unit(db, club, unit_id, lock=True, reach=reach)
    membership = (
        await membership_service.get_membership_of_club(
            db, club, payload.membership_id, reach=reach
        )
        if payload.membership_id is not None
        else None
    )
    await unit_service.set_counselor(
        db, unit, membership=membership, actor=current_user, request=request
    )
    await db.commit()
    return await unit_service.as_out(db, unit)


@router.put("/{club_id}/members/{membership_id}/unit", response_model=MemberUnitOut)
async def set_member_unit(
    club_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: MemberUnitAssign,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Put a member in a unit, move them, or take them out (`unit_id: null`).
    The cap is hard; the age bracket only comes back as `age_warning`."""
    club, reach = await _club_for_manager(db, current_user, club_id)
    membership = await membership_service.get_membership_of_club(
        db, club, membership_id, reach=reach
    )
    result = await unit_service.assign_member(
        db,
        club=club,
        membership=membership,
        unit_id=payload.unit_id,
        actor=current_user,
        reach=reach,
        request=request,
    )
    await db.commit()
    return result
