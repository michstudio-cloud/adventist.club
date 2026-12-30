"""How far a person reaches inside a club: the whole club, or one ministry.

The reach only NARROWS what `app.rbac` already allows; it never grants anything. It is read
from the caller's ACTIVE membership in that club, never from `users.role` nor the request.

`rbac` imports this module only inside functions: this one imports `rbac` at the top.
"""
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import rbac
from app.models import ClubMembership, Organization, User
from app.schemas.ministry import MinistryRef
from app.security import CLUB_DIRECTOR
from app.services import join_rules
from app.services import ministries as ministry_service

# What belongs to the whole club, asked by someone who reaches one ministry.
CLUB_WIDE_ONLY = "club_wide_only"
_ACTIVE = "ACTIVE"


@dataclass(frozen=True)
class Reach:
    club_id: uuid.UUID
    # None = the whole club.
    ministry_id: uuid.UUID | None
    # The actor's ACTIVE membership in this club. Not looked up for the administration.
    membership: ClubMembership | None
    administration: bool
    # The ministry of the people of a page, by user id (`with_people`): `covers_member` answers
    # for them without a query. Never the authority on who is missing from it.
    people: Mapping[uuid.UUID, uuid.UUID | None] = field(default_factory=dict, compare=False)

    @property
    def club_wide(self) -> bool:
        return self.ministry_id is None

    @property
    def scope(self) -> Literal["club", "ministry"]:
        return "club" if self.club_wide else "ministry"

    @property
    def club_direction(self) -> bool:
        """A director whose own membership names no ministry."""
        return (
            self.membership is not None
            and self.membership.role == CLUB_DIRECTOR
            and self.membership.ministry_id is None
        )

    @property
    def names_directions(self) -> bool:
        return self.administration or self.club_direction

    def covers(self, ministry_id: uuid.UUID | None) -> bool:
        """Is a row of `ministry_id` within reach? A row without a ministry belongs to the
        whole club."""
        return self.club_wide or ministry_id == self.ministry_id

    def where(self, column) -> ColumnElement[bool]:
        """The WHERE clause over a ministry column."""
        return true() if self.club_wide else column == self.ministry_id

    def where_person(self, user_id_column) -> ColumnElement[bool]:
        """The WHERE clause over a user id column, for rows that carry no ministry of their
        own: those of the people whose ACTIVE membership of this club is in reach."""
        if self.club_wide:
            return true()
        # Aliased, so it never correlates with an enclosing query over memberships.
        membership = aliased(ClubMembership)
        return user_id_column.in_(
            select(membership.user_id).where(
                membership.club_id == self.club_id,
                membership.status == _ACTIVE,
                membership.ministry_id == self.ministry_id,
            )
        )


async def _active_membership(
    db: AsyncSession, user_id: uuid.UUID, club_id: uuid.UUID | None = None
) -> ClubMembership | None:
    stmt = select(ClubMembership).where(
        ClubMembership.user_id == user_id, ClubMembership.status == _ACTIVE
    )
    if club_id is not None:
        stmt = stmt.where(ClubMembership.club_id == club_id)
    return (await db.execute(stmt)).scalar_one_or_none()


async def reach_of(db: AsyncSession, actor: User, club: Organization) -> Reach:
    """Not cached: a write earlier in the same request must be seen. The order of the checks
    keeps a club without ministry directions at one small query."""
    if rbac.is_master(actor) or (
        rbac.is_admin_role(actor) and await rbac.org_in_user_scope(db, actor, club.id)
    ):
        return Reach(club.id, None, None, administration=True)
    membership = await _active_membership(db, actor.id, club.id)
    ministry_id = membership.ministry_id if membership is not None else None
    # A club with fewer than two ministries has nothing to split.
    if ministry_id is not None and len(await ministry_service.list_of(db, club)) < 2:
        ministry_id = None
    return Reach(club.id, ministry_id, membership, administration=False)


def _club_wide_only() -> HTTPException:
    return HTTPException(status.HTTP_403_FORBIDDEN, CLUB_WIDE_ONLY)


async def require_club_wide(db: AsyncSession, actor: User, club: Organization) -> Reach:
    reach = await reach_of(db, actor, club)
    if not reach.club_wide:
        raise _club_wide_only()
    return reach


async def with_people(db: AsyncSession, reach: Reach, members: Iterable[User]) -> Reach:
    """`reach` knowing the ministry of `members` (a page), in one query; none when it is the
    whole club, which covers everybody. Somebody ACTIVE in another club is left out, so
    `covers_member` asks for them as always."""
    if reach.club_wide:
        return reach
    # Attached to this club: without an ACTIVE membership, of no ministry.
    people = {member.id: None for member in members if member.organization_id == reach.club_id}
    if not people:
        return reach
    stmt = select(
        ClubMembership.user_id, ClubMembership.club_id, ClubMembership.ministry_id
    ).where(ClubMembership.user_id.in_(list(people)), ClubMembership.status == _ACTIVE)
    for user_id, club_id, ministry_id in (await db.execute(stmt)).all():
        if club_id == reach.club_id:
            people[user_id] = ministry_id
        else:
            del people[user_id]
    return replace(reach, people=people)


async def covers_member(
    db: AsyncSession, actor: User, member: User, reach: Reach | None = None
) -> bool:
    """Is `member` within the reach of `actor`, in the club `member` is ACTIVE in (or, without
    a membership, attached to: then they have no ministry)? Oneself and a person without a club
    are never out of reach: this narrows, it does not decide.

    `reach`: the reach of `actor` the caller already holds, to answer for a page without
    queries. It is used only for people of its own club; for anybody else it is ignored."""
    if member.id == actor.id:
        return True
    if reach is not None and member.organization_id == reach.club_id:
        if reach.club_wide:
            return True
        if member.id in reach.people:
            return reach.covers(reach.people[member.id])
    membership = await _active_membership(db, member.id)
    club_id = membership.club_id if membership is not None else member.organization_id
    club = await db.get(Organization, club_id) if club_id is not None else None
    # An account may hang from an association or a church: that is no club to have a reach in.
    if club is None or club.type != ministry_service.CLUB_TYPE:
        return True
    ministry_id = membership.ministry_id if membership is not None else None
    return (await reach_of(db, actor, club)).covers(ministry_id)


async def born_with(
    db: AsyncSession, reach: Reach, club: Organization, slug: str | None
) -> MinistryRef | None:
    """The ministry a new unit, meeting or invitation of `club` is born in, given the slug the
    request names (if any)."""
    if reach.club_wide:
        return None if slug is None else await join_rules.club_ministry(db, club, slug)
    own = (await ministry_service.refs_by_id(db, [reach.ministry_id]))[reach.ministry_id]
    if slug is not None and slug != own.slug:
        raise _club_wide_only()
    return own
