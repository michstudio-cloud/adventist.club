"""Agenda del club: repeating a meeting, the plan of the day, and the agenda of a person.

Spec: docs/superpowers/specs/2026-12-31-agenda-del-club-design.md.
"""
import uuid as uuid_module
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.ministry import MinistryRef
from app.schemas.secretaria import (
    AttendanceStatus,
    MeetingOut,
    PlanHonorRef,
    PlanItemKind,
    PlanRef,
    ProgrammeLine,
    _squeeze_text,
)
from app.schemas.unit import UnitRef

MAX_PLACE = 999
MAX_SIGNED = 500

PlanSkipReason = Literal[
    # Those of the bulk sign of a class (`SignSkipReason`).
    "not_found", "out_of_reach", "own_enrollment", "closed", "already_complete", "hours_only",
    "not_present", "not_enrolled", "not_allowed",
]


class RepeatIn(BaseModel):
    """The last day a weekly copy may fall on."""

    until: date

    model_config = {"extra": "forbid"}


class RepeatSkipped(BaseModel):
    held_on: date
    reason: Literal["duplicate_meeting"]


class RepeatOut(BaseModel):
    created: list[MeetingOut]
    skipped: list[RepeatSkipped]


class PlanItemIn(BaseModel):
    """One item of the plan of a meeting. Which fields go with each `kind` is for the service to
    say (`plan_item_shape`)."""

    # Always said: null = for everybody on the list of the meeting.
    unit_id: uuid_module.UUID | None
    kind: PlanItemKind
    program_id: uuid_module.UUID | None = None
    requirement_id: uuid_module.UUID | None = None
    honor_id: uuid_module.UUID | None = None
    note: str | None = Field(default=None, max_length=200)
    # Its place among the items of the meeting, 1 = the first; without one, the last.
    position: int | None = Field(default=None, ge=1, le=MAX_PLACE)

    model_config = {"extra": "forbid"}

    _clean = field_validator("note", mode="before")(_squeeze_text)


class PlanItemUpdate(BaseModel):
    """Only what comes changes."""

    unit_id: uuid_module.UUID | None = None
    # Defaults that are never read (`exclude_unset`): a null kind or place is refused.
    kind: PlanItemKind = Field(default=None)
    program_id: uuid_module.UUID | None = None
    requirement_id: uuid_module.UUID | None = None
    honor_id: uuid_module.UUID | None = None
    note: str | None = Field(default=None, max_length=200)
    position: int = Field(default=None, ge=1, le=MAX_PLACE)

    model_config = {"extra": "forbid"}

    _clean = field_validator("note", mode="before")(_squeeze_text)


# ----------------------------------------------------------------------------
# Signing the requirement of an item to those present
# ----------------------------------------------------------------------------
class PlanCandidate(BaseModel):
    """One member an item is for, and whether whoever asks may sign it to them now."""

    membership_id: str
    name: str
    unit: UnitRef | None = None
    # Their row on the list of the meeting; null without one.
    attendance: AttendanceStatus | None = None
    state: Literal["ready", "done", "not_present", "not_enrolled", "not_allowed"]


class PlanCandidates(BaseModel):
    members: list[PlanCandidate]


class PlanSignIn(BaseModel):
    """Without `membership_ids`: everybody who is ready."""

    membership_ids: list[uuid_module.UUID] | None = Field(
        default=None, min_length=1, max_length=MAX_SIGNED
    )
    note: str | None = Field(default=None, max_length=200)

    model_config = {"extra": "forbid"}

    _clean = field_validator("note", mode="before")(_squeeze_text)

    @field_validator("membership_ids")
    @classmethod
    def _unique_members(cls, value: list[uuid_module.UUID] | None):
        if value is not None and len(value) != len(set(value)):
            raise ValueError("Cada miembro aparece una sola vez")
        return value


class PlanSkipped(BaseModel):
    membership_id: str
    reason: PlanSkipReason


class PlanSignOut(BaseModel):
    signed: int
    skipped: list[PlanSkipped]


# ----------------------------------------------------------------------------
# The agenda of a person. Members and guardians read it: nothing of the staff's goes in.
# ----------------------------------------------------------------------------
class AgendaClub(BaseModel):
    id: str
    name: str
    # null until the direction of the club sets it.
    time_zone: str | None = None


class AgendaRequirement(BaseModel):
    id: str
    label: str
    # In the language asked for, when it is written in it. Empty when it is written in none.
    text: str


class AgendaPlanItem(BaseModel):
    """One item for the person: for everybody, or for a unit of theirs."""

    id: str
    kind: PlanItemKind
    scope: Literal["all", "unit"]
    unit: UnitRef | None = None
    program: PlanRef | None = None
    requirement: AgendaRequirement | None = None
    honor: PlanHonorRef | None = None
    note: str | None = None
    # Their live card of the class, and whether they have that requirement complete.
    enrollment_id: str | None = None
    done: bool


class AgendaEntry(BaseModel):
    """One meeting, as those it is for see it."""

    id: str
    held_on: date
    ends_on: date | None = None
    # Hours of the club's clock, "HH:MM".
    starts_at: str | None = None
    ends_at: str | None = None
    kind: str
    title: str | None = None
    place: str | None = None
    bring: str | None = None
    programme: list[ProgrammeLine] = []
    # null = a meeting of the whole club.
    ministry: MinistryRef | None = None
    cancelled: bool
    cancel_reason: str | None = None
    updated_at: datetime
    plan: list[AgendaPlanItem]


class AgendaOut(BaseModel):
    club: AgendaClub
    entries: list[AgendaEntry]


class FeedOut(BaseModel):
    """The private link of a person's calendar. Whoever has it reads the calendar."""

    url: str
    created_at: datetime
