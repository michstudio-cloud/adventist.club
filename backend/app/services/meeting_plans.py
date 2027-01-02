"""The plan of a meeting: its items, each for everybody on its list or for one unit. A class (maybe
one of its requirements), an honor or a note.

A reminder and a count, never an obligation: the members of a unit may follow other classes or
none. Who plans: the director and the secretary for everybody and for any unit, a counselor for
their own; staff with a ministry, only its units. In a meeting with a ministry, only its classes,
its honors or those without one, and its units or those without one.

`set_plan`, `clear_plan` and `plans_of` are what the previous app knows, one class per unit: the
first class item of each.
Everything here only *stages* its change on the caller's session (rows and audit).
"""
import uuid
from collections import Counter

from fastapi import HTTPException, Request, status
from sqlalchemy import and_, exists, or_, select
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
    RequirementProgress,
    User,
)
from app.people import is_minor_user
from app.rbac import led_unit_ids, may_sign_in_club
from app.schemas.agenda import PlanItemIn
from app.schemas.secretaria import (
    PlanHonorRef,
    PlanItemOut,
    PlanRef,
    PlanRequirementRef,
    UnitPlanIn,
    UnitPlanOut,
)
from app.security import utcnow
from app.services import attendance, club_classes, plan_sign, portfolio
from app.services import units as unit_service
from app.services.audit import record_audit

CLASS, HONOR, NOTE = "CLASS", "HONOR", "NOTE"
MAX_ITEMS = 30
REQUIREMENT_NOT_IN_PROGRAM = "requirement_not_in_program"
PLAN_FULL = "plan_full"
PLAN_ITEM_SHAPE = "plan_item_shape"
HONOR_NOT_AVAILABLE = "honor_not_available"

# What an item says, without its place. And the fields that only one kind has.
_FIELDS = ("unit_id", "kind", "program_id", "requirement_id", "honor_id", "note")
_OWN_FIELDS = {CLASS: ("program_id", "requirement_id"), HONOR: ("honor_id",), NOTE: ()}
# The items copied by 042_agenda.sql are all at 0: the rest of the key settles them.
_ORDER = (ClubMeetingPlanItem.position, ClubMeetingPlanItem.created_at, ClubMeetingPlanItem.id)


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


async def _require_writer(
    db: AsyncSession,
    club: Organization,
    unit_id: uuid.UUID | None,
    actor: User,
    *,
    archived_too: bool = False,
) -> ClubUnit | None:
    """The unit an item is for (None: for everybody), when `actor` may write items for it."""
    if unit_id is not None:
        return await _plannable_unit(db, club, unit_id, actor, archived_too=archived_too)
    if (await attendance.recording_scope(db, actor, club)).units is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, attendance.FORBIDDEN)
    return None


def _require_fit(
    ministry_id: uuid.UUID | None,
    unit: ClubUnit | None,
    program: Program | None,
    honor: Honor | None,
) -> None:
    """May a meeting of that ministry (None: of the whole club) have this item? `unit`, `program`
    and `honor`: what the item names."""
    if ministry_id is None:
        return
    if unit is not None and not unit_service.takes(unit, ministry_id):
        raise HTTPException(status.HTTP_409_CONFLICT, unit_service.UNIT_MINISTRY_MISMATCH)
    if (program is not None and program.ministry_id != ministry_id) or (
        honor is not None and honor.ministry_id not in (None, ministry_id)
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, club_classes.PROGRAM_OTHER_MINISTRY)


async def require_plans_fit(
    db: AsyncSession, meeting: ClubMeeting, ministry_id: uuid.UUID | None
) -> None:
    """409, with the codes of `create_item`, while an item of the meeting does not fit the
    ministry it is about to take."""
    stmt = (
        select(ClubUnit, Program, Honor)
        .select_from(ClubMeetingPlanItem)
        .outerjoin(ClubUnit, ClubUnit.id == ClubMeetingPlanItem.unit_id)
        .outerjoin(Program, Program.id == ClubMeetingPlanItem.program_id)
        .outerjoin(Honor, Honor.id == ClubMeetingPlanItem.honor_id)
        .where(ClubMeetingPlanItem.meeting_id == meeting.id)
        .order_by(ClubUnit.name, ClubUnit.id, *_ORDER)
    )
    for unit, program, honor in (await db.execute(stmt)).all():
        _require_fit(ministry_id, unit, program, honor)


def _well_shaped(values: dict) -> bool:
    """`club_meeting_plan_items_shape_ck`, asked before the database does."""
    program, requirement, honor, note = (
        values[key] is not None for key in ("program_id", "requirement_id", "honor_id", "note")
    )
    if values["kind"] == CLASS:
        return program and not honor
    if values["kind"] == HONOR:
        return honor and not program and not requirement
    return note and not (program or requirement or honor)


