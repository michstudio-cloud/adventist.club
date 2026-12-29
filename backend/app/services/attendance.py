"""«Pasar lista» por reunión (Bloque H §2).

A meeting (`club_meetings`) has a list (`club_attendance`: PRESENT | LATE | ABSENT | JUSTIFIED
per membership). The list is what the club reads; what earns XP and counts for an `HOURS`
requirement is still `activity_logs`, so every entry that attended (PRESENT or LATE) keeps
exactly one `ATTENDANCE` `APPROVED` log (quantity 1, `performed_on = held_on`, `meeting_id`)
and every other status keeps none. Writing the list again with the same content changes nothing.

Two saves: `save_sheet` merges member by member and scores the marks; `record`, the one of the
previous app, replaces the list and knows no marks. Both write rows through `_write_rows`.

Who records: the director and the secretary for the whole club, a counselor for their own
unit (`rbac.can_record_attendance`). Nobody records themselves — the log is an approval,
and nobody approves their own attendance (`rbac.can_approve_activity`).
"""
import uuid
from datetime import date, datetime, timedelta
from typing import NamedTuple

from fastapi import HTTPException, Request, status
from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import (
    ActivityLog,
    ClubAttendance,
    ClubMeeting,
    ClubMembership,
    ClubUnit,
    Organization,
    User,
)
from app.people import is_minor_user
from app.rbac import can_manage_members, can_record_attendance, may_handle_minors
from app.reach import Reach, reach_of
from app.schemas.secretaria import (
    AttendanceSummary,
    AttendanceSummaryMember,
    AttendanceSummaryUnit,
    MeetingAttendee,
    MeetingCounts,
    MeetingDetail,
    MeetingOut,
    MeetingSheet,
    PersonAttendance,
    PersonAttendanceTotals,
    PersonMeeting,
    SheetBase,
    SheetConflict,
    SheetEntry,
    SheetRejected,
    UnitPoints,
)
from app.security import COUNSELOR, utcnow
from app.services import units as unit_service
from app.services import xp
from app.services.audit import record_audit
from app.services.meeting_sheet import (
    ATTENDED,
    WEEKLY_SHEET_CAP,
    decide,
    freeze,
    row_points,
    settings_of,
)

MEETING = "CLUB_MEETING"
ATTENDANCE, APPROVED = "ATTENDANCE", "APPROVED"
ROSTER_WINDOW_DAYS = 90
SUMMARY_DEFAULT_DAYS = 90
MAX_DAYS_AHEAD = 180

FORBIDDEN = "No tienes permiso para pasar lista en este club"
MEETING_NOT_FOUND = "Reunión no encontrada en este club"
DUPLICATE_MEETING = "Ya existe una reunión con esa fecha, tipo y título"
FUTURE_MEETING = "No se pasa lista de una reunión futura"
MEETING_TOO_FAR = "meeting_too_far"
OUTSIDE_UNIT = "Sólo puedes pasar lista de los miembros de tu unidad"
OWN_ENTRY = "Nadie pasa lista de sí mismo: otra persona del club marca tu asistencia"
NOT_ACTIVE = "Sólo se pasa lista de miembros activos del club"
MINOR_WITHOUT_LETTER = "Sin carta de iglesia vigente no se pasa lista de menores"
MEMBERSHIP_NOT_FOUND = "Membresía no encontrada en este club"
# Why one entry is refused (`entry_refusal`) -> what `record` answers.
_REFUSALS = {
    "own_entry": (status.HTTP_403_FORBIDDEN, OWN_ENTRY),
    "not_active": (status.HTTP_400_BAD_REQUEST, NOT_ACTIVE),
    "outside_unit": (status.HTTP_403_FORBIDDEN, OUTSIDE_UNIT),
    "minor_without_letter": (status.HTTP_403_FORBIDDEN, MINOR_WITHOUT_LETTER),
}
KIND_LABELS = {"REUNION": "Reunión", "CAMPAMENTO": "Campamento", "SERVICIO": "Servicio", "OTRO": "Actividad"}


def _today() -> date:
    return utcnow().date()


def pct(present: int, meetings: int) -> float | None:
    """Attended (PRESENT or LATE) over the meetings the person was on the list of (a JUSTIFIED
    absence counts as a meeting). None without any meeting."""
    return round(present * 100.0 / meetings, 1) if meetings else None


# ----------------------------------------------------------------------------
# Who may record, and for whom
# ----------------------------------------------------------------------------
async def recording_scope(
    db: AsyncSession, actor: User, club: Organization
) -> set[uuid.UUID] | None:
    """None = the whole club; a set = only the members of those units. 403 otherwise."""
    if await can_record_attendance(db, actor, club):
        return None
    led = await unit_service.counselor_unit_ids(db, club.id, actor.id)
    units = {unit_id for unit_id in led if await can_record_attendance(db, actor, club, unit_id)}
    if not units:
        raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN)
    return units


