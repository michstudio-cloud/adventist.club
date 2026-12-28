"""The rules of asking to join a club that registering and `POST /memberships/requests` share:
the codes of a refusal and the one choice of ministry and post.

A ministry is a fact about the membership; a post (`requested_post`) is only a hint for whoever
approves. Neither grants a role. This module never imports `memberships`, which imports it.
"""
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Organization
from app.schemas.ministry import MinistryRef
from app.services import ministries as ministry_service

CLUB_NOT_FOUND = "club_not_found"
CLUB_CLOSED = "club_closed"
BIRTH_DATE_REQUIRED = "birth_date_required"
MINISTRY_NOT_IN_CLUB = "ministry_not_in_club"
MINISTRY_REQUIRED = "ministry_required"
POST_NOT_FOR_MINORS = "post_not_for_minors"
GUARDIAN_EMAIL_REQUIRED = "guardian_email_required"
JOIN_NOT_ALLOWED = "join_not_allowed"

TOO_MANY_REQUESTS = "too_many_requests"
RECENT_REJECTION = "recent_rejection"
ALREADY_MEMBER = "already_member"
OTHER = "other"


class JoinRefused(HTTPException):
    """A refusal to join: the answer a route gives (`detail`) and the code of why (`reason`),
    for whoever asks on somebody's behalf and has to report it."""

    def __init__(self, status_code: int, detail: str, reason: str):
        super().__init__(status_code, detail)
        self.reason = reason


def _invalid(code: str) -> JoinRefused:
    return JoinRefused(status.HTTP_422_UNPROCESSABLE_ENTITY, code, code)


def _named(offered: list[MinistryRef], slug: str) -> MinistryRef | None:
    return next((ref for ref in offered if ref.slug == slug), None)


async def club_ministry(db: AsyncSession, club: Organization, slug: str) -> MinistryRef:
    """The ministry of `club` called `slug`; 422 `ministry_not_in_club` otherwise."""
    ref = _named(await ministry_service.list_of(db, club), slug)
    if ref is None:
        raise _invalid(MINISTRY_NOT_IN_CLUB)
    return ref


async def choose(
    db: AsyncSession,
    club: Organization,
    *,
    ministry: str | None,
    post: str | None,
    minor: bool,
    strict: bool = True,
) -> MinistryRef | None:
    """The ministry a request to `club` is made with, after checking the post.

    Naming none takes the club's only one. `strict=False` never refuses over the ministry: it
    answers `None` where it would have, and the request goes on without one.
    """
    if post and minor:
        raise _invalid(POST_NOT_FOR_MINORS)
    offered = await ministry_service.list_of(db, club)
    if ministry is None:
        if len(offered) == 1:
            return offered[0]
        if offered and strict:
            raise _invalid(MINISTRY_REQUIRED)
        return None
    ref = _named(offered, ministry)
    if ref is None and strict:
        raise _invalid(MINISTRY_NOT_IN_CLUB)
    return ref
