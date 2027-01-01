"""Bloque H — Secretaría del club: cargos, reuniones, asistencia, página pública y puntuación.

Spec: docs/superpowers/specs/2026-09-23-secretaria-club.md. Nothing here carries an e-mail,
a birth date or a guardian: the roster's privacy rules (spec E §7) hold for every row.
"""
import uuid as uuid_module
from datetime import date, datetime
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.ministry import MINISTRY_SLUG_PATTERN, MinistryRef
from app.schemas.org import OrgRef
from app.schemas.unit import UnitRef

OfficerTitle = Literal[
    "DIRECTOR", "SUBDIRECTOR", "SECRETARIO", "TESORERO", "CAPELLAN", "CONSEJERO", "INSTRUCTOR", "OTRO"
]
OTHER_TITLE = "OTRO"
# Born only by invitation, so no request names it.
JA_TITLE = "DIRECTOR_JA"
TITLE_CODES = frozenset((*get_args(OfficerTitle), JA_TITLE))
MeetingKind = Literal["REUNION", "CAMPAMENTO", "SERVICIO", "OTRO"]
AttendanceStatus = Literal["PRESENT", "LATE", "ABSENT", "JUSTIFIED"]
MAX_ENTRIES = 500
MAX_MARKS = 6
# The key of a mark, as a client sends it.
MarkKey = Annotated[str, Field(max_length=40)]
MAX_PROGRAMME_LINES = 20
# An hour of the club's clock, "HH:MM".
CLOCK_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"

CUSTOM_TITLE_RULE = "custom_title sólo se usa con el cargo OTRO, que siempre lo necesita"
CUSTOM_TITLE_IS_A_CODE = "custom_title no puede ser el nombre de otro cargo"


def _squeeze(value: str | None) -> str | None:
    if value is None:
        return None
    value = " ".join(value.split())
    return value or None


def _squeeze_text(value):
    """`_squeeze` before validation: what is not text is left for the type to refuse."""
    return _squeeze(value) if isinstance(value, str) else value


def _trim_lines(value):
    """A text of several lines: trimmed at both ends, its line breaks as they came."""
    if not isinstance(value, str):
        return value
    return value.replace("\r\n", "\n").strip() or None


def _free_title(value: str | None) -> str | None:
    """The free text of OTRO, which never reads as a title code: the pills carry both."""
    value = _squeeze(value)
    if value is not None and value.upper() in TITLE_CODES:
        raise ValueError(CUSTOM_TITLE_IS_A_CODE)
    return value


# ----------------------------------------------------------------------------
# 1. Cargos
# ----------------------------------------------------------------------------
class OfficerCreate(BaseModel):
    membership_id: uuid_module.UUID
    title: OfficerTitle
    custom_title: str | None = Field(default=None, max_length=60)
    since: date | None = None

    model_config = {"extra": "forbid"}

    _clean = field_validator("custom_title", mode="before")(_free_title)

    @model_validator(mode="after")
    def _custom_title_only_with_other(self):
        if (self.title == OTHER_TITLE) != (self.custom_title is not None):
            raise ValueError(CUSTOM_TITLE_RULE)
        return self


class OfficerUpdate(BaseModel):
    until: date | None = None
    custom_title: str | None = Field(default=None, max_length=60)

    model_config = {"extra": "forbid"}

    _clean = field_validator("custom_title", mode="before")(_free_title)


class OfficerOut(BaseModel):
    id: str
    club_id: str
    membership_id: str
    user_id: str
    name: str
    title: str
    custom_title: str | None = None
    since: date
    until: date | None = None
    active: bool


class PublicOfficer(BaseModel):
    """What the internet sees of a cargo: the title and the name, never an e-mail."""

    title: str
    custom_title: str | None = None
    name: str


# ----------------------------------------------------------------------------
# 2. Reuniones y asistencia
# ----------------------------------------------------------------------------
class ProgrammeLine(BaseModel):
    """One line of a meeting's programme."""

    time: str | None = Field(default=None, pattern=CLOCK_PATTERN)
    title: str = Field(min_length=1, max_length=80)

    model_config = {"extra": "forbid"}

    _clean = field_validator("title", mode="before")(_squeeze_text)