class Reading(NamedTuple):
    """Whose rows somebody reads in a club. The three narrow, one on top of the other."""

    # None = every unit, and the members without one.
    units: list[uuid.UUID] | None
    hide_minors: bool
    reach: Reach


async def reading_scope(db: AsyncSession, actor: User, club: Organization) -> Reading:
    """The roster's reading rules (`GET /clubs/{id}/members`): a counselor reads their units,
    staff who may not handle minors (E7) do not see minors, and staff with a ministry read
    that ministry."""
    manages = await can_manage_members(db, actor, club)
    units = None
    if not manages and actor.role == COUNSELOR:
        units = await unit_service.counselor_unit_ids(db, club.id, actor.id)
    return Reading(
        units=units,
        hide_minors=not manages and not may_handle_minors(actor),
        reach=await reach_of(db, actor, club),
    )


def narrowed(stmt, reading: Reading):
    """`stmt`, over `ClubMembership`, cut to the units and the ministry of `reading`. Minors
    are left to the caller: who is one is decided per person (`is_minor_user`)."""
    if reading.units is not None:
        stmt = stmt.where(ClubMembership.unit_id.in_(reading.units))
    return stmt.where(reading.reach.where(ClubMembership.ministry_id))


def entry_refusal(
    actor: User, scope: set[uuid.UUID] | None, membership: ClubMembership, member: User
) -> str | None:
    """Why `actor`, recording within `scope` (`recording_scope`), may not write the entry of
    this member: the code the web app reads, or None when they may."""
    if member.id == actor.id:
        return "own_entry"
    if membership.status != "ACTIVE":
        return "not_active"
    if scope is not None and membership.unit_id not in scope:
        return "outside_unit"
    if is_minor_user(member) and not may_handle_minors(actor):
        return "minor_without_letter"
    return None


# ----------------------------------------------------------------------------
# Meetings
# ----------------------------------------------------------------------------
def is_future(meeting: ClubMeeting) -> bool:
    """Too early to pass its list. One day of slack: a club east of Greenwich is already on
    the next day."""
    return meeting.held_on > _today() + timedelta(days=1)


async def get_meeting(db: AsyncSession, club: Organization, meeting_id: uuid.UUID) -> ClubMeeting:
    stmt = select(ClubMeeting).where(ClubMeeting.id == meeting_id, ClubMeeting.club_id == club.id)
    meeting = (await db.execute(stmt)).scalar_one_or_none()
    if meeting is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEETING_NOT_FOUND)
    return meeting


async def counts_by_meeting(
    db: AsyncSession, meeting_ids: list[uuid.UUID]
) -> dict[uuid.UUID, MeetingCounts]:
    out = {meeting_id: MeetingCounts() for meeting_id in meeting_ids}
    if not meeting_ids:
        return out
    stmt = (
        select(ClubAttendance.meeting_id, ClubAttendance.status, func.count())
        .where(ClubAttendance.meeting_id.in_(meeting_ids))
        .group_by(ClubAttendance.meeting_id, ClubAttendance.status)
    )
    for meeting_id, entry_status, count in (await db.execute(stmt)).all():
        setattr(out[meeting_id], entry_status.lower(), count)
    return out


def as_out(meeting: ClubMeeting, counts: MeetingCounts) -> MeetingOut:
    return MeetingOut(
        id=str(meeting.id),
        club_id=str(meeting.club_id),
        held_on=meeting.held_on,
        kind=meeting.kind,
        title=meeting.title,
        notes=meeting.notes,
        created_at=meeting.created_at,
        counts=counts,
        programme=meeting.programme,
    )


async def _title_taken(
    db: AsyncSession,
    club_id: uuid.UUID,
    held_on: date,
    kind: str,
    title: str | None,
    but: uuid.UUID | None = None,
) -> bool:
    """Whether another meeting of the club has that day, kind and title (in any case)."""
    stmt = select(ClubMeeting.id).where(
        ClubMeeting.club_id == club_id,
        ClubMeeting.held_on == held_on,
        ClubMeeting.kind == kind,
        func.lower(func.coalesce(ClubMeeting.title, "")) == (title or "").lower(),
    )
    if but is not None:
        stmt = stmt.where(ClubMeeting.id != but)
    return (await db.execute(stmt.limit(1))).scalar_one_or_none() is not None


async def _flush_meeting(db: AsyncSession) -> None:
    try:
        await db.flush()
    except IntegrityError:
        # Two people writing the same meeting at once: the unique index answers.
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE_MEETING)


