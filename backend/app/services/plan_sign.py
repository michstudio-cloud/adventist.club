"""Who an item of the plan of a meeting is for, who of them can have it signed now, and signing
it to those present.

Only a class item with a requirement is signable; an honor and a note are only announced. The
unit that counts is the one of today, not the one of the day the plan was written. The signature
itself is the bulk sign of a class (`club_classes.sign_cells`).
"""
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from fastapi import HTTPException, Request, status
from sqlalchemy import and_, select
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ClubAttendance,
    ClubMeeting,
    ClubMeetingPlanItem,
    ClubMembership,
    ClubUnit,
    HonorEnrollment,
    Organization,
    RequirementProgress,
    User,
)
from app.people import is_minor_user
from app.rbac import can_bulk_sign, led_unit_ids
from app.reach import with_people
from app.schemas.agenda import (
    PlanCandidate,
    PlanCandidates,
    PlanSignIn,
    PlanSignOut,
    PlanSkipped,
)
from app.services import attendance, club_classes, curriculum, portfolio
from app.services import units as unit_service
from app.services.meeting_sheet import ATTENDED

READY, DONE, NOT_ALLOWED = "ready", "done", "not_allowed"
NOT_FOUND = "not_found"
MEETING_NOT_YET = "meeting_not_yet"
PLAN_ITEM_NOT_SIGNABLE = "plan_item_not_signable"
PLAN_ITEM_NOT_FOUND = "Punto del plan no encontrado en esta reunión"


@dataclass(frozen=True)
class Candidate:
    """One member an item is for."""

    membership: ClubMembership
    member: User
    unit: ClubUnit | None
    # Their row on the list of the meeting; None without one.
    attendance: str | None
    # Their live card of the class of the item.
    enrollment: HonorEnrollment | None
    state: str
    # Why it is not signed to them; None when `ready`.
    reason: str | None


def is_signable(item: ClubMeetingPlanItem) -> bool:
    return item.kind == "CLASS" and item.requirement_id is not None


def candidate_state(
    *,
    enrolled: bool,
    complete: bool,
    present: bool,
    own: bool,
    frozen: bool,
    hours_only: bool,
    may_sign: bool,
) -> tuple[str, str | None]:
    """-> (state, reason): the first condition that holds."""
    if not enrolled:
        return "not_enrolled", "not_enrolled"
    if complete:
        return DONE, "already_complete"
    if not present:
        return "not_present", "not_present"
    if own:
        return NOT_ALLOWED, "own_enrollment"
    if frozen:
        return NOT_ALLOWED, "closed"
    if hours_only:
        return NOT_ALLOWED, "hours_only"
    if not may_sign:
        return NOT_ALLOWED, "not_allowed"
    return READY, None


async def _listed(
    db: AsyncSession, club: Organization, meeting: ClubMeeting, reading: attendance.Reading
) -> list[tuple[ClubMembership, User, ClubUnit | None, str | None]]:
    """The ACTIVE members on the list of the meeting within `reading`, by name, with their unit
    of today and the status of their row."""
    stmt = (
        select(ClubMembership, User, ClubUnit, ClubAttendance.status)
        .join(User, User.id == ClubMembership.user_id)
        .outerjoin(ClubUnit, ClubUnit.id == ClubMembership.unit_id)
        .outerjoin(
            ClubAttendance,
            and_(
                ClubAttendance.membership_id == ClubMembership.id,
                ClubAttendance.meeting_id == meeting.id,
            ),
        )
        .where(ClubMembership.club_id == club.id, ClubMembership.status == "ACTIVE")
        .order_by(User.name, User.id)
    )
    return [
        (membership, member, unit, status)
        for membership, member, unit, status in await db.execute(
            attendance.narrowed(stmt, reading)
        )
        if attendance.on_list(meeting, membership)
        and not (reading.hide_minors and is_minor_user(member))
    ]


