"""The meeting sheet: its rules and each club's settings for it.

A settings dict is `{"points_enabled", "punctuality_points", "marks": [{"key", "label",
"points", "requires_attendance", "enabled"}]}`. A meeting keeps a frozen copy of it (`freeze`),
and points are always computed here from that copy: the client never sends them.

The first half is pure (no database); the second reads and writes `club_sheet_settings`.
"""
import secrets
from collections.abc import Callable, Iterable

from fastapi import HTTPException, Request, status
from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ClubMeeting, ClubSheetSettings, Organization, User
from app.schemas.secretaria import MAX_MARKS, SheetSettingsOut, SheetSettingsUpdate
from app.security import utcnow
from app.services import ministries as ministry_service
from app.services import xp
from app.services.audit import record_audit

UNIFORM = "uniforme"
# The built-in marks: (key, label, points, requires_attendance). A club may rename, revalue or
# switch them off, never remove them nor change whether they ask to have attended.
_RESERVED = (
    (UNIFORM, "Uniforme", 2, True),
    ("biblia", "Biblia", 2, True),
    ("cuota", "Cuota", 0, False),
)
RESERVED_KEYS = tuple(key for key, *_ in _RESERVED)
_RESERVED_REQUIRES = {key: requires for key, _, _, requires in _RESERVED}

MAX_MARK_POINTS = 10
MAX_MEETING_POINTS = 20
WEEKLY_SHEET_CAP = 50
DEFAULT_PUNCTUALITY_POINTS = 2
# The copy of the meetings older than the sheet (migration 036): no points and no marks.
LEGACY_SHEET = {
    "v": 1, "legacy": True, "points_enabled": False, "punctuality_points": 0, "marks": [],
}
PRESENT = "PRESENT"
ATTENDED = (PRESENT, "LATE")

SETTINGS_ENTITY = "CLUB"
SETTINGS_ACTION = "CLUB_SHEET_UPDATE"
# A club whose principal ministry is this one starts with points off (its manual advises so).
NO_POINTS_MINISTRY = "adventurers"

# Error details the frontend reads as codes.
POINTS_OVER_LIMIT = "sheet_points_over_limit"
TOO_MANY_MARKS = "sheet_too_many_marks"
RESERVED_MARK_MISSING = "sheet_reserved_mark_missing"
UNKNOWN_MARK = "sheet_unknown_mark"
DUPLICATE_LABEL = "sheet_duplicate_label"


# ----------------------------------------------------------------------------
# Pure rules
# ----------------------------------------------------------------------------
def default_settings(adventurers: bool) -> dict:
    return {
        "points_enabled": not adventurers,
        "punctuality_points": DEFAULT_PUNCTUALITY_POINTS,
        "marks": [
            {"key": key, "label": label, "points": points,
             "requires_attendance": requires, "enabled": True}
            for key, label, points, requires in _RESERVED
        ],
    }


def validate_settings(settings: dict) -> None:
    """The limits of a whole configuration. Raises `ValueError(<contract code>)`."""
    marks = settings["marks"]
    if len(marks) > MAX_MARKS:
        raise ValueError(TOO_MANY_MARKS)
    labels = [" ".join(mark["label"].split()).casefold() for mark in marks]
    if len(labels) != len(set(labels)):
        raise ValueError(DUPLICATE_LABEL)
    enabled = sum(mark["points"] for mark in marks if mark["enabled"])
    if settings["punctuality_points"] + enabled > MAX_MEETING_POINTS:
        raise ValueError(POINTS_OVER_LIMIT)


def merge_marks(
    current: list[dict], incoming: list[dict], new_key: Callable[[], str]
) -> list[dict]:
    """The club's new list of marks: `incoming` IS the new state. A mark without a key is a new
    one; a key must be reserved or one the club already has. `requires_attendance` not sent
    keeps the current value (a new mark asks to have attended)."""
    known = {mark["key"]: mark for mark in current}
    merged = []
    for mark in incoming:
        key = mark.get("key")
        if key is None:
            key = new_key()
        elif key not in known and key not in RESERVED_KEYS:
            raise ValueError(UNKNOWN_MARK)
        requires = _RESERVED_REQUIRES.get(key, mark.get("requires_attendance"))
        if requires is None:
            requires = known.get(key, {}).get("requires_attendance", True)
        merged.append({
            "key": key, "label": mark["label"], "points": mark["points"],
            "requires_attendance": requires, "enabled": mark["enabled"],
        })
    if not set(RESERVED_KEYS) <= {mark["key"] for mark in merged}:
        raise ValueError(RESERVED_MARK_MISSING)
    return merged


def freeze(settings: dict) -> dict:
    """The copy a meeting keeps: only the enabled marks."""
    return {
        "v": 1,
        "legacy": False,
        "points_enabled": settings["points_enabled"],
        "punctuality_points": settings["punctuality_points"],
        "marks": [
            {name: value for name, value in mark.items() if name != "enabled"}
            for mark in settings["marks"]
            if mark["enabled"]
        ],
    }