async def create_meeting(
    db: AsyncSession,
    *,
    club: Organization,
    actor: User,
    held_on: date,
    kind: str,
    title: str | None,
    notes: str | None,
    programme: list[dict],
    request: Request | None = None,
) -> ClubMeeting:
    await recording_scope(db, actor, club)
    if held_on > _today() + timedelta(days=MAX_DAYS_AHEAD):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, MEETING_TOO_FAR)
    if await _title_taken(db, club.id, held_on, kind, title):
        raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE_MEETING)
    meeting = ClubMeeting(
        id=uuid.uuid4(),
        club_id=club.id,
        held_on=held_on,
        kind=kind,
        title=title,
        notes=notes,
        programme=programme,
        created_by_id=actor.id,
        created_at=utcnow(),
    )
    db.add(meeting)
    record_audit(
        db,
        action="MEETING_CREATE",
        entity_type=MEETING,
        entity_id=meeting.id,
        actor=actor,
        details=f"{kind} {held_on.isoformat()} of club {club.id}",
        metadata={"club_id": str(club.id), "held_on": held_on.isoformat(), "kind": kind,
                  "title": title},
        request=request,
    )
    await _flush_meeting(db)
    return meeting


async def update_meeting(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    changes: dict,
    request: Request | None = None,
) -> ClubMeeting:
    """`title`, `notes` and `programme`, whatever the date of the meeting. For whoever records
    the whole club (director and secretary), not a counselor."""
    if await recording_scope(db, actor, club) is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN)
    if "title" in changes and await _title_taken(
        db, club.id, meeting.held_on, meeting.kind, changes["title"], but=meeting.id
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE_MEETING)
    for field, value in changes.items():
        setattr(meeting, field, value)
    record_audit(
        db,
        action="MEETING_UPDATE",
        entity_type=MEETING,
        entity_id=meeting.id,
        actor=actor,
        metadata={"club_id": str(club.id), "held_on": meeting.held_on.isoformat(),
                  "fields": sorted(changes), "title": meeting.title},
        request=request,
    )
    await _flush_meeting(db)
    return meeting


async def list_meetings(
    db: AsyncSession, club: Organization, starts_on: date | None, ends_on: date | None
) -> list[MeetingOut]:
    stmt = select(ClubMeeting).where(ClubMeeting.club_id == club.id)
    if starts_on is not None:
        stmt = stmt.where(ClubMeeting.held_on >= starts_on)
    if ends_on is not None:
        stmt = stmt.where(ClubMeeting.held_on <= ends_on)
    meetings = (
        await db.execute(stmt.order_by(ClubMeeting.held_on.desc(), ClubMeeting.created_at.desc()))
    ).scalars().all()
    counts = await counts_by_meeting(db, [meeting.id for meeting in meetings])
    return [as_out(meeting, counts[meeting.id]) for meeting in meetings]


async def active_members(
    db: AsyncSession, club: Organization, reading: Reading
) -> list[tuple[ClubMembership, User]]:
    """The ACTIVE members of the club within `reading`, by name."""
    stmt = (
        select(ClubMembership, User)
        .join(User, User.id == ClubMembership.user_id)
        .where(ClubMembership.club_id == club.id, ClubMembership.status == "ACTIVE")
    )
    stmt = narrowed(stmt, reading).order_by(User.name, User.id)
    rows = (await db.execute(stmt)).all()
    return [(m, u) for m, u in rows if not (reading.hide_minors and is_minor_user(u))]


async def sheet_of(
    db: AsyncSession, club: Organization, meeting: ClubMeeting
) -> tuple[dict, bool]:
    """-> (the meeting's frozen sheet, True), or (what would be frozen today, False). A list
    passed too late gives no points, though its marks are kept: the window of the manual
    awards, so that nobody hands out points backwards."""
    if meeting.sheet is not None:
        return meeting.sheet, True
    club_settings, _ = await settings_of(db, club)
    sheet = freeze(club_settings)
    if meeting.held_on < _today() - timedelta(days=xp.AWARD_MAX_DAYS_BACK):
        sheet["points_enabled"] = False
    return sheet, False


async def _unit_points(
    db: AsyncSession, meeting: ClubMeeting, unit_rows: dict[uuid.UUID, ClubUnit]
) -> list[UnitPoints]:
    """Over every row of the meeting, whoever reads, by the unit of the day."""
    attended = func.count().filter(ClubAttendance.status.in_(ATTENDED))
    stmt = (
        select(
            ClubAttendance.unit_id,
            xp.XP_ATTENDANCE * attended + func.sum(ClubAttendance.points),
        )
        .where(ClubAttendance.meeting_id == meeting.id)
        .group_by(ClubAttendance.unit_id)
    )
    totals = [
        UnitPoints(
            unit_id=str(unit_id) if unit_id else None,
            name=unit_rows[unit_id].name if unit_id else None,
            points=int(points),
        )
        for unit_id, points in (await db.execute(stmt)).all()
    ]
    # By name, the rows without a unit last.
    return sorted(totals, key=lambda row: (row.name is None, row.name or ""))


