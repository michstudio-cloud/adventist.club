"""What each unit works on in a meeting: a class, maybe one of its requirements and a note.

A reminder and a count, never an obligation: the members of a unit may follow other classes or
none. Who plans: the director and the secretary for any unit, a counselor for their own; staff
with a ministry, only its units. In a meeting with a ministry, only its classes and its units,
or units without one.
Everything here only *stages* its change on the caller's session (row and audit).
"""
import uuid
from collections import Counter

from fastapi import HTTPException, Request, status
from sqlalchemy import and_, delete, exists, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ClubMeeting,
    ClubMeetingUnitPlan,
    ClubMembership,
    ClubUnit,
    HonorEnrollment,
    Organization,
    Program,
    ProgramRequirement,
    RequirementProgress,
    User,
)
from app.people import is_minor_user
from app.schemas.secretaria import UnitPlanIn, UnitPlanOut
from app.security import utcnow
from app.services import attendance, club_classes, portfolio
from app.services import units as unit_service
from app.services.audit import record_audit

REQUIREMENT_NOT_IN_PROGRAM = "requirement_not_in_program"


async def _plannable_unit(
    db: AsyncSession,
    club: Organization,
    unit_id: uuid.UUID,
    actor: User,
    *,
    archived_too: bool = False,
) -> ClubUnit:
    """404 for a unit of another club or an archived one, and for one out of reach; 403 for a
    counselor of another unit. `archived_too` lets the director and the secretary reach an
    archived one."""
    units, reach = await attendance.recording_scope(db, actor, club)
    if units is None and archived_too:
        unit = await db.get(ClubUnit, unit_id)
        if unit is None or unit.club_id != club.id or not reach.covers(unit.ministry_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, unit_service.UNIT_NOT_FOUND)
        return unit
    unit = await unit_service.get_unit(db, club, unit_id, reach=reach)
    if units is not None and unit.id not in units:
        raise HTTPException(status.HTTP_403_FORBIDDEN, attendance.FORBIDDEN)
    return unit


def _require_fit(ministry_id: uuid.UUID | None, unit: ClubUnit, program: Program) -> None:
    """May a meeting of that ministry (None: of the whole club) plan this class for this unit?"""
    if ministry_id is None:
        return
    if not unit_service.takes(unit, ministry_id):
        raise HTTPException(status.HTTP_409_CONFLICT, unit_service.UNIT_MINISTRY_MISMATCH)
    if program.ministry_id != ministry_id:
        raise HTTPException(status.HTTP_409_CONFLICT, club_classes.PROGRAM_OTHER_MINISTRY)


async def require_plans_fit(
    db: AsyncSession, meeting: ClubMeeting, ministry_id: uuid.UUID | None
) -> None:
    """409, with the codes of `set_plan`, while a plan of the meeting does not fit the ministry
    it is about to take."""
    stmt = (
        select(ClubUnit, Program)
        .join(ClubMeetingUnitPlan, ClubMeetingUnitPlan.unit_id == ClubUnit.id)
        .join(Program, Program.id == ClubMeetingUnitPlan.program_id)
        .where(ClubMeetingUnitPlan.meeting_id == meeting.id)
        .order_by(ClubUnit.name, ClubUnit.id)
    )
    for unit, program in (await db.execute(stmt)).all():
        _require_fit(ministry_id, unit, program)


async def set_plan(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    unit_id: uuid.UUID,
    actor: User,
    sight: attendance.Sight,
    payload: UnitPlanIn,
    request: Request | None = None,
) -> UnitPlanOut:
    """Create or replace the plan of one unit, whatever the date of the meeting."""
    # So that the meeting does not change ministry between the checks and the plan.
    await attendance.lock_meeting(db, meeting, sight)
    unit = await _plannable_unit(db, club, unit_id, actor)
    program = await club_classes.club_program(db, payload.program_id)
    _require_fit(meeting.ministry_id, unit, program)
    if payload.requirement_id is not None:
        requirement = await db.get(ProgramRequirement, payload.requirement_id)
        if requirement is None or requirement.program_id != program.id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, REQUIREMENT_NOT_IN_PROGRAM)
    values = {"program_id": program.id, "requirement_id": payload.requirement_id,
              "note": payload.note, "updated_at": utcnow(), "updated_by": actor.id}
    await db.execute(
        pg_insert(ClubMeetingUnitPlan)
        .values(meeting_id=meeting.id, unit_id=unit.id, **values)
        .on_conflict_do_update(
            index_elements=[ClubMeetingUnitPlan.meeting_id, ClubMeetingUnitPlan.unit_id],
            set_=values,
        )
    )
    record_audit(
        db,
        action="MEETING_PLAN_SET",
        entity_type=attendance.MEETING,
        entity_id=meeting.id,
        actor=actor,
        metadata={"club_id": str(club.id), "unit_id": str(unit.id), "program_id": str(program.id),
                  "requirement_id": str(payload.requirement_id) if payload.requirement_id else None,
                  "note": payload.note},
        request=request,
    )
    reading = await attendance.reading_scope(db, actor, club)
    (plan,) = await plans_of(db, club, meeting, reading._replace(units=[unit.id]))
    return plan


