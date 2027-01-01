"""Agenda del club: repeating a meeting.

Spec: docs/superpowers/specs/2026-12-31-agenda-del-club-design.md.
"""
from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.schemas.secretaria import MeetingOut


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