async def meeting_detail(
    db: AsyncSession, actor: User, club: Organization, meeting: ClubMeeting
) -> MeetingDetail:
    """Every ACTIVE member the caller may read, with their row on this meeting's sheet. Whoever
    manages members also reads the rows of those who are no longer active."""
    from app.services import meeting_plans  # it imports this module

    reading = await reading_scope(db, actor, club)
    manages = await can_manage_members(db, actor, club)
    # Reading is wider than recording: someone who records nothing here edits no row.
    records, scope = True, None
    try:
        scope = await recording_scope(db, actor, club)
    except HTTPException as error:
        if error.status_code != status.HTTP_403_FORBIDDEN:
            raise
        records = False

    # Columns, not the ORM row: a save in this same session must be seen.
    recorder = aliased(User)
    listed = ClubMembership.status == "ACTIVE"
    if manages:
        listed = or_(listed, ClubAttendance.meeting_id.is_not(None))
    stmt = (
        select(
            ClubMembership,
            User,
            ClubAttendance.status,
            ClubAttendance.marks,
            ClubAttendance.points,
            ClubAttendance.unit_id,
            ClubAttendance.recorded_at,
            recorder.name.label("recorded_by_name"),
        )
        .join(User, User.id == ClubMembership.user_id)
        .outerjoin(
            ClubAttendance,
            and_(
                ClubAttendance.membership_id == ClubMembership.id,
                ClubAttendance.meeting_id == meeting.id,
            ),
        )
        .outerjoin(recorder, recorder.id == ClubAttendance.recorded_by_id)
        .where(ClubMembership.club_id == club.id, listed)
        .order_by(User.name, User.id)
    )
    if reading.units is not None:
        stmt = stmt.where(ClubMembership.unit_id.in_(reading.units))
    rows = [
        row for row in (await db.execute(stmt)).all()
        if not (reading.hide_minors and is_minor_user(row.User))
    ]

    unit_rows = await unit_service.units_by_id(db, club.id)
    counts = (await counts_by_meeting(db, [meeting.id]))[meeting.id]
    sheet, frozen = await sheet_of(db, club, meeting)
    attendees = []
    for row in rows:
        membership, member = row.ClubMembership, row.User
        # A row keeps the unit of the day; without one, the member's unit today.
        unit_id = membership.unit_id if row.status is None else row.unit_id
        attendees.append(
            MeetingAttendee(
                membership_id=str(membership.id),
                user_id=str(member.id),
                name=member.name,
                unit=unit_service.unit_ref(unit_rows.get(unit_id)),
                status=row.status,
                marks=row.marks or [],
                points=row.points or 0,
                recorded_by_name=row.recorded_by_name,
                recorded_at=row.recorded_at,
                editable=records and entry_refusal(actor, scope, membership, member) is None,
            )
        )
    return MeetingDetail(
        **as_out(meeting, counts).model_dump(),
        attendees=attendees,
        sheet=MeetingSheet(**sheet, attendance_points=xp.XP_ATTENDANCE, frozen=frozen),
        unit_points=(
            await _unit_points(db, meeting, unit_rows) if sheet["points_enabled"] else []
        ),
        plans=await meeting_plans.plans_of(
            db, club, meeting, units=reading.units, hide_minors=reading.hide_minors
        ),
    )


# ----------------------------------------------------------------------------
# «Pasar lista»
# ----------------------------------------------------------------------------
class _Change(NamedTuple):
    """One member's row before and after a save (None = no row)."""

    membership: ClubMembership
    old_status: str | None
    new_status: str | None
    old_marks: list[str]
    new_marks: list[str]


