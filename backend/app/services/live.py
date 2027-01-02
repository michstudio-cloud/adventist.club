"""The live channel: tells the open screens that something changed, never what.

A service notes the change on its session (`stage_enrollment`, `stage_agenda`) and a hook
publishes it only once the transaction commits. The screen then asks again the usual way, where
permissions apply.

The broker lives in the memory of THIS process. With more than one instance or worker, a change
only reaches the people connected to the one that made it: it would have to become a shared broker.
"""
import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Iterable

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.models import ClubMembership, HonorEnrollment, User
from app.rbac import (
    club_of_person,
    club_staff_in_good_standing,
    consented_children,
    led_unit_ids,
    may_handle_minors,
    member_club,
)

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 20.0
# After this the client asks for another pass, so its topics are worked out again.
LIFETIME_SECONDS = 600.0
MAX_CONNECTIONS = 5

ENROLLMENT = "enrollment"
AGENDA = "agenda"

PING = b": ping\n\n"
# Without a `data` line the browser would drop the event.
BYE = b"event: bye\ndata: {}\n\n"


# ----------------------------------------------------------------------------
# The passes already used
# ----------------------------------------------------------------------------
class SpentTickets:
    """A pass opens one stream. It travels in the address, where a log may keep it: read there
    it must open nothing. Each number is remembered until its pass expires, when the signature
    refuses it anyway.

    In the memory of THIS process, like the broker: with more than one instance a pass could be
    used once in each. Used from the event loop only and without awaiting, so it needs no lock.
    """

    def __init__(self):
        self._until: dict[str, float] = {}

    def __len__(self) -> int:
        return len(self._until)

    def spend(self, number, *, expires: float, now: float | None = None) -> bool:
        """True the first time this number is seen, and only then."""
        if not isinstance(number, str) or not number:
            return False
        now = time.time() if now is None else now
        # Passes live the same time, so the oldest are first: nothing is swept twice.
        while self._until:
            oldest = next(iter(self._until))
            if self._until[oldest] > now:
                break
            del self._until[oldest]
        if number in self._until:
            return False
        self._until[number] = expires
        return True


tickets = SpentTickets()


# ----------------------------------------------------------------------------
# Broker
# ----------------------------------------------------------------------------
class TooManyConnections(Exception):
    """This person already has MAX_CONNECTIONS open."""


class Subscription:
    """One open connection. What is pending is kept once per entity: a slow client never piles up."""

    def __init__(self, user_id: uuid.UUID, topics: frozenset[str]):
        self.user_id = user_id
        self.topics = topics
        self._pending: dict[tuple[str, str], None] = {}
        self._ready = asyncio.Event()

    def add(self, kind: str, entity_id: str) -> None:
        self._pending[(kind, entity_id)] = None
        self._ready.set()

    def take(self) -> list[dict]:
        """What is pending, which stops being so."""
        changes = [{"kind": kind, "id": entity_id} for kind, entity_id in self._pending]
        self._pending.clear()
        self._ready.clear()
        return changes

    async def wait(self, timeout: float) -> bool:
        """True as soon as something is pending, False when `timeout` seconds pass without it."""
        try:
            await asyncio.wait_for(self._ready.wait(), timeout)
        except TimeoutError:
            return False
        return True


