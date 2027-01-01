"""Agenda del club: repeating a meeting, and the plan of the day.

Spec: docs/superpowers/specs/2026-12-31-agenda-del-club-design.md.
"""
import uuid as uuid_module
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.secretaria import MeetingOut, PlanItemKind, _squeeze_text

MAX_PLACE = 999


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