class MeetingCreate(BaseModel):
    held_on: date
    kind: MeetingKind = "REUNION"
    title: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=500)
    programme: list[ProgrammeLine] = Field(default_factory=list, max_length=MAX_PROGRAMME_LINES)
    # A slug; without one, the meeting is born in the creator's ministry, if they have only one.
    ministry: str | None = Field(default=None, pattern=MINISTRY_SLUG_PATTERN)
    starts_at: str | None = Field(default=None, pattern=CLOCK_PATTERN)
    ends_at: str | None = Field(default=None, pattern=CLOCK_PATTERN)
    # The last day of an outing of several.
    ends_on: date | None = None
    place: str | None = Field(default=None, max_length=160)
    bring: str | None = Field(default=None, max_length=500)

    model_config = {"extra": "forbid"}

    _clean = field_validator("title", "notes", mode="before")(_squeeze)
    _clean_place = field_validator("place", mode="before")(_squeeze_text)
    _clean_bring = field_validator("bring", mode="before")(_trim_lines)


class MeetingUpdate(BaseModel):
    """Only what comes changes. A null empties what may be empty; the programme is emptied with
    an empty list. A null `starts_at` also empties `ends_at`. A null `ministry` makes it a
    meeting of the whole club."""

    title: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=500)
    programme: list[ProgrammeLine] = Field(default_factory=list, max_length=MAX_PROGRAMME_LINES)
    ministry: str | None = Field(default=None, pattern=MINISTRY_SLUG_PATTERN)
    # A default that is never read (`exclude_unset`): a null date is refused.
    held_on: date = Field(default=None)
    starts_at: str | None = Field(default=None, pattern=CLOCK_PATTERN)
    ends_at: str | None = Field(default=None, pattern=CLOCK_PATTERN)
    ends_on: date | None = None
    place: str | None = Field(default=None, max_length=160)
    bring: str | None = Field(default=None, max_length=500)
    cancelled: bool = False
    cancel_reason: str | None = Field(default=None, max_length=200)

    model_config = {"extra": "forbid"}

    _clean = field_validator("title", "notes", "place", "cancel_reason", mode="before")(
        _squeeze_text
    )
    _clean_bring = field_validator("bring", mode="before")(_trim_lines)


class MeetingCounts(BaseModel):
    present: int = 0
    late: int = 0
    absent: int = 0
    justified: int = 0


class MeetingOut(BaseModel):
    id: str
    club_id: str
    held_on: date
    kind: str
    title: str | None = None
    notes: str | None = None
    created_at: datetime
    counts: MeetingCounts
    programme: list[ProgrammeLine] = []
    # null = a meeting of the whole club.
    ministry: MinistryRef | None = None
    # Hours of the club's clock, "HH:MM".
    starts_at: str | None = None
    ends_at: str | None = None
    ends_on: date | None = None
    place: str | None = None
    bring: str | None = None
    cancelled_at: datetime | None = None
    cancel_reason: str | None = None
    updated_at: datetime
    # The club's; null until its direction sets it.
    time_zone: str | None = None


class MeetingSheetMark(BaseModel):
    key: str
    label: str
    points: int
    requires_attendance: bool


class MeetingSheet(BaseModel):
    """The sheet of one meeting: its frozen copy, or the club's settings in force until the
    first save freezes them."""

    points_enabled: bool
    punctuality_points: int
    attendance_points: int
    marks: list[MeetingSheetMark]
    frozen: bool
    legacy: bool


class UnitPoints(BaseModel):
    """`unit_id` and `name` are null for the rows without a unit."""

    unit_id: str | None = None
    name: str | None = None
    points: int


class UnitPlanIn(BaseModel):
    """What one unit works on in one meeting: a class, maybe one of its requirements."""

    program_id: uuid_module.UUID
    requirement_id: uuid_module.UUID | None = None
    note: str | None = Field(default=None, max_length=120)

    model_config = {"extra": "forbid"}

    _clean = field_validator("note", mode="before")(_squeeze_text)


class UnitPlanOut(BaseModel):
    unit_id: str
    program_id: str
    program_name: str
    requirement_id: str | None = None
    requirement_label: str | None = None
    note: str | None = None
    signed: int
    members: int


PlanItemKind = Literal["CLASS", "HONOR", "NOTE"]


class PlanRef(BaseModel):
    id: str
    name: str


class PlanRequirementRef(BaseModel):
    id: str
    label: str