async def record(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    entries: dict[uuid.UUID, str],
    request: Request | None = None,
) -> None:
    """REPLACE the list of `meeting` within what `actor` may record (the whole club, or
    their units; never their own entry) and keep `activity_logs` in step. Idempotent.

    This is the save of the previous app: it sets no marks and freezes no sheet. On a meeting
    whose sheet is already frozen, the rows it writes are scored as `save_sheet` would, with
    the marks they had."""
    scope = await recording_scope(db, actor, club)
    if is_future(meeting):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, FUTURE_MEETING)
    await _lock(db, meeting)

    requested = await _members(db, club, list(entries))
    if len(requested) != len(entries):
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMBERSHIP_NOT_FOUND)

    # What is on the list today, with who it is about.
    existing = {
        membership.id: (entry, membership, member)
        for entry, membership, member in (
            await db.execute(
                select(ClubAttendance, ClubMembership, User)
                .join(ClubMembership, ClubMembership.id == ClubAttendance.membership_id)
                .join(User, User.id == ClubMembership.user_id)
                .where(ClubAttendance.meeting_id == meeting.id)
            )
        ).all()
    }
    for membership_id, (membership, member) in requested.items():
        refusal = entry_refusal(actor, scope, membership, member)
        if refusal is None:
            continue
        # The previous app sends back every row the detail showed it, also of someone who has
        # left the club. The same status asks for nothing, and that row is not written below.
        if refusal == "not_active" and membership_id in existing:
            if existing[membership_id][0].status == entries[membership_id]:
                continue
        raise HTTPException(*_REFUSALS[refusal])
    # Not in the payload although the caller could have sent it: off the list. A row they
    # could not send (someone who left the club, a minor hidden from them) stays.
    removed = [
        _Change(membership, entry.status, None, entry.marks, [])
        for membership_id, (entry, membership, member) in existing.items()
        if membership_id not in entries
        and entry_refusal(actor, scope, membership, member) is None
    ]

    rows = []
    for membership_id, (membership, _) in requested.items():
        previous = existing[membership_id][0] if membership_id in existing else None
        old_status = previous.status if previous else None
        if old_status != entries[membership_id]:
            marks = previous.marks if previous else []
            rows.append(_Change(membership, old_status, entries[membership_id], marks, marks))
    now = utcnow()
    changes = await _write_rows(db, meeting, actor, rows, now)
    if removed:
        await db.execute(
            delete(ClubAttendance).where(
                ClubAttendance.meeting_id == meeting.id,
                ClubAttendance.membership_id.in_([change.membership.id for change in removed]),
            )
        )
    await _follow_up(db, club, meeting, actor, [*changes, *removed], now, request)


async def save_sheet(
    db: AsyncSession,
    *,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    entries: list[SheetEntry],
    request: Request | None = None,
) -> tuple[list[SheetConflict], list[SheetRejected]]:
    """Write ONLY the members that come, each one compared with what the client was looking at
    (`base`). An entry that cannot be written never stops the others: it comes back as a
    conflict (someone else changed that row) or rejected (with its reason). The first save
    freezes the club's settings into the meeting; one without entries saves nothing, so it
    does not. Idempotent."""
    scope = await recording_scope(db, actor, club)
    if is_future(meeting):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, FUTURE_MEETING)
    if not entries:
        return [], []
    await _lock(db, meeting)
    rescored = set()
    if meeting.sheet is None:
        rescored = await _freeze_sheet(db, club, meeting, actor, request)

    ids = [entry.membership_id for entry in entries]
    members = await _members(db, club, ids)
    current = {
        row.membership_id: row
        for row in (
            await db.execute(
                select(
                    ClubAttendance.membership_id,
                    ClubAttendance.status,
                    ClubAttendance.marks,
                    ClubAttendance.recorded_at,
                    User.name.label("recorded_by_name"),
                )
                .outerjoin(User, User.id == ClubAttendance.recorded_by_id)
                .where(
                    ClubAttendance.meeting_id == meeting.id,
                    ClubAttendance.membership_id.in_(ids),
                )
            )
        ).all()
    }

    conflicts: list[SheetConflict] = []
    rejected: list[SheetRejected] = []
    rows: list[_Change] = []
    for entry in entries:
        membership_id = str(entry.membership_id)
        if entry.membership_id not in members:
            rejected.append(SheetRejected(membership_id=membership_id, reason="not_found"))
            continue
        membership, member = members[entry.membership_id]
        refusal = entry_refusal(actor, scope, membership, member)
        if refusal is not None:
            rejected.append(SheetRejected(membership_id=membership_id, reason=refusal))
            continue
        try:
            marks, _, _ = row_points(meeting.sheet, entry.status, entry.marks)
        except KeyError:
            rejected.append(SheetRejected(membership_id=membership_id, reason="unknown_mark"))
            continue
        row = current.get(entry.membership_id)
        decision = decide(
            (row.status, frozenset(row.marks)) if row else None,
            (entry.status, frozenset(marks)),
            (entry.base.status, frozenset(entry.base.marks)) if entry.base else None,
            "base" in entry.model_fields_set,
        )
        if decision == "conflict":
            conflicts.append(
                SheetConflict(
                    membership_id=membership_id,
                    current=SheetBase(status=row.status, marks=row.marks) if row else None,
                    recorded_by_name=row.recorded_by_name if row else None,
                    recorded_at=row.recorded_at if row else None,
                )
            )
        elif decision == "apply":
            rows.append(
                _Change(membership, row.status if row else None, entry.status,
                        row.marks if row else [], marks)
            )

    now = utcnow()
    changes = await _write_rows(db, meeting, actor, rows, now)
    await _follow_up(db, club, meeting, actor, changes, now, request)
    for user_id in rescored - {change.membership.user_id for change in changes}:
        xp.invalidate(user_id)
    return conflicts, rejected


