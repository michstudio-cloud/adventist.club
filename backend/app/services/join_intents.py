"""The club somebody asked to enter while signing up (C2): checked before the account exists and
stored with it, one row per user, until the e-mail is verified, and turned into a join request then
(C3). Nobody is told anything before that: a join request never comes from an unverified e-mail.
An administrator who verifies the account does the same; one who rejects it discards the intent.

Like every service here, these functions only stage; the caller commits.
"""
import logging
import traceback
import uuid
from dataclasses import dataclass
from datetime import timedelta

from fastapi import BackgroundTasks, Request, status
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Organization, SignupJoinIntent, User
from app.schemas.auth import JoinOutcome, RegisterRequest
from app.schemas.ministry import MinistryRef
from app.security import INSTRUCTOR, STUDENT, utcnow
from app.services import join_rules, memberships, notifications
from app.services import ministries as ministry_service
from app.services.audit import record_audit

logger = logging.getLogger(__name__)

# An intent is good for this long; past it, it is ignored and deleted.
INTENT_LIFETIME = timedelta(days=30)

_JOINING_ROLES = (STUDENT, INSTRUCTOR)

# What the answer may say about a request that was not made; any other refusal is `other`.
_REPORTED_REASONS = (
    join_rules.CLUB_CLOSED,
    join_rules.CLUB_NOT_FOUND,
    join_rules.TOO_MANY_REQUESTS,
    join_rules.RECENT_REJECTION,
    join_rules.ALREADY_MEMBER,
)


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
    if payload.birth_date is None:
        # Without it a minor who does not say so would reach the club as an adult.
        raise _refusal(status.HTTP_422_UNPROCESSABLE_ENTITY, join_rules.BIRTH_DATE_REQUIRED)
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


async def consume(
    db: AsyncSession, background: BackgroundTasks, *, user: User, request: Request | None
) -> JoinOutcome | None:
    """Turn the intent of `user`, whose e-mail has just been verified, into a join request with
    the rules, e-mails and notices of any other. `None` when there was no intent to act on.

    The request is made inside a savepoint: one that cannot be made leaves no trace and sends
    nothing, and never undoes the verification. The intent is deleted either way.
    """
    intent = (
        await db.execute(
            delete(SignupJoinIntent)
            .where(SignupJoinIntent.user_id == user.id)
            .returning(
                SignupJoinIntent.club_id,
                SignupJoinIntent.ministry_id,
                SignupJoinIntent.requested_post,
                SignupJoinIntent.guardian_email,
                SignupJoinIntent.message,
                SignupJoinIntent.created_at,
            )
        )
    ).first()
    if intent is None or intent.created_at < utcnow() - INTENT_LIFETIME:
        return None
    club = await db.get(Organization, intent.club_id)
    # Plain values: a rollback may expire the object.
    club_id, club_name = str(club.id), club.name
    queued = BackgroundTasks()  # its mails leave only if the savepoint holds
    try:
        async with db.begin_nested():
            if user.status != "ACTIVE":
                raise _refusal(status.HTTP_403_FORBIDDEN, join_rules.OTHER)
            refs = await ministry_service.refs_by_id(db, [intent.ministry_id])
            ministry = refs.get(intent.ministry_id)
            membership, consent_token = await memberships.request_to_join(
                db,
                member=user,
                club=club,
                message=intent.message,
                guardian_email=intent.guardian_email,
                confirm_transfer=False,
                request=request,
                ministry=ministry.slug if ministry else None,
                post=intent.requested_post,
                # The club may have changed its ministries since: that never stops the request.
                strict_ministry=False,
            )
            await notifications.queue_join_request(
                db,
                queued,
                membership=membership,
                member=user,
                club=club,
                consent_token=consent_token,
            )
            outcome = JoinOutcome(
                club_id=club_id,
                club_name=club_name,
                membership_id=str(membership.id),
                status=membership.status,
            )
    except Exception as exc:
        reason = join_rules.OTHER
        if isinstance(exc, join_rules.JoinRefused):
            if exc.reason in _REPORTED_REASONS:
                reason = exc.reason
        else:
            # Its type and where, never its text: a database error carries the guardian's address.
            frame = traceback.extract_tb(exc.__traceback__)[-1]
            logger.warning(
                "Sign-up join to club %s failed: %s at %s:%s",
                club_id,
                type(exc).__name__,
                frame.filename,
                frame.lineno,
            )
    else:
        background.tasks.extend(queued.tasks)
        return outcome
    record_audit(
        db,
        action="SIGNUP_JOIN_FAILED",
        entity_type="USER",
        entity_id=user.id,
        actor=user,
        metadata={"club_id": club_id, "reason": reason},
        request=request,
    )
    return JoinOutcome(
        club_id=club_id, club_name=club_name, membership_id=None, status="FAILED", reason=reason
    )


async def follow_admin_decision(
    db: AsyncSession,
    background: BackgroundTasks,
    *,
    user: User,
    previous_status: str,
    actor: User,
    request: Request | None,
) -> None:
    """An administrator set the `verification_status` of `user`: act on the intent as the
    e-mail link would. Called before the commit, with the new status already on `user`."""
    if user.verification_status == "VERIFIED" and previous_status != "VERIFIED":
        # No `request`: its audit rows are the member's, and the address is the administrator's.
        await consume(db, background, user=user, request=None)
    elif user.verification_status == "REJECTED":
        await _discard(db, user=user, actor=actor, request=request)


async def _discard(
    db: AsyncSession, *, user: User, actor: User, request: Request | None
) -> None:
    """Delete the intent of a rejected account: it may hold a third party's address."""
    club_id = await db.scalar(
        delete(SignupJoinIntent)
        .where(SignupJoinIntent.user_id == user.id)
        .returning(SignupJoinIntent.club_id)
    )
    if club_id is None:
        return
    record_audit(
        db,
        action="SIGNUP_JOIN_DISCARDED",
        entity_type="USER",
        entity_id=user.id,
        actor=actor,
        metadata={"club_id": str(club_id)},
        request=request,
    )
