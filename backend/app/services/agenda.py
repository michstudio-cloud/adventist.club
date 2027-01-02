"""The agenda of a person in one club (D4): the meetings they are called to, and the items of
their plans that are for them.

Everything goes by the person of the agenda, never by whoever asks: who may read it is for the
caller to settle first. It is read by members and guardians, so nothing of the staff's goes in:
neither the notes of a meeting, its list, its counts, its points, nor an item for another unit.
"""
import uuid
from collections.abc import Collection
from datetime import date, timedelta
from typing import NamedTuple

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ClubMeeting,
    ClubMeetingPlanItem,
    ClubMembership,
    ClubUnit,
    Honor,
    HonorEnrollment,
    Organization,
    Program,
    ProgramRequirement,
    ProgramRequirementText,
    RequirementProgress,
    User,
)
from app.rbac import PROFILE_STAFF_ROLES
from app.schemas.agenda import (
    AgendaClub,
    AgendaEntry,
    AgendaOut,
    AgendaPlanItem,
    AgendaRequirement,
)
from app.schemas.secretaria import PlanHonorRef, PlanRef
from app.services import attendance, club_time, meeting_plans, portfolio
from app.services import ministries as ministry_service
from app.services import units as unit_service
from app.services.locales import best_locale

DEFAULT_DAYS = 60
MAX_DAYS = 180


def window(today: date, starts_on: date | None, ends_on: date | None) -> tuple[date, date]:
    """The first and the last day to read. One further than `MAX_DAYS` is cut, not refused: the
    web counts from the day of the device, which may be ahead of the club's."""
    first = starts_on or today
    if ends_on is not None and ends_on < first:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, attendance.INVALID_RANGE)
    left = date.max - first  # the calendar ends there
    furthest = first + min(timedelta(days=MAX_DAYS), left)
    default = first + min(timedelta(days=DEFAULT_DAYS), left)
    return first, min(ends_on or default, furthest)


class _Part(NamedTuple):
    """What of a club is for one person."""

    sight: attendance.Sight
    # Theirs and those they lead: whose items they see.
    units: frozenset[uuid.UUID]


async def _part_of(db: AsyncSession, person: User, club: Organization) -> _Part | None:
    """What they see as a member, as the leader of units and as staff, all together. None: they
    have nothing to do with the club."""
    membership = (
        await db.execute(
            select(ClubMembership).where(
                ClubMembership.user_id == person.id,
                ClubMembership.club_id == club.id,
                ClubMembership.status == "ACTIVE",
            )
        )
    ).scalar_one_or_none()
    led = await unit_service.counselor_unit_ids(db, club.id, person.id)
    is_staff = (
        person.status == "ACTIVE"
        and person.organization_id == club.id
        and person.role in PROFILE_STAFF_ROLES
    )
    if membership is None and not led and not is_staff:
        return None

    ministries, units, everything = set(), set(led), False
    if membership is not None:
        ministries.add(membership.ministry_id)
        units.add(membership.unit_id)
    if led:
        stmt = select(ClubUnit.ministry_id).where(ClubUnit.id.in_(led))
        ministries.update((await db.execute(stmt)).scalars())
    if is_staff:
        sight = await attendance.meeting_sight(db, person, club)
        everything = sight.everything
        ministries |= sight.ministries
    # The meetings of the whole club are for everybody in it, also for the staff of one ministry.
    return _Part(
        attendance.Sight(everything, frozenset(ministries - {None}), club_wide=True),
        frozenset(units - {None}),
    )


async def _texts(
    db: AsyncSession, requirement_ids: Collection[uuid.UUID], locale: str | None
) -> dict[uuid.UUID, str]:
    """What each requirement asks, in the best language for `locale` it is written in."""
    if not requirement_ids:
        return {}
    stmt = select(
        ProgramRequirementText.requirement_id,
        ProgramRequirementText.locale,
        ProgramRequirementText.description,
    ).where(ProgramRequirementText.requirement_id.in_(requirement_ids))
    stored: dict[uuid.UUID, dict[str, str]] = {}
    for requirement_id, language, description in await db.execute(stmt):
        stored.setdefault(requirement_id, {})[language] = description
    return {id_: texts[best_locale(list(texts), locale)] for id_, texts in stored.items()}


async def _cards(
    db: AsyncSession,
    person: User,
    program_ids: Collection[uuid.UUID],
    requirement_ids: Collection[uuid.UUID],
) -> tuple[dict[uuid.UUID, uuid.UUID], set[uuid.UUID]]:
    """The live card of the person in each of those classes, by class, and which of those
    requirements they have complete in them."""
    if not program_ids:
        return {}, set()
    stmt = (
        select(
            HonorEnrollment.id, HonorEnrollment.program_id, RequirementProgress.program_requirement_id
        )
        .outerjoin(
            RequirementProgress,
            and_(
                RequirementProgress.enrollment_id == HonorEnrollment.id,
                RequirementProgress.program_requirement_id.in_(requirement_ids),
                RequirementProgress.status == portfolio.COMPLETE,
            ),
        )
        .where(
            HonorEnrollment.user_id == person.id,
            HonorEnrollment.program_id.in_(program_ids),
            HonorEnrollment.status != portfolio.WITHDRAWN,
        )
    )
    cards, complete = {}, set()
    for card_id, program_id, requirement_id in await db.execute(stmt):
        cards[program_id] = card_id
        if requirement_id is not None:
            complete.add(requirement_id)
    return cards, complete