async def _require_valid(
    db: AsyncSession, club: Organization, meeting: ClubMeeting, actor: User, values: dict
) -> None:
    """May `actor` leave in this meeting an item that says `values` (`_FIELDS`)? The caller holds
    the lock of the meeting, so that it does not change ministry meanwhile."""
    unit = await _require_writer(db, club, values["unit_id"], actor)
    if not _well_shaped(values):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, PLAN_ITEM_SHAPE)
    program = honor = None
    if values["program_id"] is not None:
        program = await club_classes.club_program(db, values["program_id"])
    if values["honor_id"] is not None:
        honor = await db.get(Honor, values["honor_id"])
        if honor is None or honor.status != portfolio.PUBLISHED or not honor.active:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, HONOR_NOT_AVAILABLE)
    _require_fit(meeting.ministry_id, unit, program, honor)
    if values["requirement_id"] is not None:
        requirement = await db.get(ProgramRequirement, values["requirement_id"])
        if requirement is None or requirement.program_id != program.id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, REQUIREMENT_NOT_IN_PROGRAM)


async def _in_order(db: AsyncSession, meeting: ClubMeeting) -> list[ClubMeetingPlanItem]:
    """The items of the meeting as they are now, also those loaded before its lock."""
    stmt = (
        select(ClubMeetingPlanItem)
        .where(ClubMeetingPlanItem.meeting_id == meeting.id)
        .order_by(*_ORDER)
        .execution_options(populate_existing=True)
    )
    return list((await db.execute(stmt)).scalars())


def _line_up(
    others: list[ClubMeetingPlanItem],
    item: ClubMeetingPlanItem | None = None,
    place: int | None = None,
) -> None:
    """Number the items of a meeting from 1, with `item` at `place` among the `others` (None, or
    one beyond them: the last)."""
    line = list(others)
    if item is not None:
        line.insert(len(line) if place is None else place - 1, item)
    for position, row in enumerate(line, start=1):
        row.position = position


async def _written(
    db: AsyncSession,
    action: str,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    metadata: dict,
    request: Request | None,
) -> None:
    """After every change of the plan: write it, leave its trail and tell the agenda."""
    await db.flush()
    record_audit(
        db,
        action=action,
        entity_type=attendance.MEETING,
        entity_id=meeting.id,
        actor=actor,
        metadata={"club_id": str(club.id), **metadata},
        request=request,
    )
    attendance.touch_meeting(db, meeting)


def _trail(item: ClubMeetingPlanItem, *fields: str) -> dict:
    """What the audit says of an item."""
    ids = {key: getattr(item, key) for key in ("unit_id", *fields)}
    return {"item_id": str(item.id), "kind": item.kind,
            **{key: str(id_) if id_ else None for key, id_ in ids.items()}}


async def _save(
    db: AsyncSession,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    item: ClubMeetingPlanItem,
    values: dict,
    request: Request | None,
) -> None:
    for key in _FIELDS:
        setattr(item, key, values[key])
    item.updated_at, item.updated_by = utcnow(), actor.id
    metadata = {**_trail(item, "program_id", "requirement_id", "honor_id"), "note": item.note}
    await _written(db, "MEETING_PLAN_SET", club, meeting, actor, metadata, request)


async def _add(
    db: AsyncSession,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    items: list[ClubMeetingPlanItem],
    values: dict,
    place: int | None,
    request: Request | None,
) -> ClubMeetingPlanItem:
    """A new item, at `place` among the `items` the meeting has."""
    if len(items) >= MAX_ITEMS:
        raise HTTPException(status.HTTP_409_CONFLICT, PLAN_FULL)
    item = ClubMeetingPlanItem(id=uuid.uuid4(), meeting_id=meeting.id, created_at=utcnow())
    _line_up(items, item, place)
    db.add(item)
    await _save(db, club, meeting, actor, item, values, request)
    return item


async def _remove(
    db: AsyncSession,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    items: list[ClubMeetingPlanItem],
    item: ClubMeetingPlanItem,
    request: Request | None,
) -> None:
    """Take `item` out of the `items` the meeting has, and close its gap."""
    await db.delete(item)
    _line_up([row for row in items if row is not item])
    await _written(db, "MEETING_PLAN_CLEAR", club, meeting, actor, _trail(item), request)


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, plan_sign.PLAN_ITEM_NOT_FOUND)


async def get_item(
    db: AsyncSession, meeting: ClubMeeting, item_id: uuid.UUID
) -> ClubMeetingPlanItem:
    item = await db.get(ClubMeetingPlanItem, item_id)
    if item is None or item.meeting_id != meeting.id:
        raise _not_found()
    return item


