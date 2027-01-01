"""Secretaría del club (Bloque H): cargos, «pasar lista», página pública y puntuación.

Spec: docs/superpowers/specs/2026-09-23-secretaria-club.md. Thin: the permission in
`app/rbac.py`, the work in `app/services/{officers,attendance,club_score}.py`. The roster's
new columns, its CSV and the renewal of an invitation live with the rest of the roster in
`app/routers/clubs.py`.
"""
import uuid
from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.deps import get_current_user
from app.models import ClubMeeting, ClubMembership, ClubOfficer, Guardianship, Organization, User
from app.rate_limit import limiter
from app.rbac import (
    can_manage_members,
    can_manage_officers,
    can_view_club_score,
    can_view_roster,
    profile_is_minor,
)
from app.reach import reach_of, require_club_wide
from app.schemas.agenda import (
    PlanCandidates,
    PlanItemIn,
    PlanItemUpdate,
    PlanSignIn,
    PlanSignOut,
    RepeatIn,
    RepeatOut,
    RepeatSkipped,
)
from app.schemas.secretaria import (
    AttendanceSummary,
    AttendanceUpdate,
    ClubPublicProfile,
    ClubScore,
    MeetingCreate,
    MeetingDetail,
    MeetingOut,
    MeetingUpdate,
    OfficerCreate,
    OfficerOut,
    OfficerUpdate,
    PlanItemOut,
    PublicOfficer,
    ServiceHoursSummary,
    SheetSaveOut,
    SheetSettingsOut,
    SheetSettingsUpdate,
    SheetUpdate,
    UnitPlanIn,
    UnitPlanOut,
)
from app.security import CLUB_SECRETARY, STUDENT, utcnow
from app.services import attendance as attendance_service
from app.services import club_classes, club_score
from app.services import meeting_plans
from app.services import meeting_sheet
from app.services import memberships as membership_service
from app.services import ministries as ministry_service
from app.services import notifications
from app.services import officers as officer_service
from app.services import placement, plan_sign
from app.services import service_hours
from app.services.invitations import DIRECTOR_JA

router = APIRouter(prefix="/api/v1/clubs", tags=["secretaria"])

NOT_ROSTER_DETAIL = "No tienes permiso para ver la nómina de este club"
OFFICERS_FORBIDDEN = "No tienes permiso para gestionar los cargos de este club"
DIRECTION_ONLY = "La secretaría no nombra los cargos de dirección ni subdirección"
# A code the web app reads: the JA cargo is the administration's to change.
DIRECTION_TITLE_FIXED = "direction_title_fixed"
SCORE_FORBIDDEN = "No tienes permiso para ver la puntuación de este club"
CLUB_NOT_FOUND = "Club no encontrado"


async def _club_for_reader(db: AsyncSession, actor: User, club_id: uuid.UUID) -> Organization:
    club = await membership_service.get_club(db, club_id)
    if not await can_view_roster(db, actor, club):
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_ROSTER_DETAIL)
    return club


async def _meeting_to_record(
    db: AsyncSession, actor: User, club_id: uuid.UUID, meeting_id: uuid.UUID
) -> tuple[Organization, ClubMeeting, attendance_service.Sight]:
    """403 for whoever records nothing in the club; 404 for a meeting they do not see. The sight
    is for whoever locks the meeting, to ask it again (`lock_meeting`)."""
    club = await membership_service.get_club(db, club_id)
    await attendance_service.recording_scope(db, actor, club)
    sight = await attendance_service.meeting_sight(db, actor, club)
    return club, await attendance_service.get_meeting(db, club, meeting_id, sight=sight), sight


async def _officer_gate(db: AsyncSession, actor: User, club: Organization, title: str) -> None:
    if not await can_manage_members(db, actor, club):
        raise HTTPException(status.HTTP_403_FORBIDDEN, OFFICERS_FORBIDDEN)
    if not await can_manage_officers(db, actor, club, title):
        raise HTTPException(status.HTTP_403_FORBIDDEN, DIRECTION_ONLY)