class PlanHonorRef(BaseModel):
    id: str
    slug: str
    name: str
    image_url: str | None = None


class PlanItemOut(BaseModel):
    """One item of the plan of a meeting, as whoever asks sees it. `members`, `signed` and
    `ready` count only for a class with a requirement, and only whom they read."""

    id: str
    kind: PlanItemKind
    # null = for everybody on the list of the meeting.
    unit: UnitRef | None = None
    program: PlanRef | None = None
    requirement: PlanRequirementRef | None = None
    honor: PlanHonorRef | None = None
    note: str | None = None
    position: int
    members: int
    signed: int
    # How many can have it signed now.
    ready: int
    can_edit: bool
    can_sign: bool


class MeetingAttendee(BaseModel):
    membership_id: str
    user_id: str
    name: str
    unit: UnitRef | None = None
    status: AttendanceStatus | None = None
    marks: list[str] = []
    # On top of the points for attending.
    points: int = 0
    recorded_by_name: str | None = None
    recorded_at: datetime | None = None
    # Whether whoever asks may save this member's entry.
    editable: bool


class MeetingDetail(MeetingOut):
    attendees: list[MeetingAttendee]
    sheet: MeetingSheet
    unit_points: list[UnitPoints]
    # The first class of each unit: what the previous app reads.
    plans: list[UnitPlanOut] = []
    plan_items: list[PlanItemOut] = []


def _one_entry_per_member(entries: list) -> None:
    ids = [entry.membership_id for entry in entries]
    if len(ids) != len(set(ids)):
        raise ValueError("Cada miembro aparece una sola vez en la lista")


class PersonMeeting(BaseModel):
    meeting_id: str
    held_on: date
    title: str | None
    status: AttendanceStatus


class PersonAttendanceTotals(BaseModel):
    present: int
    late: int
    absent: int
    justified: int


class PersonAttendance(BaseModel):
    """One person's lists in one club, newest first."""

    meetings: list[PersonMeeting]
    totals: PersonAttendanceTotals
    pct: float | None


class AttendanceEntry(BaseModel):
    membership_id: uuid_module.UUID
    status: AttendanceStatus

    model_config = {"extra": "forbid"}


class AttendanceUpdate(BaseModel):
    """The whole list of the meeting (within what the caller may record): it REPLACES it."""

    entries: list[AttendanceEntry] = Field(default_factory=list, max_length=MAX_ENTRIES)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _unique_members(self):
        _one_entry_per_member(self.entries)
        return self


class SheetBase(BaseModel):
    """What one row of the sheet says: what the client was looking at, or what there is now."""

    status: AttendanceStatus
    marks: list[MarkKey] = Field(max_length=MAX_MARKS)

    model_config = {"extra": "forbid"}