async def create_item(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    sight: attendance.Sight,
    payload: PlanItemIn,
    request: Request | None = None,
) -> ClubMeetingPlanItem:
    """Whatever the date of the meeting."""
    await attendance.lock_meeting(db, meeting, sight)
    values = payload.model_dump(include=set(_FIELDS))
    await _require_valid(db, club, meeting, actor, values)
    items = await _in_order(db, meeting)
    return await _add(db, club, meeting, actor, items, values, payload.position, request)


async def update_item(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    item: ClubMeetingPlanItem,
    actor: User,
    sight: attendance.Sight,
    changes: dict,
    request: Request | None = None,
) -> ClubMeetingPlanItem:
    """`changes`: fields of `PlanItemUpdate`. The item that results is asked what a new one is,
    and `actor` must write both for whom it was and for whom it will be. Another `kind` empties
    what only the previous one had, unless it comes. Moving it alone asks nothing of what it
    says: an honor withdrawn or a unit archived since does not pin it to its place."""
    await attendance.lock_meeting(db, meeting, sight)
    items = await _in_order(db, meeting)
    if item not in items:
        raise _not_found()  # somebody removed it meanwhile
    await _require_writer(db, club, item.unit_id, actor, archived_too=True)
    values = {key: getattr(item, key) for key in _FIELDS}
    if changes.get("kind", item.kind) != item.kind:
        values |= dict.fromkeys(_OWN_FIELDS[item.kind])
    values |= {key: changes[key] for key in _FIELDS if key in changes}
    if changes.keys() != {"position"}:
        await _require_valid(db, club, meeting, actor, values)
    if "position" in changes:
        _line_up([row for row in items if row is not item], item, changes["position"])
    await _save(db, club, meeting, actor, item, values, request)
    return item


async def delete_item(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    item: ClubMeetingPlanItem,
    actor: User,
    sight: attendance.Sight,
    request: Request | None = None,
) -> None:
    """The item of a unit archived since can still be removed by the director and the
    secretary."""
    await attendance.lock_meeting(db, meeting, sight)
    items = await _in_order(db, meeting)
    if item not in items:
        raise _not_found()
    await _require_writer(db, club, item.unit_id, actor, archived_too=True)
    await _remove(db, club, meeting, actor, items, item, request)


async def items_of(
    db: AsyncSession,
    actor: User,
    club: Organization,
    meeting: ClubMeeting,
    reading: attendance.Reading,
    *,
    only: uuid.UUID | None = None,
) -> list[PlanItemOut]:
    """The items of the meeting for everybody and for the units within `reading`, in order, as
    `actor` sees them. The same queries whatever the number. `only`: just that one."""
    for_units = reading.reach.where(ClubUnit.ministry_id)
    if reading.units is not None:
        for_units = and_(for_units, ClubMeetingPlanItem.unit_id.in_(reading.units))
    stmt = (
        select(ClubMeetingPlanItem, ClubUnit, Program, ProgramRequirement, Honor)
        .outerjoin(ClubUnit, ClubUnit.id == ClubMeetingPlanItem.unit_id)
        .outerjoin(Program, Program.id == ClubMeetingPlanItem.program_id)
        .outerjoin(ProgramRequirement, ProgramRequirement.id == ClubMeetingPlanItem.requirement_id)
        .outerjoin(Honor, Honor.id == ClubMeetingPlanItem.honor_id)
        .where(
            ClubMeetingPlanItem.meeting_id == meeting.id,
            or_(ClubMeetingPlanItem.unit_id.is_(None), for_units),
        )
        .order_by(*_ORDER)
    )
    if only is not None:
        stmt = stmt.where(ClubMeetingPlanItem.id == only)
    rows = (await db.execute(stmt)).all()
    if not rows:
        return []

    rolls = await plan_sign.roll(db, actor, club, meeting, [row[0] for row in rows], reading)
    recording = await attendance._recording(db, actor, club)
    signs = (
        meeting.cancelled_at is None
        and not attendance.is_future(meeting)
        and may_sign_in_club(actor, club, await led_unit_ids(db, actor, club))
    )

    def writes(unit: ClubUnit | None) -> bool:
        """`_require_writer`, without a query."""
        if recording is None:
            return False
        if unit is None:
            return recording.units is None
        return recording.reach.covers(unit.ministry_id) and (
            recording.units is None or unit.id in recording.units
        )

    out = []
    for item, unit, program, requirement, honor in rows:
        states = Counter(candidate.state for candidate in rolls.get(item.id, ()))
        out.append(
            PlanItemOut(
                id=str(item.id),
                kind=item.kind,
                unit=unit_service.unit_ref(unit),
                program=PlanRef(id=str(program.id), name=program.name) if program else None,
                requirement=(
                    PlanRequirementRef(
                        id=str(requirement.id),
                        label=requirement.label or str(requirement.position),
                    )
                    if requirement
                    else None
                ),
                honor=(
                    PlanHonorRef(
                        id=str(honor.id), slug=honor.slug, name=honor.name,
                        image_url=honor.image_url,
                    )
                    if honor
                    else None
                ),
                note=item.note,
                position=item.position,
                members=states.total(),
                signed=states[plan_sign.DONE],
                ready=states[plan_sign.READY],
                can_edit=writes(unit),
                can_sign=signs and plan_sign.is_signable(item),
            )
        )
    return out