async def _plans(
    db: AsyncSession,
    person: User,
    meeting_ids: Collection[uuid.UUID],
    units: frozenset[uuid.UUID],
    locale: str | None,
) -> dict[uuid.UUID, list[AgendaPlanItem]]:
    """By meeting, its items for everybody and for `units`, in order."""
    stmt = (
        select(ClubMeetingPlanItem, ClubUnit, Program, ProgramRequirement, Honor)
        .outerjoin(ClubUnit, ClubUnit.id == ClubMeetingPlanItem.unit_id)
        .outerjoin(Program, Program.id == ClubMeetingPlanItem.program_id)
        .outerjoin(ProgramRequirement, ProgramRequirement.id == ClubMeetingPlanItem.requirement_id)
        .outerjoin(Honor, Honor.id == ClubMeetingPlanItem.honor_id)
        .where(
            ClubMeetingPlanItem.meeting_id.in_(meeting_ids),
            or_(ClubMeetingPlanItem.unit_id.is_(None), ClubMeetingPlanItem.unit_id.in_(units)),
        )
        .order_by(*meeting_plans._ORDER)
    )
    rows = (await db.execute(stmt)).all()
    requirement_ids = {row[0].requirement_id for row in rows} - {None}
    texts = await _texts(db, requirement_ids, locale)
    cards, complete = await _cards(
        db, person, {row[0].program_id for row in rows} - {None}, requirement_ids
    )

    plans: dict[uuid.UUID, list[AgendaPlanItem]] = {}
    for item, unit, program, requirement, honor in rows:
        card_id = cards.get(item.program_id)
        plans.setdefault(item.meeting_id, []).append(
            AgendaPlanItem(
                id=str(item.id),
                kind=item.kind,
                scope="all" if item.unit_id is None else "unit",
                unit=unit_service.unit_ref(unit),
                program=PlanRef(id=str(program.id), name=program.name) if program else None,
                requirement=(
                    AgendaRequirement(
                        id=str(requirement.id),
                        label=requirement.label or str(requirement.position),
                        text=texts.get(requirement.id, ""),
                    )
                    if requirement
                    else None
                ),
                honor=(
                    PlanHonorRef(
                        id=str(honor.id), slug=honor.slug, name=honor.name, image_url=honor.image_url
                    )
                    if honor
                    else None
                ),
                note=item.note,
                enrollment_id=str(card_id) if card_id else None,
                done=item.requirement_id in complete,
            )
        )
    return plans


async def entries_for(
    db: AsyncSession,
    person: User,
    club: Organization,
    starts_on: date,
    ends_on: date,
    *,
    locale: str | None = None,
) -> list[AgendaEntry]:
    """The meetings of the club for `person` that touch those days, the cancelled ones too. It
    does not ask who reads it. The same queries whatever the number of meetings."""
    part = await _part_of(db, person, club)
    if part is None:
        return []
    stmt = (
        select(ClubMeeting)
        .where(
            ClubMeeting.club_id == club.id,
            part.sight.where(),
            ClubMeeting.held_on <= ends_on,
            func.coalesce(ClubMeeting.ends_on, ClubMeeting.held_on) >= starts_on,
        )
        .order_by(
            ClubMeeting.held_on,
            ClubMeeting.starts_at.asc().nulls_first(),
            ClubMeeting.created_at,
            ClubMeeting.id,
        )
    )
    meetings = (await db.execute(stmt)).scalars().all()
    if not meetings:
        return []
    refs = await ministry_service.refs_by_id(db, [meeting.ministry_id for meeting in meetings])
    plans = await _plans(db, person, [meeting.id for meeting in meetings], part.units, locale)
    return [
        AgendaEntry(
            id=str(meeting.id),
            held_on=meeting.held_on,
            ends_on=meeting.ends_on,
            starts_at=attendance._clock_text(meeting.starts_at),
            ends_at=attendance._clock_text(meeting.ends_at),
            kind=meeting.kind,
            title=meeting.title,
            place=meeting.place,
            bring=meeting.bring,
            programme=meeting.programme,
            ministry=refs.get(meeting.ministry_id),
            cancelled=meeting.cancelled_at is not None,
            cancel_reason=meeting.cancel_reason,
            updated_at=meeting.updated_at,
            plan=plans.get(meeting.id, []),
        )
        for meeting in meetings
    ]


async def person_agenda(
    db: AsyncSession,
    person: User,
    club: Organization,
    *,
    starts_on: date | None,
    ends_on: date | None,
    locale: str | None,
) -> AgendaOut:
    """The caller decides who may read it."""
    first, last = window(club_time.today_in(club.time_zone), starts_on, ends_on)
    return AgendaOut(
        club=AgendaClub(id=str(club.id), name=club.name, time_zone=club.time_zone),
        entries=await entries_for(db, person, club, first, last, locale=locale),
    )