def row_points(sheet: dict, status: str, marks: Iterable[str]) -> tuple[list[str], int, int]:
    """One row of a frozen sheet -> (marks that stay, in the sheet's order; points;
    conduct_points), before the weekly cap. `KeyError` for a mark the sheet does not have."""
    wanted = set(marks)
    unknown = wanted - {mark["key"] for mark in sheet["marks"]}
    if unknown:
        raise KeyError(min(unknown))
    attended = status in ATTENDED
    kept = [
        mark for mark in sheet["marks"]
        if mark["key"] in wanted and (attended or not mark["requires_attendance"])
    ]
    keys = [mark["key"] for mark in kept]
    if not sheet["points_enabled"]:
        return keys, 0, 0
    punctuality = sheet["punctuality_points"] if status == PRESENT else 0
    points = punctuality + sum(mark["points"] for mark in kept)
    conduct = punctuality + sum(mark["points"] for mark in kept if mark["key"] == UNIFORM)
    return keys, points, conduct


# What one row says: its status and its marks.
Entry = tuple[str, frozenset[str]]


def decide(current: Entry | None, wanted: Entry, base: Entry | None, has_base: bool) -> str:
    """What to do with one entry: "unchanged", "apply" or "conflict". `base` is what the client
    was looking at (None = no row); `wanted` comes without the marks its status drops."""
    if current == wanted:
        return "unchanged"
    if not has_base or current == base:
        return "apply"
    return "conflict"


def covered_categories(settings: dict) -> list[str]:
    """The manual point categories a sheet with these settings gives (see `covered_for`)."""
    if not settings["points_enabled"]:
        return []
    covered = []
    if settings["punctuality_points"] > 0:
        covered.append("puntualidad")
    if any(
        mark["key"] == UNIFORM and mark["enabled"] and mark["points"] > 0
        for mark in settings["marks"]
    ):
        covered.append("uniforme")
    return covered


# ----------------------------------------------------------------------------
# The club's settings
# ----------------------------------------------------------------------------
async def settings_of(db: AsyncSession, club: Organization) -> tuple[dict, bool]:
    """-> (the settings in force, is_default). Columns, not the ORM row: an upsert of this same
    session must be seen."""
    row = (
        await db.execute(
            select(
                ClubSheetSettings.points_enabled,
                ClubSheetSettings.punctuality_points,
                ClubSheetSettings.marks,
            ).where(ClubSheetSettings.club_id == club.id)
        )
    ).one_or_none()
    if row is not None:
        return dict(row._mapping), False
    ministries = await ministry_service.list_of(db, club)
    adventurers = bool(ministries) and ministries[0].slug == NO_POINTS_MINISTRY
    return default_settings(adventurers), True


async def covered_for(db: AsyncSession, club: Organization, club_settings: dict) -> list[str]:
    """The manual point categories refused in this club. None until it has saved a sheet with
    points (one meeting frozen, not legacy and with points on): a club that still uses the
    previous app has no other way to give them."""
    covered = covered_categories(club_settings)
    if not covered:
        return []
    uses_the_sheet = select(
        exists().where(
            ClubMeeting.club_id == club.id,
            ClubMeeting.sheet.contains({"legacy": False, "points_enabled": True}),
        )
    )
    return covered if (await db.execute(uses_the_sheet)).scalar_one() else []


async def update_settings(
    db: AsyncSession,
    *,
    club: Organization,
    actor: User,
    payload: SheetSettingsUpdate,
    request: Request | None,
) -> dict:
    """Validates, saves and audits the club's settings. 422 with the contract's code."""
    before, _ = await settings_of(db, club)
    try:
        after = {
            "points_enabled": payload.points_enabled,
            "punctuality_points": payload.punctuality_points,
            "marks": merge_marks(
                before["marks"],
                [mark.model_dump() for mark in payload.marks],
                lambda: f"m-{secrets.token_hex(4)}",
            ),
        }
        validate_settings(after)
    except ValueError as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(error)) from error

    values = {**after, "updated_at": utcnow(), "updated_by": actor.id}
    await db.execute(
        pg_insert(ClubSheetSettings)
        .values(club_id=club.id, **values)
        .on_conflict_do_update(index_elements=[ClubSheetSettings.club_id], set_=values)
    )
    record_audit(
        db,
        action=SETTINGS_ACTION,
        entity_type=SETTINGS_ENTITY,
        entity_id=club.id,
        actor=actor,
        metadata={"before": before, "after": after},
        request=request,
    )
    return after


def as_out(settings: dict, is_default: bool, covered: list[str]) -> SheetSettingsOut:
    return SheetSettingsOut(
        points_enabled=settings["points_enabled"],
        punctuality_points=settings["punctuality_points"],
        marks=[{**mark, "reserved": mark["key"] in RESERVED_KEYS} for mark in settings["marks"]],
        attendance_points=xp.XP_ATTENDANCE,
        max_marks=MAX_MARKS,
        max_mark_points=MAX_MARK_POINTS,
        max_meeting_points=MAX_MEETING_POINTS,
        weekly_cap=WEEKLY_SHEET_CAP,
        covered_categories=covered,
        is_default=is_default,
    )