class SheetEntry(BaseModel):
    """`base` null says «I saw no row»; without the key at all, the entry is written over
    whatever there is. Tell them apart with `"base" in entry.model_fields_set`."""

    membership_id: uuid_module.UUID
    status: AttendanceStatus
    marks: list[MarkKey] = Field(max_length=MAX_MARKS)
    base: SheetBase | None = None

    model_config = {"extra": "forbid"}

    @field_validator("marks")
    @classmethod
    def _unique_marks(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Cada marca aparece una sola vez en la entrada")
        return value


class SheetUpdate(BaseModel):
    """Only the members that come are written; nobody leaves the sheet for not coming."""

    entries: list[SheetEntry] = Field(max_length=MAX_ENTRIES)

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _unique_members(self):
        _one_entry_per_member(self.entries)
        return self


class SheetConflict(BaseModel):
    """An entry not written: the row is neither what the client saw nor what it asks for.
    `current` is null when there is no row any more."""

    membership_id: str
    current: SheetBase | None = None
    recorded_by_name: str | None = None
    recorded_at: datetime | None = None


class SheetRejected(BaseModel):
    membership_id: str
    reason: Literal[
        "not_found", "own_entry", "not_active", "outside_unit", "minor_without_letter",
        "unknown_mark",
    ]


class SheetSaveOut(MeetingDetail):
    conflicts: list[SheetConflict]
    rejected: list[SheetRejected]


class AttendanceSummaryMember(BaseModel):
    membership_id: str
    user_id: str
    name: str
    unit_id: str | None = None
    meetings: int
    present: int
    pct: float | None = None


class AttendanceSummaryUnit(BaseModel):
    unit_id: str
    name: str
    meetings: int
    present: int
    pct: float | None = None


class AttendanceSummary(BaseModel):
    starts_on: date
    ends_on: date
    meetings: int
    members: list[AttendanceSummaryMember]
    units: list[AttendanceSummaryUnit]


class ServiceHoursMember(BaseModel):
    """Totals only: never the description or the place (where a minor was, and when)."""

    membership_id: str
    user_id: str
    name: str
    unit_id: str | None = None
    service_month: float
    service_year: float
    attendance_month: float
    # Service logs of this member still waiting for a decision (any date).
    pending: int


class ServiceHoursUnit(BaseModel):
    unit_id: str
    name: str
    members: int
    service_month: float


class ServiceHoursSummary(BaseModel):
    month: str
    starts_on: date
    ends_on: date
    service_month: float
    members: list[ServiceHoursMember]
    units: list[ServiceHoursUnit]


# ----------------------------------------------------------------------------
# Meeting sheet settings (the limits live in app/services/meeting_sheet.py)
# ----------------------------------------------------------------------------
class SheetMark(MeetingSheetMark):
    enabled: bool
    reserved: bool


class SheetMarkIn(BaseModel):
    """Without `key` it is a new mark."""

    key: str | None = None
    label: str = Field(min_length=1, max_length=24)
    points: int = Field(ge=0, le=10)
    requires_attendance: bool | None = None
    enabled: bool

    model_config = {"extra": "forbid"}

    _clean = field_validator("label", mode="before")(_squeeze_text)


class SheetSettingsUpdate(BaseModel):
    """The whole configuration: `marks` IS the new list. Its size is checked by the service,
    which answers with the code the web app reads."""

    points_enabled: bool
    punctuality_points: int = Field(ge=0, le=10)
    marks: list[SheetMarkIn]

    model_config = {"extra": "forbid"}

    @model_validator(mode="after")
    def _one_entry_per_mark(self):
        keys = [mark.key for mark in self.marks if mark.key is not None]
        if len(keys) != len(set(keys)):
            raise ValueError("Cada marca aparece una sola vez en la lista")
        return self


class SheetSettingsOut(BaseModel):
    points_enabled: bool
    punctuality_points: int
    marks: list[SheetMark]
    attendance_points: int
    max_marks: int
    max_mark_points: int
    max_meeting_points: int
    weekly_cap: int
    covered_categories: list[str]
    is_default: bool


# ----------------------------------------------------------------------------
# 3. Nómina
# ----------------------------------------------------------------------------
class Completeness(BaseModel):
    """Flags, never the data: whether the record is complete."""

    birth_date: bool
    consent: bool
    guardian: bool
    email_verified: bool


# ----------------------------------------------------------------------------
# 5. Página pública del club
# ----------------------------------------------------------------------------
class ClubPublicProfile(BaseModel):
    id: str
    name: str
    church: str | None = None
    zone: OrgRef | None = None
    association: OrgRef | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    meeting_day: str | None = None
    meeting_time: str | None = None
    contact: str | None = None
    description: str | None = None
    logo_url: str | None = None
    officers: list[PublicOfficer]
    active_members: int
    accepts_requests: bool
    # Conquistadores, Aventureros or Guías Mayores; None while the club declares none.
    # Since 022 it is the principal one; `ministries` lists them all, principal first.
    ministry: MinistryRef | None = None
    ministries: list[MinistryRef] = []
    # 022: where the club meets (public, like the pin of `/clubs`) as Google Places named it.
    address: str | None = None
    maps_url: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    # 042: the IANA zone of the hours of its meetings; None until the direction sets it.
    time_zone: str | None = None


# ----------------------------------------------------------------------------
# 6. Puntuación
# ----------------------------------------------------------------------------
class ScoreBySource(BaseModel):
    awards: int
    attendance: int
    badges: int


class ScoreUnit(BaseModel):
    unit_id: str | None = None
    name: str | None = None
    total: int


class ScoreMonth(BaseModel):
    month: str
    total: int


class ClubScore(BaseModel):
    club_id: str
    season: int
    total: int
    by_source: ScoreBySource
    units: list[ScoreUnit]
    months: list[ScoreMonth]