class Broker:
    """Who is connected. Used from the event loop only, so it needs no lock."""

    def __init__(self):
        self._by_person: dict[uuid.UUID, set[Subscription]] = {}
        self._by_topic: dict[str, set[Subscription]] = {}

    def subscribe(self, user_id: uuid.UUID, topics: frozenset[str]) -> Subscription:
        if self.is_full(user_id):
            raise TooManyConnections
        sub = Subscription(user_id, topics)
        self._by_person.setdefault(user_id, set()).add(sub)
        for topic in topics:
            self._by_topic.setdefault(topic, set()).add(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        _discard(self._by_person, sub.user_id, sub)
        for topic in sub.topics:
            _discard(self._by_topic, topic, sub)

    def publish(self, topics: Iterable[str], kind: str, entity_id: uuid.UUID) -> None:
        """Once per connection, however many of `topics` it follows."""
        for sub in set().union(*(self._by_topic.get(topic, ()) for topic in topics)):
            sub.add(kind, str(entity_id))

    def connections(self, user_id: uuid.UUID) -> int:
        return len(self._by_person.get(user_id, ()))

    def is_full(self, user_id: uuid.UUID) -> bool:
        return self.connections(user_id) >= MAX_CONNECTIONS


def _discard(index: dict, key, sub: Subscription) -> None:
    subs = index.get(key)
    if subs is not None:
        subs.discard(sub)
        if not subs:
            del index[key]


broker = Broker()


# ----------------------------------------------------------------------------
# Topics
# ----------------------------------------------------------------------------
def agenda_topic(club_id: uuid.UUID) -> str:
    return f"agenda:{club_id}"


async def topics_for(db: AsyncSession, user: User) -> frozenset[str]:
    """What `user` hears of. Staff who may not handle minors get neither units nor club, and the
    hierarchy and the secretary only their own: their screens refresh without the channel.

    The agenda is apart: whoever is of a club hears of it, and so does the guardian of a minor of
    that club. The notice carries no content, so it asks for no church letter."""
    topics = {f"user:{user.id}"}
    children = (
        await db.scalars(select(User).where(User.id.in_(consented_children(user.id))))
    ).all()
    topics |= {f"user:{child.id}" for child in children}
    for person in (user, *children):
        own_club = await club_of_person(db, person)
        if own_club is not None:
            topics.add(agenda_topic(own_club.id))

    club = await member_club(db, user)
    if club is not None and may_handle_minors(user):
        topics |= {f"unit:{unit_id}" for unit_id in await led_unit_ids(db, user, club)}
        if club_staff_in_good_standing(user):
            topics.add(f"club:{club.id}")
    return frozenset(topics)


async def _topics_of(db: AsyncSession, enrollment: HonorEnrollment) -> frozenset[str]:
    """Whom a change in `enrollment` concerns: its owner, their club and, only for a class in
    CLUB mode, their unit (a counselor does not read honors)."""
    topics = {f"user:{enrollment.user_id}"}
    club = await member_club(db, await db.get(User, enrollment.user_id))
    if club is not None:
        topics.add(f"club:{club.id}")
        if enrollment.program_id is not None and enrollment.mode == "CLUB":
            unit_id = await db.scalar(
                select(ClubMembership.unit_id).where(
                    ClubMembership.user_id == enrollment.user_id,
                    ClubMembership.club_id == club.id,
                    ClubMembership.status == "ACTIVE",
                )
            )
            if unit_id is not None:
                topics.add(f"unit:{unit_id}")
    return frozenset(topics)


# ----------------------------------------------------------------------------
# Noted on the session, published by its commit
# ----------------------------------------------------------------------------
_STAGED = "live_changes"  # {(kind, id): topics}


async def stage_enrollment(db: AsyncSession, enrollment: HonorEnrollment) -> None:
    """Tell of a change in `enrollment` if, and once, the transaction of `db` commits."""
    staged = db.sync_session.info.setdefault(_STAGED, {})
    change = (ENROLLMENT, enrollment.id)
    if change not in staged:
        staged[change] = await _topics_of(db, enrollment)


def stage_agenda(db: AsyncSession, club_id: uuid.UUID) -> None:
    """Tell that the agenda of the club changed if, and once, the transaction of `db` commits."""
    staged = db.sync_session.info.setdefault(_STAGED, {})
    staged[(AGENDA, club_id)] = frozenset({agenda_topic(club_id)})


@event.listens_for(Session, "after_commit")
def _publish_staged(session: Session) -> None:
    if session.in_nested_transaction():
        return  # the release of a savepoint: the transaction may still roll back
    for (kind, entity_id), topics in session.info.pop(_STAGED, {}).items():
        try:
            broker.publish(topics, kind, entity_id)
        except Exception as exc:  # already committed: the channel must not turn it into an error
            logger.error("live channel: a change was not published (%s)", type(exc).__name__)


@event.listens_for(Session, "after_transaction_end")
def _forget_staged(session: Session, transaction) -> None:
    """Rolled back, or closed without a commit (`after_rollback` does not fire for that one). A
    savepoint undone on its own keeps what was noted: at worst, a screen asks again for nothing."""
    if transaction.parent is None:
        session.info.pop(_STAGED, None)


# ----------------------------------------------------------------------------
# Stream
# ----------------------------------------------------------------------------
def _change(change: dict) -> bytes:
    return f"event: change\ndata: {json.dumps(change, separators=(',', ':'))}\n\n".encode()


async def events(sub: Subscription) -> AsyncIterator[bytes]:
    """The body of a connection: a ping at once (so that no proxy holds the headers back) and
    after each silence, the changes as they come, and a goodbye."""
    loop = asyncio.get_running_loop()
    ends = loop.time() + LIFETIME_SECONDS
    yield PING
    while (left := ends - loop.time()) > 0:
        if await sub.wait(min(HEARTBEAT_SECONDS, left)):
            for change in sub.take():
                yield _change(change)
        elif left > HEARTBEAT_SECONDS:
            yield PING
    yield BYE