async def _lock(db: AsyncSession, meeting: ClubMeeting) -> None:
    """Serializes the saves of one meeting: the second one reads the rows of the first, and
    its frozen sheet (`meeting` may have been loaded before it)."""
    await db.refresh(meeting, attribute_names=["sheet"], with_for_update=True)


async def _members(
    db: AsyncSession, club: Organization, membership_ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[ClubMembership, User]]:
    """The memberships of this club among `membership_ids`, with their person."""
    if not membership_ids:
        return {}
    stmt = (
        select(ClubMembership, User)
        .join(User, User.id == ClubMembership.user_id)
        .where(ClubMembership.id.in_(membership_ids), ClubMembership.club_id == club.id)
    )
    return {membership.id: (membership, member) for membership, member in await db.execute(stmt)}


async def _freeze_sheet(
    db: AsyncSession,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    request: Request | None,
) -> set[uuid.UUID]:
    """The settings in force become the meeting's own. The rows the previous save left without
    points get them now; nobody changed their status, so who recorded them and when stays, and
    one audit row tells of them all.
    -> the people of those rows, whose cached XP is stale."""
    meeting.sheet, _ = await sheet_of(db, club, meeting)
    stmt = (
        select(
            ClubAttendance.membership_id,
            ClubAttendance.status,
            ClubAttendance.marks,
            ClubMembership.user_id,
        )
        .join(ClubMembership, ClubMembership.id == ClubAttendance.membership_id)
        .where(ClubAttendance.meeting_id == meeting.id)
    )
    rows = (await db.execute(stmt)).all()
    scores = await _score(
        db, meeting, {row.membership_id: (row.status, row.marks) for row in rows}
    )
    for row in rows:
        marks, points, conduct = scores[row.membership_id]
        await db.execute(
            update(ClubAttendance)
            .where(
                ClubAttendance.meeting_id == meeting.id,
                ClubAttendance.membership_id == row.membership_id,
            )
            .values(marks=marks, points=points, conduct_points=conduct)
        )
    record_audit(
        db,
        action="MEETING_SHEET_FREEZE",
        entity_type=MEETING,
        entity_id=meeting.id,
        actor=actor,
        metadata={"club_id": str(club.id), "held_on": meeting.held_on.isoformat(),
                  "points_enabled": meeting.sheet["points_enabled"],
                  "punctuality_points": meeting.sheet["punctuality_points"],
                  "marks": [mark["key"] for mark in meeting.sheet["marks"]],
                  "rescored": len(rows)},
        request=request,
    )
    return {row.user_id for row in rows}


async def _score(
    db: AsyncSession, meeting: ClubMeeting, rows: dict[uuid.UUID, tuple[str, list[str]]]
) -> dict[uuid.UUID, tuple[list[str], int, int]]:
    """{membership_id: (status, marks)} -> {membership_id: (marks, points, conduct_points)} as
    they are stored: by the meeting's frozen sheet and within the weekly cap, which counts the
    person's other meetings of this club from Monday to Sunday, also those of a membership that
    ended. Nothing without a frozen sheet."""
    if meeting.sheet is None:
        return {membership_id: ([], 0, 0) for membership_id in rows}
    scores = {
        membership_id: row_points(meeting.sheet, entry_status, marks)
        for membership_id, (entry_status, marks) in rows.items()
    }
    scoring = [membership_id for membership_id, (_, points, _) in scores.items() if points]
    if not scoring:
        return scores

    monday = meeting.held_on - timedelta(days=meeting.held_on.weekday())
    # The meeting's lock does not cover the others of the week: without this one, two of them
    # saved at once would not see each other's points and could go over the cap together.
    week = f"club_sheet_week:{meeting.club_id}:{monday.isoformat()}"
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(week, 0))))
    held = aliased(ClubMembership)  # every membership of the same person
    stmt = (
        select(ClubMembership.id, func.sum(ClubAttendance.points))
        .join(held, held.user_id == ClubMembership.user_id)
        .join(ClubAttendance, ClubAttendance.membership_id == held.id)
        .join(ClubMeeting, ClubMeeting.id == ClubAttendance.meeting_id)
        .where(
            ClubMeeting.club_id == meeting.club_id,
            ClubMeeting.id != meeting.id,
            ClubMeeting.held_on.between(monday, monday + timedelta(days=6)),
            ClubMembership.id.in_(scoring),
        )
        .group_by(ClubMembership.id)
    )
    taken = {membership_id: int(points) for membership_id, points in await db.execute(stmt)}
    capped = {}
    for membership_id, (marks, points, conduct) in scores.items():
        points = min(points, max(0, WEEKLY_SHEET_CAP - taken.get(membership_id, 0)))
        capped[membership_id] = (marks, points, min(conduct, points))
    return capped


