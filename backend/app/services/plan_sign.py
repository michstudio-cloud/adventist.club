"""Who an item of the plan of a meeting is for, and who of them can have it signed now.

Only a class item with a requirement is signable; an honor and a note are only announced. The
unit that counts is the one of today, not the one of the day the plan was written.
"""
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import and_, select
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
from app.services import attendance, curriculum, portfolio
from app.services.meeting_sheet import ATTENDED

READY, DONE, NOT_ALLOWED = "ready", "done", "not_allowed"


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
            state, reason = NOT_ALLOWED, "not_found"
        return Candidate(membership, member, unit, status, card, state, reason)

    return {
        item.id: [
            candidate(item, *row)
            for row in listed
            if item.unit_id is None or row[0].unit_id == item.unit_id
        ]
        for item in items
    }