async def clear_plan(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    unit_id: uuid.UUID,
    actor: User,
    request: Request | None = None,
) -> None:
    """Idempotent: without a plan there is nothing to remove, nor to audit. The plan of a unit
    archived since can still be removed by the director and the secretary."""
    unit = await _plannable_unit(db, club, unit_id, actor, archived_too=True)
    removed = await db.execute(
        delete(ClubMeetingUnitPlan).where(
            ClubMeetingUnitPlan.meeting_id == meeting.id, ClubMeetingUnitPlan.unit_id == unit.id
        )
    )
    if not removed.rowcount:
        return
    record_audit(
        db,
        action="MEETING_PLAN_CLEAR",
        entity_type=attendance.MEETING,
        entity_id=meeting.id,
        actor=actor,
        metadata={"club_id": str(club.id), "unit_id": str(unit.id)},
        request=request,
    )


async def plans_of(
    db: AsyncSession,
    club: Organization,
    meeting: ClubMeeting,
    reading: attendance.Reading,
) -> list[UnitPlanOut]:
    """The plans of the meeting for the units within `reading`, by unit name, each with the
    ACTIVE members of the unit and how many of them have the requirement signed. Somebody the
    reader does not see is in neither count. Two queries, whatever the number of units."""
    wanted = [
        ClubMeetingUnitPlan.meeting_id == meeting.id,
        reading.reach.where(ClubUnit.ministry_id),
    ]
    if reading.units is not None:
        wanted.append(ClubMeetingUnitPlan.unit_id.in_(reading.units))
    plans = (
        await db.execute(
            # Columns, not the ORM row: a plan written in this same session must be seen.
            select(
                ClubMeetingUnitPlan.unit_id,
                ClubMeetingUnitPlan.program_id,
                ClubMeetingUnitPlan.requirement_id,
                ClubMeetingUnitPlan.note,
                Program.name.label("program_name"),
                ProgramRequirement.label,
                ProgramRequirement.position,
            )
            .join(ClubUnit, ClubUnit.id == ClubMeetingUnitPlan.unit_id)
            .join(Program, Program.id == ClubMeetingUnitPlan.program_id)
            .outerjoin(
                ProgramRequirement, ProgramRequirement.id == ClubMeetingUnitPlan.requirement_id
            )
            .where(*wanted)
            .order_by(ClubUnit.name, ClubUnit.id)
        )
    ).all()
    if not plans:
        return []

    # Without a requirement in the plan nothing matches, so nobody has it signed.
    signed = exists().where(
        HonorEnrollment.user_id == ClubMembership.user_id,
        HonorEnrollment.program_id == ClubMeetingUnitPlan.program_id,
        HonorEnrollment.status != portfolio.WITHDRAWN,
        RequirementProgress.enrollment_id == HonorEnrollment.id,
        RequirementProgress.program_requirement_id == ClubMeetingUnitPlan.requirement_id,
        RequirementProgress.status == "COMPLETE",
    )
    # One row per member: who is a minor is decided as for the rows of the sheet.
    stmt = (
        select(ClubMeetingUnitPlan.unit_id, User, signed.label("signed"))
        .join(ClubUnit, ClubUnit.id == ClubMeetingUnitPlan.unit_id)
        .join(
            ClubMembership,
            and_(
                ClubMembership.unit_id == ClubMeetingUnitPlan.unit_id,
                ClubMembership.club_id == club.id,
                ClubMembership.status == "ACTIVE",
            ),
        )
        .join(User, User.id == ClubMembership.user_id)
        .where(*wanted)
    )
    members, done = Counter(), Counter()
    for unit_id, member, has_it in await db.execute(attendance.narrowed(stmt, reading)):
        if reading.hide_minors and is_minor_user(member):
            continue
        members[unit_id] += 1
        done[unit_id] += has_it

    out = []
    for plan in plans:
        out.append(
            UnitPlanOut(
                unit_id=str(plan.unit_id),
                program_id=str(plan.program_id),
                program_name=plan.program_name,
                requirement_id=str(plan.requirement_id) if plan.requirement_id else None,
                requirement_label=(
                    (plan.label or str(plan.position)) if plan.requirement_id else None
                ),
                note=plan.note,
                signed=done[plan.unit_id],
                members=members[plan.unit_id],
            )
        )
    return out