async def _write_rows(
    db: AsyncSession, meeting: ClubMeeting, actor: User, rows: list[_Change], now: datetime
) -> list[_Change]:
    """Score and store the new side of each row. -> the same rows with the marks that stayed."""
    scores = await _score(
        db, meeting, {row.membership.id: (row.new_status, row.new_marks) for row in rows}
    )
    written = []
    for row in rows:
        marks, points, conduct = scores[row.membership.id]
        values = {"status": row.new_status, "marks": marks, "points": points,
                  "conduct_points": conduct, "unit_id": row.membership.unit_id,
                  "recorded_by_id": actor.id, "recorded_at": now}
        await db.execute(
            pg_insert(ClubAttendance)
            .values(meeting_id=meeting.id, membership_id=row.membership.id, **values)
            .on_conflict_do_update(
                index_elements=[ClubAttendance.meeting_id, ClubAttendance.membership_id],
                set_=values,
            )
        )
        written.append(row._replace(new_marks=marks))
    return written


async def _follow_up(
    db: AsyncSession,
    club: Organization,
    meeting: ClubMeeting,
    actor: User,
    changes: list[_Change],
    now: datetime,
    request: Request | None,
) -> None:
    """What hangs from the rows that changed: the attendance log, the audit trail, the
    requirements and the cached XP."""
    if not changes:
        return
    flipped = set()
    for change in changes:
        membership = change.membership
        attended = change.new_status in ATTENDED
        # Only when attendance flips: other marks, or PRESENT <-> LATE, must not approve again
        # a log that somebody rejected by hand.
        if attended != (change.old_status in ATTENDED):
            await _sync_log(db, club, meeting, membership.user_id, attended, actor, now)
            flipped.add(membership.user_id)
        # One audit row per member: the trail of each minor has to be complete on its own.
        record_audit(
            db,
            action="ATTENDANCE_RECORD",
            entity_type=MEETING,
            entity_id=meeting.id,
            actor=actor,
            metadata={"club_id": str(club.id), "membership_id": str(membership.id),
                      "user_id": str(membership.user_id),
                      "from": change.old_status, "to": change.new_status,
                      "marks_from": change.old_marks, "marks_to": change.new_marks,
                      "held_on": meeting.held_on.isoformat()},
            request=request,
        )
    await db.flush()
    from app.services import portfolio_links

    for user_id in dict.fromkeys(change.membership.user_id for change in changes):
        # The sum of attendance moved: a `HOURS` requirement may complete, or come back. It
        # reads only the logs, so other marks or points move nothing there.
        if user_id in flipped:
            await portfolio_links.sync(db, actor, user_id=user_id, request=request)
        xp.invalidate(user_id)


async def _sync_log(
    db: AsyncSession,
    club: Organization,
    meeting: ClubMeeting,
    user_id: uuid.UUID,
    attended: bool,
    actor: User,
    now,
) -> None:
    """Exactly one APPROVED ATTENDANCE log while attended; none otherwise."""
    stmt = select(ActivityLog).where(
        ActivityLog.meeting_id == meeting.id, ActivityLog.user_id == user_id
    )
    log = (await db.execute(stmt)).scalar_one_or_none()
    if not attended:
        if log is not None:
            await db.delete(log)
        return
    if log is not None:
        if log.status != APPROVED:
            log.status, log.decided_by_id, log.decided_at, log.updated_at = APPROVED, actor.id, now, now
        return
    db.add(
        ActivityLog(
            id=uuid.uuid4(),
            user_id=user_id,
            club_id=club.id,
            category=ATTENDANCE,
            performed_on=meeting.held_on,
            quantity=1,
            description=f"Asistencia: {meeting.title or KIND_LABELS.get(meeting.kind, meeting.kind)}",
            place=None,
            status=APPROVED,
            created_by_id=actor.id,
            decided_by_id=actor.id,
            decided_at=now,
            created_at=now,
            updated_at=now,
            meeting_id=meeting.id,
        )
    )