async def roll(
    db: AsyncSession,
    actor: User,
    club: Organization,
    meeting: ClubMeeting,
    items: Sequence[ClubMeetingPlanItem],
    reading: attendance.Reading,
) -> dict[uuid.UUID, list[Candidate]]:
    """By item, the members it is for whom `actor` reads (`reading`), by name, each with their
    state. Only the signable items are in it. The same queries whatever the number of items and
    members."""
    items = [item for item in items if is_signable(item)]
    if not items:
        return {}
    listed = await _listed(db, club, meeting, reading)
    led = await led_unit_ids(db, actor, club)
    reach = await with_people(db, reading.reach, [member for _, member, _, _ in listed])

    cards: dict[tuple[uuid.UUID, uuid.UUID], HonorEnrollment] = {}
    # Columns, not the ORM row: what is signed in this same session must be seen.
    cells: dict[tuple[uuid.UUID, uuid.UUID], tuple[str, str]] = {}
    stmt = (
        select(
            HonorEnrollment,
            RequirementProgress.program_requirement_id,
            RequirementProgress.status,
            RequirementProgress.kind,
        )
        .outerjoin(
            RequirementProgress,
            and_(
                RequirementProgress.enrollment_id == HonorEnrollment.id,
                RequirementProgress.program_requirement_id.in_(
                    {item.requirement_id for item in items}
                ),
            ),
        )
        .where(
            HonorEnrollment.program_id.in_({item.program_id for item in items}),
            HonorEnrollment.user_id.in_([member.id for _, member, _, _ in listed]),
            HonorEnrollment.status != portfolio.WITHDRAWN,
        )
    )
    for card, requirement_id, status, kind in await db.execute(stmt):
        cards[card.user_id, card.program_id] = card
        if requirement_id is not None:
            cells[card.id, requirement_id] = (status, kind)
    people = {member.id: (member, membership.unit_id) for membership, member, _, _ in listed}
    may_sign = {
        card.id: await can_bulk_sign(db, actor, card, *people[user_id], led, reach=reach)
        for (user_id, _), card in cards.items()
    }

    def candidate(item, membership, member, unit, status) -> Candidate:
        card = cards.get((member.id, item.program_id))
        cell_status, cell_kind = (
            cells.get((card.id, item.requirement_id), (None, None)) if card else (None, None)
        )
        state, reason = candidate_state(
            enrolled=card is not None,
            complete=cell_status == portfolio.COMPLETE,
            present=status in ATTENDED,
            own=member.id == actor.id,
            frozen=card is not None and card.status in portfolio.FROZEN,
            hours_only=cell_kind == curriculum.HOURS,
            may_sign=card is not None and may_sign[card.id],
        )
        if state == READY and cell_status is None:
            # A card opened before the class had this requirement: as in the bulk sign.
            state, reason = NOT_ALLOWED, NOT_FOUND
        return Candidate(membership, member, unit, status, card, state, reason)

    return {
        item.id: [
            candidate(item, *row)
            for row in listed
            if item.unit_id is None or row[0].unit_id == item.unit_id
        ]
        for item in items
    }


def _require_signable(item: ClubMeetingPlanItem) -> None:
    if not is_signable(item):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, PLAN_ITEM_NOT_SIGNABLE)


async def _candidates(
    db: AsyncSession,
    actor: User,
    club: Organization,
    meeting: ClubMeeting,
    item: ClubMeetingPlanItem,
) -> list[Candidate]:
    reading = await attendance.reading_scope(db, actor, club)
    return (await roll(db, actor, club, meeting, [item], reading))[item.id]


async def candidates(
    db: AsyncSession,
    actor: User,
    club: Organization,
    meeting: ClubMeeting,
    item: ClubMeetingPlanItem,
) -> PlanCandidates:
    """Whom the item is for, of those `actor` reads. Whatever the date of the meeting."""
    _require_signable(item)
    return PlanCandidates(
        members=[
            PlanCandidate(
                membership_id=str(candidate.membership.id),
                name=candidate.member.name,
                unit=unit_service.unit_ref(candidate.unit),
                attendance=candidate.attendance,
                state=candidate.state,
            )
            for candidate in await _candidates(db, actor, club, meeting, item)
        ]
    )


async def sign_present(
    db: AsyncSession,
    actor: User,
    club: Organization,
    meeting: ClubMeeting,
    item: ClubMeetingPlanItem,
    sight: attendance.Sight,
    payload: PlanSignIn,
    request: Request | None,
) -> tuple[PlanSignOut, dict[uuid.UUID, int]]:
    """Sign the requirement of the item to those who are `ready`, or to those of them who were
    chosen; anybody else is skipped with the reason, never an error.
    -> (the answer, how many were signed by enrollment). Only staged: the caller commits."""
    _require_signable(item)
    # A list being saved finishes first, and no other starts until this is over.
    await attendance.lock_meeting(db, meeting, sight)
    attendance.require_active(meeting)
    if attendance.is_future(meeting):
        raise HTTPException(status.HTTP_409_CONFLICT, MEETING_NOT_YET)
    try:
        await db.refresh(item)
    except InvalidRequestError:  # somebody removed it meanwhile
        raise HTTPException(status.HTTP_404_NOT_FOUND, PLAN_ITEM_NOT_FOUND)
    _require_signable(item)

    chosen = await _candidates(db, actor, club, meeting, item)
    strangers: list[uuid.UUID] = []
    if payload.membership_ids is not None:
        listed = {candidate.membership.id for candidate in chosen}
        strangers = [id_ for id_ in payload.membership_ids if id_ not in listed]
        wanted = set(payload.membership_ids)
        chosen = [candidate for candidate in chosen if candidate.membership.id in wanted]

    ready = [candidate.enrollment.id for candidate in chosen if candidate.state == READY]
    # What the signature itself skips: something changed since the candidates were read.
    late: dict[uuid.UUID, str] = {}
    if ready:
        result = await club_classes.sign_cells(
            db, actor, club, await club_classes.club_program(db, item.program_id),
            [(enrollment_id, item.requirement_id) for enrollment_id in ready],
            note=payload.note, request=request,
            audit={"meeting_id": str(meeting.id), "plan_item_id": str(item.id)},
        )
        late = {uuid.UUID(cell.enrollment_id): cell.reason for cell in result.skipped}
    signed = {enrollment_id: 1 for enrollment_id in ready if enrollment_id not in late}

    skipped = []
    for candidate in chosen:
        reason = candidate.reason
        if candidate.state == READY:
            reason = late.get(candidate.enrollment.id)
        if reason is not None:
            skipped.append(PlanSkipped(membership_id=str(candidate.membership.id), reason=reason))
    skipped += [PlanSkipped(membership_id=str(id_), reason=NOT_FOUND) for id_ in strangers]
    return PlanSignOut(signed=len(signed), skipped=skipped), signed