# ----------------------------------------------------------------------------
# 1. Cargos
# ----------------------------------------------------------------------------
@router.get("/{club_id}/officers", response_model=list[OfficerOut])
async def list_officers(
    club_id: uuid.UUID,
    include_closed: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The cargos in force (of active members); `include_closed=true` adds the history. Those
    within the caller's reach."""
    club = await _club_for_reader(db, current_user, club_id)
    reach = await reach_of(db, current_user, club)
    rows = await officer_service.list_officers(
        db, club.id, include_closed=include_closed, reach=reach
    )
    return [officer_service.as_out(officer, member) for officer, member in rows]


@router.post("/{club_id}/officers", response_model=OfficerOut, status_code=status.HTTP_201_CREATED)
async def create_officer(
    club_id: uuid.UUID,
    payload: OfficerCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    club = await membership_service.get_club(db, club_id)
    await _officer_gate(db, current_user, club, payload.title)
    membership = await membership_service.get_membership_of_club(
        db, club, payload.membership_id, reach=await reach_of(db, current_user, club)
    )
    officer, member = await officer_service.create(
        db,
        club=club,
        membership=membership,
        actor=current_user,
        title=payload.title,
        custom_title=payload.custom_title,
        since=payload.since,
        request=request,
    )
    await db.commit()
    return officer_service.as_out(officer, member)


async def _officer_to_change(
    db: AsyncSession, actor: User, club_id: uuid.UUID, officer_id: uuid.UUID
) -> ClubOfficer:
    """A cargo `actor` may edit or close: one within their reach (404 otherwise) and of a title
    they handle. The JA cargo is refused to every director of the club who reaches it."""
    club = await membership_service.get_club(db, club_id)
    if not await can_manage_members(db, actor, club):
        raise HTTPException(status.HTTP_403_FORBIDDEN, OFFICERS_FORBIDDEN)
    reach = await reach_of(db, actor, club)
    officer = await officer_service.get_officer(db, club, officer_id, reach=reach)
    if (
        officer.title == DIRECTOR_JA
        and not reach.administration
        and actor.role != CLUB_SECRETARY  # answered by the gate below, like every direction title
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, DIRECTION_TITLE_FIXED)
    await _officer_gate(db, actor, club, officer.title)
    return officer


async def _holder(db: AsyncSession, officer: ClubOfficer) -> User:
    membership = await db.get(ClubMembership, officer.membership_id)
    member = await db.get(User, membership.user_id) if membership else None
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, officer_service.NOT_FOUND)
    return member


@router.patch("/{club_id}/officers/{officer_id}", response_model=OfficerOut)
async def update_officer(
    club_id: uuid.UUID,
    officer_id: uuid.UUID,
    payload: OfficerUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """`until` and `custom_title` (only for OTRO). A different cargo is a new one."""
    officer = await _officer_to_change(db, current_user, club_id, officer_id)
    member = await _holder(db, officer)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No hay nada que actualizar")
    await officer_service.update(db, officer, actor=current_user, changes=changes, request=request)
    await db.commit()
    return officer_service.as_out(officer, member)


@router.delete("/{club_id}/officers/{officer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def close_officer(
    club_id: uuid.UUID,
    officer_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Closes the cargo with `until = today`. Never a delete; idempotent."""
    officer = await _officer_to_change(db, current_user, club_id, officer_id)
    await officer_service.close(db, officer, actor=current_user, request=request)
    await db.commit()


# ----------------------------------------------------------------------------
# 2. Reuniones y asistencia
# ----------------------------------------------------------------------------
@router.post("/{club_id}/meetings", response_model=MeetingOut, status_code=status.HTTP_201_CREATED)
async def create_meeting(
    club_id: uuid.UUID,
    payload: MeetingCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    club = await membership_service.get_club(db, club_id)
    meeting = await attendance_service.create_meeting(
        db,
        club=club,
        actor=current_user,
        held_on=payload.held_on,
        kind=payload.kind,
        title=payload.title,
        notes=payload.notes,
        programme=[line.model_dump() for line in payload.programme],
        ministry=payload.ministry,
        starts_at=payload.starts_at,
        ends_at=payload.ends_at,
        ends_on=payload.ends_on,
        place=payload.place,
        bring=payload.bring,
        request=request,
    )
    await db.commit()
    (card,) = await attendance_service.cards(db, [meeting], time_zone=club.time_zone)
    return card


@router.get("/{club_id}/meetings", response_model=list[MeetingOut])
async def list_meetings(
    club_id: uuid.UUID,
    starts_on: date | None = Query(None, alias="from"),
    ends_on: date | None = Query(None, alias="to"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Those the caller sees, newest first, with the count of each status on the list."""
    club = await _club_for_reader(db, current_user, club_id)
    sight = await attendance_service.meeting_sight(db, current_user, club)
    return await attendance_service.list_meetings(db, club, starts_on, ends_on, sight)


@router.get("/{club_id}/meetings/{meeting_id}", response_model=MeetingDetail)
async def get_meeting(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Every active member on its list (as the roster shows them to the caller) and their
    status."""
    club = await _club_for_reader(db, current_user, club_id)
    sight = await attendance_service.meeting_sight(db, current_user, club)
    meeting = await attendance_service.get_meeting(db, club, meeting_id, sight=sight)
    return await attendance_service.meeting_detail(db, current_user, club, meeting)


@router.patch("/{club_id}/meetings/{meeting_id}", response_model=MeetingOut)
async def update_meeting(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: MeetingUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Only what comes, for the director and the secretary. Moving it (`held_on`) and cancelling
    it (`cancelled`), only while its list is empty; `ministry`, also only for those of them who
    reach the whole club."""
    club, meeting, sight = await _meeting_to_record(db, current_user, club_id, meeting_id)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No hay nada que actualizar")
    if "programme" in changes:
        # Whole lines: `exclude_unset` would also drop a time that did not come.
        changes["programme"] = [line.model_dump() for line in payload.programme]
    await attendance_service.update_meeting(
        db, club=club, meeting=meeting, actor=current_user, sight=sight, changes=changes,
        request=request,
    )
    await db.commit()
    (card,) = await attendance_service.cards(db, [meeting], time_zone=club.time_zone)
    return card


@router.delete("/{club_id}/meetings/{meeting_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_meeting(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """With its plan, and only while its list is empty: for the director and the secretary."""
    club, meeting, sight = await _meeting_to_record(db, current_user, club_id, meeting_id)
    await attendance_service.delete_meeting(
        db, club=club, meeting=meeting, actor=current_user, sight=sight, request=request
    )
    await db.commit()


@router.post("/{club_id}/meetings/{meeting_id}/repeat", response_model=RepeatOut)
async def repeat_meeting(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: RepeatIn,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """A copy every seven days up to `until`, for the director and the secretary. A date that
    already has the same meeting is skipped, and said."""
    club, meeting, sight = await _meeting_to_record(db, current_user, club_id, meeting_id)
    created, skipped = await attendance_service.repeat_meeting(
        db, club=club, meeting=meeting, actor=current_user, sight=sight, until=payload.until,
        request=request,
    )
    await db.commit()
    return RepeatOut(
        created=await attendance_service.cards(db, created, time_zone=club.time_zone),
        skipped=[
            RepeatSkipped(held_on=day, reason=attendance_service.DUPLICATE_SKIP)
            for day in skipped
        ],
    )


@router.put(
    "/{club_id}/meetings/{meeting_id}/units/{unit_id}/plan", response_model=UnitPlanOut
)
async def set_unit_plan(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    unit_id: uuid.UUID,
    payload: UnitPlanIn,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """What the unit works on in that meeting: the director, the secretary or its counselor."""
    club, meeting, sight = await _meeting_to_record(db, current_user, club_id, meeting_id)
    plan = await meeting_plans.set_plan(
        db, club=club, meeting=meeting, unit_id=unit_id, actor=current_user, sight=sight,
        payload=payload, request=request,
    )
    await db.commit()
    return plan


@router.delete(
    "/{club_id}/meetings/{meeting_id}/units/{unit_id}/plan",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def clear_unit_plan(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    unit_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Idempotent: 204 also without a plan."""
    club, meeting, _ = await _meeting_to_record(db, current_user, club_id, meeting_id)
    await meeting_plans.clear_plan(
        db, club=club, meeting=meeting, unit_id=unit_id, actor=current_user, request=request
    )
    await db.commit()


async def _plan_item_out(
    db: AsyncSession, actor: User, club: Organization, meeting: ClubMeeting, item_id: uuid.UUID
) -> PlanItemOut:
    """The item as the detail of the meeting shows it to whoever has just written it. Before the
    commit: once the meeting is unlocked, somebody else may remove it."""
    reading = await attendance_service.reading_scope(db, actor, club)
    (item,) = await meeting_plans.items_of(db, actor, club, meeting, reading, only=item_id)
    return item


@router.post(
    "/{club_id}/meetings/{meeting_id}/plan",
    response_model=PlanItemOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_plan_item(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: PlanItemIn,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """For one unit: the director, the secretary or whoever leads it. For everybody: the
    director and the secretary."""
    club, meeting, sight = await _meeting_to_record(db, current_user, club_id, meeting_id)
    item = await meeting_plans.create_item(
        db, club=club, meeting=meeting, actor=current_user, sight=sight, payload=payload,
        request=request,
    )
    saved = await _plan_item_out(db, current_user, club, meeting, item.id)
    await db.commit()
    return saved


@router.patch("/{club_id}/meetings/{meeting_id}/plan/{plan_item_id}", response_model=PlanItemOut)
async def update_plan_item(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    plan_item_id: uuid.UUID,
    payload: PlanItemUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Only what comes. `position` moves it to that place, and the others make room."""
    club, meeting, sight = await _meeting_to_record(db, current_user, club_id, meeting_id)
    item = await meeting_plans.get_item(db, meeting, plan_item_id)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No hay nada que actualizar")
    await meeting_plans.update_item(
        db, club=club, meeting=meeting, item=item, actor=current_user, sight=sight,
        changes=changes, request=request,
    )
    saved = await _plan_item_out(db, current_user, club, meeting, item.id)
    await db.commit()
    return saved


@router.delete(
    "/{club_id}/meetings/{meeting_id}/plan/{plan_item_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_plan_item(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    plan_item_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    club, meeting, sight = await _meeting_to_record(db, current_user, club_id, meeting_id)
    item = await meeting_plans.get_item(db, meeting, plan_item_id)
    await meeting_plans.delete_item(
        db, club=club, meeting=meeting, item=item, actor=current_user, sight=sight,
        request=request,
    )
    await db.commit()


@router.get(
    "/{club_id}/meetings/{meeting_id}/plan/{plan_item_id}/candidates",
    response_model=PlanCandidates,
)
async def list_plan_candidates(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    plan_item_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Whom a class item with a requirement is for, of those the caller reads, and to whom they
    may sign it now."""
    club = await _club_for_reader(db, current_user, club_id)
    sight = await attendance_service.meeting_sight(db, current_user, club)
    meeting = await attendance_service.get_meeting(db, club, meeting_id, sight=sight)
    item = await meeting_plans.get_item(db, meeting, plan_item_id)
    return await plan_sign.candidates(db, current_user, club, meeting, item)


@router.post(
    "/{club_id}/meetings/{meeting_id}/plan/{plan_item_id}/sign", response_model=PlanSignOut
)
async def sign_plan_item(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    plan_item_id: uuid.UUID,
    payload: PlanSignIn,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Signs the requirement to those present. 200 even when some are not signed: they come in
    `skipped`. Each member signed is told as by the bulk sign of a class."""
    club = await _club_for_reader(db, current_user, club_id)
    await club_classes.require_signer(db, current_user, club)
    sight = await attendance_service.meeting_sight(db, current_user, club)
    meeting = await attendance_service.get_meeting(db, club, meeting_id, sight=sight)
    item = await meeting_plans.get_item(db, meeting, plan_item_id)
    since = utcnow()
    result, signed = await plan_sign.sign_present(
        db, current_user, club, meeting, item, sight, payload, request
    )
    if signed:
        await notifications.queue_block_signed(
            db, background, signed_by_enrollment=signed, since=since
        )
        await db.commit()
    return result


@router.put("/{club_id}/meetings/{meeting_id}/attendance", response_model=MeetingDetail)
async def record_attendance(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: AttendanceUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Replaces the list (within the caller's reach) and keeps the attendance logs — and so
    the XP — in step. Sending the same list twice changes nothing."""
    club, meeting, sight = await _meeting_to_record(db, current_user, club_id, meeting_id)
    await attendance_service.record(
        db,
        club=club,
        meeting=meeting,
        actor=current_user,
        sight=sight,
        entries={entry.membership_id: entry.status for entry in payload.entries},
        request=request,
    )
    await db.commit()
    return await attendance_service.meeting_detail(db, current_user, club, meeting)


@router.put("/{club_id}/meetings/{meeting_id}/sheet", response_model=SheetSaveOut)
async def save_meeting_sheet(
    club_id: uuid.UUID,
    meeting_id: uuid.UUID,
    payload: SheetUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Writes only the members that come. 200 even when some do not enter: they are listed in
    `conflicts` and `rejected`. Sending the same body twice changes nothing."""
    club, meeting, sight = await _meeting_to_record(db, current_user, club_id, meeting_id)
    conflicts, rejected = await attendance_service.save_sheet(
        db,
        club=club,
        meeting=meeting,
        actor=current_user,
        sight=sight,
        entries=payload.entries,
        request=request,
    )
    await db.commit()
    detail = await attendance_service.meeting_detail(db, current_user, club, meeting)
    return SheetSaveOut(**detail.model_dump(), conflicts=conflicts, rejected=rejected)


@router.get("/{club_id}/attendance/summary", response_model=AttendanceSummary)
async def attendance_summary(
    club_id: uuid.UUID,
    starts_on: date | None = Query(None, alias="from"),
    ends_on: date | None = Query(None, alias="to"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Per member: meetings on their list, present and %; per unit: the same. Default: the
    last 90 days."""
    club = await _club_for_reader(db, current_user, club_id)
    return await attendance_service.summary(db, current_user, club, starts_on, ends_on)


@router.get("/{club_id}/service-hours", response_model=ServiceHoursSummary)
async def service_hours_summary(
    club_id: uuid.UUID,
    month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """«Horas» of the club panel: approved service of the month (default: this one) and of the
    year so far, per member and per unit. Totals only; the same readers as the roster."""
    club = await _club_for_reader(db, current_user, club_id)
    return await service_hours.summary(db, current_user, club, month)


# ----------------------------------------------------------------------------
# Meeting sheet settings
# ----------------------------------------------------------------------------
@router.get("/{club_id}/sheet-settings", response_model=SheetSettingsOut)
async def get_sheet_settings(
    club_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    club = await _club_for_reader(db, current_user, club_id)
    current, is_default = await meeting_sheet.settings_of(db, club)
    covered = await meeting_sheet.covered_for(db, club, current)
    return meeting_sheet.as_out(current, is_default, covered)


@router.put("/{club_id}/sheet-settings", response_model=SheetSettingsOut)
async def update_sheet_settings(
    club_id: uuid.UUID,
    payload: SheetSettingsUpdate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """For whoever records the whole club (director and secretary), not a counselor; 403
    `club_wide_only` for a director or a secretary who reaches one ministry."""
    club = await membership_service.get_club(db, club_id)
    if (await attendance_service.recording_scope(db, current_user, club)).units is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, attendance_service.FORBIDDEN)
    await require_club_wide(db, current_user, club)
    saved = await meeting_sheet.update_settings(
        db, club=club, actor=current_user, payload=payload, request=request
    )
    await db.commit()
    return meeting_sheet.as_out(saved, False, await meeting_sheet.covered_for(db, club, saved))


# ----------------------------------------------------------------------------
# 5. Página pública del club
# ----------------------------------------------------------------------------
_HAS_GUARDIAN = exists().where(Guardianship.child_id == User.id).correlate(User)


@router.get("/{club_id}/profile", response_model=ClubPublicProfile)
@limiter.limit("60/minute")
async def public_profile(
    request: Request,
    club_id: uuid.UUID,
    viewer: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Signed-in only (owner, 2026-09-24: the club directory is not public), for an ACTIVE club. Never an e-mail, and never the name of a minor: a
    minor who holds a cargo is simply not listed here (the club still sees them)."""
    club = await db.get(Organization, club_id)
    if club is None or club.type != "club" or club.status != "active":
        raise HTTPException(status.HTTP_404_NOT_FOUND, CLUB_NOT_FOUND)
    profile = (club.metadata_json or {}).get("profile") or {}
    ancestors = (await placement.refs_for(db, [club])).get(club.id, {})

    rows = (
        await db.execute(
            select(ClubOfficer, User, _HAS_GUARDIAN.label("has_guardian"))
            .join(ClubMembership, ClubMembership.id == ClubOfficer.membership_id)
            .join(User, User.id == ClubMembership.user_id)
            .where(
                ClubOfficer.club_id == club.id,
                officer_service.active_condition(),
                ClubMembership.status == "ACTIVE",
                User.status == "ACTIVE",
            )
        )
    ).all()
    officers = sorted(
        (
            (officer, member)
            for officer, member, has_guardian in rows
            if not profile_is_minor(member, has_guardian)
        ),
        key=lambda row: (officer_service.TITLE_ORDER.index(row[0].title), row[1].name),
    )
    active_members = (
        await db.execute(
            select(func.count()).where(
                ClubMembership.club_id == club.id, ClubMembership.status == "ACTIVE"
            )
        )
    ).scalar_one()
    ministries = await ministry_service.list_of(db, club)
    return ClubPublicProfile(
        id=str(club.id),
        name=club.name,
        church=placement.church_name_of(club, ancestors),
        zone=placement.as_ref(ancestors.get(placement.ZONE)),
        association=placement.as_ref(ancestors.get(placement.ASSOCIATION)),
        city=club.city,
        state=club.state,
        country=club.country,
        meeting_day=profile.get("meeting_day"),
        meeting_time=profile.get("meeting_time"),
        contact=profile.get("contact"),
        description=profile.get("description"),
        logo_url=club.logo_url,
        officers=[
            PublicOfficer(title=officer.title, custom_title=officer.custom_title, name=member.name)
            for officer, member in officers
        ],
        active_members=active_members,
        accepts_requests=membership_service.accepts_requests(club),
        ministry=ministries[0] if ministries else None,
        ministries=ministries,
        address=club.address,
        maps_url=club.maps_url,
        latitude=club.latitude,
        longitude=club.longitude,
        time_zone=club.time_zone,
    )


# ----------------------------------------------------------------------------
# 6. Puntuación
# ----------------------------------------------------------------------------
@router.get("/{club_id}/score", response_model=ClubScore)
async def get_score(
    club_id: uuid.UUID,
    season: int | None = Query(None, ge=2000, le=2100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The club's points in a season (calendar year; default: this one), by unit and month.
    For the club — staff and active members — and the hierarchy above it. Staff with a
    ministry read their ministry's; a member, the whole club's."""
    club = await membership_service.get_club(db, club_id)
    if not await can_view_club_score(db, current_user, club):
        raise HTTPException(status.HTTP_403_FORBIDDEN, SCORE_FORBIDDEN)
    reach = await reach_of(db, current_user, club)
    if reach.membership is not None and reach.membership.role == STUDENT:
        reach = None  # the whole club: its score is every member's to read (D10)
    return await club_score.score(db, club, season or utcnow().date().year, reach=reach)