# ----------------------------------------------------------------------------
# Percentages: the roster (90 days) and the summary
# ----------------------------------------------------------------------------
async def tallies(
    db: AsyncSession,
    club_id: uuid.UUID,
    starts_on: date,
    ends_on: date,
    membership_ids: list[uuid.UUID] | None = None,
) -> dict[uuid.UUID, tuple[int, int]]:
    """-> {membership_id: (meetings on the list, attended)} in ONE query."""
    present = func.count().filter(ClubAttendance.status.in_(ATTENDED))
    stmt = (
        select(ClubAttendance.membership_id, func.count(), present)
        .join(ClubMeeting, ClubMeeting.id == ClubAttendance.meeting_id)
        .where(
            ClubMeeting.club_id == club_id,
            ClubMeeting.held_on >= starts_on,
            ClubMeeting.held_on <= ends_on,
        )
        .group_by(ClubAttendance.membership_id)
    )
    if membership_ids is not None:
        if not membership_ids:
            return {}
        stmt = stmt.where(ClubAttendance.membership_id.in_(membership_ids))
    return {row[0]: (int(row[1]), int(row[2])) for row in (await db.execute(stmt)).all()}


async def pct_90d(
    db: AsyncSession, club_id: uuid.UUID, membership_ids: list[uuid.UUID]
) -> dict[uuid.UUID, float | None]:
    today = _today()
    counted = await tallies(
        db, club_id, today - timedelta(days=ROSTER_WINDOW_DAYS), today, membership_ids
    )
    out = {}
    for membership_id in membership_ids:
        meetings, present = counted.get(membership_id, (0, 0))
        out[membership_id] = pct(present, meetings)
    return out


async def person_history(
    db: AsyncSession, user_id: uuid.UUID, club_id: uuid.UUID, days: int
) -> PersonAttendance:
    """The person's rows in this club's meetings of the last `days` days, newest first,
    whichever of their memberships each row belongs to. The caller decides who may read it."""
    today = _today()
    rows = (
        await db.execute(
            select(
                ClubMeeting.id, ClubMeeting.held_on, ClubMeeting.title, ClubAttendance.status
            )
            .join(ClubAttendance, ClubAttendance.meeting_id == ClubMeeting.id)
            .join(ClubMembership, ClubMembership.id == ClubAttendance.membership_id)
            .where(
                ClubMembership.user_id == user_id,
                ClubMembership.club_id == club_id,
                ClubMeeting.club_id == club_id,
                ClubMeeting.held_on >= today - timedelta(days=days),
                ClubMeeting.held_on <= today,
            )
            .order_by(ClubMeeting.held_on.desc(), ClubMeeting.created_at.desc())
        )
    ).all()
    statuses = [row.status for row in rows]
    return PersonAttendance(
        meetings=[
            PersonMeeting(
                meeting_id=str(row.id), held_on=row.held_on, title=row.title, status=row.status
            )
            for row in rows
        ],
        totals=PersonAttendanceTotals(
            present=statuses.count("PRESENT"),
            late=statuses.count("LATE"),
            absent=statuses.count("ABSENT"),
            justified=statuses.count("JUSTIFIED"),
        ),
        pct=pct(sum(value in ATTENDED for value in statuses), len(rows)),
    )


async def summary(
    db: AsyncSession,
    actor: User,
    club: Organization,
    starts_on: date | None,
    ends_on: date | None,
) -> AttendanceSummary:
    ends_on = ends_on or _today()
    starts_on = starts_on or ends_on - timedelta(days=SUMMARY_DEFAULT_DAYS)
    if starts_on > ends_on:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "invalid_range")
    reading = await reading_scope(db, actor, club)
    members = await active_members(db, club, reading)
    counted = await tallies(db, club.id, starts_on, ends_on, [m.id for m, _ in members])
    meetings = (
        await db.execute(
            select(func.count()).where(
                ClubMeeting.club_id == club.id,
                ClubMeeting.held_on >= starts_on,
                ClubMeeting.held_on <= ends_on,
            )
        )
    ).scalar_one()
    unit_rows = await unit_service.units_by_id(db, club.id)

    member_rows, by_unit = [], {}
    for membership, member in members:
        total, present = counted.get(membership.id, (0, 0))
        member_rows.append(
            AttendanceSummaryMember(
                membership_id=str(membership.id),
                user_id=str(member.id),
                name=member.name,
                unit_id=str(membership.unit_id) if membership.unit_id else None,
                meetings=total,
                present=present,
                pct=pct(present, total),
            )
        )
        if membership.unit_id in unit_rows:
            seen, here = by_unit.get(membership.unit_id, (0, 0))
            by_unit[membership.unit_id] = (seen + total, here + present)
    return AttendanceSummary(
        starts_on=starts_on,
        ends_on=ends_on,
        meetings=meetings,
        members=member_rows,
        units=sorted(
            (
                AttendanceSummaryUnit(
                    unit_id=str(unit_id), name=unit_rows[unit_id].name, meetings=total,
                    present=present, pct=pct(present, total),
                )
                for unit_id, (total, present) in by_unit.items()
            ),
            key=lambda row: row.name,
        ),
    )

