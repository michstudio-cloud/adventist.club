"""What each unit works on in a meeting: a class, maybe one of its requirements and a note.

A reminder and a count, never an obligation: the members of a unit may follow other classes or
none. Who plans: the director and the secretary for any unit, a counselor for their own.
Everything here only *stages* its change on the caller's session (row and audit).
"""
import uuid

from fastapi import HTTPException, Request, status
from sqlalchemy import and_, delete, exists, func, select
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
from app.schemas.secretaria import UnitPlanIn, UnitPlanOut
from app.security import utcnow
from app.services import attendance, club_classes, portfolio
from app.services import units as unit_service
from app.services.audit import record_audit

REQUIREMENT_NOT_IN_PROGRAM = "requirement_not_in_program"


async def _plannable_unit(
    db: AsyncSession, club: Organization, unit_id: uuid.UUID, actor: User
) -> ClubUnit:
    """404 for a unit of another club; 403 for a counselor of another unit."""
    scope = await attendance.recording_scope(db, actor, club)
    unit = await unit_service.get_unit(db, club, unit_id)
    if scope is not None and unit.id not in scope:
        raise HTTPException(status.HTTP_403_FORBIDDEN, attendance.FORBIDDEN)
    return unit


async def set_plan(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    unit_id: uuid.UUID,
    actor: User,
    payload: UnitPlanIn,
    request: Request | None = None,
) -> UnitPlanOut:
    """Create or replace the plan of one unit, whatever the date of the meeting."""
    unit = await _plannable_unit(db, club, unit_id, actor)
    program = await club_classes.club_program(db, payload.program_id)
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
    return next(p for p in await plans_of(db, club, meeting) if p.unit_id == str(unit.id))


async def clear_plan(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    unit_id: uuid.UUID,
    actor: User,
    request: Request | None = None,
) -> None:
    """Idempotent: without a plan there is nothing to remove, nor to audit."""
    unit = await _plannable_unit(db, club, unit_id, actor)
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
    db: AsyncSession, club: Organization, meeting: ClubMeeting
) -> list[UnitPlanOut]:
    """The plans of the meeting, by unit name, each with the ACTIVE members of the unit and how
    many of them have the requirement signed. Two queries, whatever the number of units."""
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
            .where(ClubMeetingUnitPlan.meeting_id == meeting.id)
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
    stmt = (
        select(ClubMeetingUnitPlan.unit_id, func.count(), func.count().filter(signed))
        .join(
            ClubMembership,
            and_(
                ClubMembership.unit_id == ClubMeetingUnitPlan.unit_id,
                ClubMembership.club_id == club.id,
                ClubMembership.status == "ACTIVE",
            ),
        )
        .where(ClubMeetingUnitPlan.meeting_id == meeting.id)
        .group_by(ClubMeetingUnitPlan.unit_id)
    )
    counted = {unit_id: (members, done) for unit_id, members, done in await db.execute(stmt)}

    out = []
    for plan in plans:
        members, done = counted.get(plan.unit_id, (0, 0))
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
                signed=done,
                members=members,
            )
        )
    return out