# ----------------------------------------------------------------------------
# What the previous app knows: one class per unit
# ----------------------------------------------------------------------------
def _first_class(
    items: list[ClubMeetingPlanItem], unit_id: uuid.UUID
) -> ClubMeetingPlanItem | None:
    return next((item for item in items if item.kind == CLASS and item.unit_id == unit_id), None)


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
    """Create or replace the first class of one unit, whatever the date of the meeting."""
    await attendance.lock_meeting(db, meeting, sight)
    values = {**dict.fromkeys(_FIELDS), "unit_id": unit_id, "kind": CLASS, **payload.model_dump()}
    await _require_valid(db, club, meeting, actor, values)
    items = await _in_order(db, meeting)
    item = _first_class(items, unit_id)
    if item is None:
        await _add(db, club, meeting, actor, items, values, None, request)
    else:
        await _save(db, club, meeting, actor, item, values, request)
    reading = await attendance.reading_scope(db, actor, club)
    (plan,) = await plans_of(db, club, meeting, reading._replace(units=[unit_id]))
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
    """Remove the first class of one unit. Idempotent: without one there is nothing to remove,
    nor to audit. That of a unit archived since can still be removed by the director and the
    secretary."""
    sight = await attendance.meeting_sight(db, actor, club)
    await attendance.lock_meeting(db, meeting, sight)
    await _plannable_unit(db, club, unit_id, actor, archived_too=True)
    items = await _in_order(db, meeting)
    item = _first_class(items, unit_id)
    if item is not None:
        await _remove(db, club, meeting, actor, items, item, request)


async def plans_of(
    db: AsyncSession,
    club: Organization,
    meeting: ClubMeeting,
    reading: attendance.Reading,
) -> list[UnitPlanOut]:
    """The first class of each unit within `reading`, by unit name, each with the ACTIVE members
    of the unit and how many of them have the requirement signed. Somebody the reader does not
    see is in neither count. Two queries, whatever the number of units."""
    first = (
        # Columns, not the ORM row: a plan written in this same session must be seen.
        select(
            ClubMeetingPlanItem.unit_id,
            ClubMeetingPlanItem.program_id,
            ClubMeetingPlanItem.requirement_id,
            ClubMeetingPlanItem.note,
        )
        .where(
            ClubMeetingPlanItem.meeting_id == meeting.id,
            ClubMeetingPlanItem.kind == CLASS,
            ClubMeetingPlanItem.unit_id.is_not(None),
        )
        .distinct(ClubMeetingPlanItem.unit_id)
        .order_by(ClubMeetingPlanItem.unit_id, *_ORDER)
        .subquery()
        .c
    )
    wanted = [reading.reach.where(ClubUnit.ministry_id)]
    if reading.units is not None:
        wanted.append(first.unit_id.in_(reading.units))
    plans = (
        await db.execute(
            select(
                first.unit_id,
                first.program_id,
                first.requirement_id,
                first.note,
                Program.name.label("program_name"),
                ProgramRequirement.label,
                ProgramRequirement.position,
            )
            .join(ClubUnit, ClubUnit.id == first.unit_id)
            .join(Program, Program.id == first.program_id)
            .outerjoin(
                ProgramRequirement, ProgramRequirement.id == first.requirement_id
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
        HonorEnrollment.program_id == first.program_id,
        HonorEnrollment.status != portfolio.WITHDRAWN,
        RequirementProgress.enrollment_id == HonorEnrollment.id,
        RequirementProgress.program_requirement_id == first.requirement_id,
        RequirementProgress.status == "COMPLETE",
    )
    # One row per member: who is a minor is decided as for the rows of the sheet.
    stmt = (
        select(first.unit_id, User, signed.label("signed"))
        .join(ClubUnit, ClubUnit.id == first.unit_id)
        .join(
            ClubMembership,
            and_(
                ClubMembership.unit_id == first.unit_id,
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
