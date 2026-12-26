"""The club somebody asked to enter while signing up (C2): checked before the account exists and
stored with it, one row per user, until the e-mail is verified. Nobody is told anything here: a
join request never comes from an unverified e-mail.

Like every service here, `stage` only stages; the caller commits.
"""
import uuid
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Request, status
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Organization, SignupJoinIntent, User
from app.schemas.auth import RegisterRequest
from app.schemas.ministry import MinistryRef
from app.security import INSTRUCTOR, STUDENT, utcnow
from app.services import join_rules, memberships
from app.services.audit import record_audit

# An intent is good for this long; past it, it is ignored and deleted.
INTENT_LIFETIME = timedelta(days=30)

_JOINING_ROLES = (STUDENT, INSTRUCTOR)


@dataclass(frozen=True)
class PlannedJoin:
    """A `join` that passed every check, ready to be stored with the new account."""

    club_id: uuid.UUID
    club_name: str
    ministry: MinistryRef | None
    post: str | None
    guardian_email: str | None
    message: str | None


def _refusal(status_code: int, code: str) -> join_rules.JoinRefused:
    return join_rules.JoinRefused(status_code, code, code)


async def check(db: AsyncSession, payload: RegisterRequest, *, minor: bool) -> PlannedJoin:
    """Every refusal of `payload.join`, in the order of the contract. Writes nothing."""
    join = payload.join
    asks_for_something_else = any(
        value is not None
        for value in (
            payload.invitation_token,
            payload.club,
            payload.club_director_request,
            payload.event_director_request,
        )
    )
    if payload.role not in _JOINING_ROLES or asks_for_something_else:
        raise _refusal(status.HTTP_422_UNPROCESSABLE_ENTITY, join_rules.JOIN_NOT_ALLOWED)
    club = await db.get(Organization, join.club_id)
    if club is None or club.type != memberships.CLUB_TYPE or club.status != "active":
        raise _refusal(status.HTTP_404_NOT_FOUND, join_rules.CLUB_NOT_FOUND)
    if not memberships.accepts_requests(club):
        raise _refusal(status.HTTP_409_CONFLICT, join_rules.CLUB_CLOSED)
    ministry = await join_rules.choose(
        db, club, ministry=join.ministry, post=join.post, minor=minor, strict=True
    )
    # A third party's address: kept only when somebody will have to be asked.
    guardian_email = (payload.guardian_email or "").strip().lower() if minor else ""
    if minor and not guardian_email:
        raise _refusal(status.HTTP_422_UNPROCESSABLE_ENTITY, join_rules.GUARDIAN_EMAIL_REQUIRED)
    return PlannedJoin(
        club_id=club.id,
        club_name=club.name,
        ministry=ministry,
        post=join.post,
        guardian_email=guardian_email or None,
        message=join.message,
    )


async def stage(
    db: AsyncSession, user: User, planned: PlannedJoin, request: Request | None
) -> None:
    """Store the intent of `user`, whose row must already be flushed."""
    # Expired intents hold a third party's address and nothing else would clean them up.
    await db.execute(
        delete(SignupJoinIntent).where(SignupJoinIntent.created_at < utcnow() - INTENT_LIFETIME)
    )
    db.add(
        SignupJoinIntent(
            user_id=user.id,
            club_id=planned.club_id,
            ministry_id=uuid.UUID(planned.ministry.id) if planned.ministry else None,
            requested_post=planned.post,
            guardian_email=planned.guardian_email,
            message=planned.message,
        )
    )
    record_audit(
        db,
        action="SIGNUP_JOIN_INTENT",
        entity_type="USER",
        entity_id=user.id,
        actor=user,
        metadata={
            "club_id": str(planned.club_id),
            "ministry": planned.ministry.slug if planned.ministry else None,
            "post": planned.post,
        },
        request=request,
    )
