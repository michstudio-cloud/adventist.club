"""The calendar of a person (D5): a secret link, and the iCalendar file it answers with.

The link is kept twice, as the pass of an event (`event_pass`): the SHA-256 of its secret, the only
thing a read looks up, and a copy encrypted under a key of its own, to show it again. Who has the
link reads it without a session, so the file is built anew each time, for what its owner may see
at that moment, and never names a person or a unit.
"""
import os
from datetime import datetime, time, timedelta

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import AgendaFeed, Organization, User
from app.rbac import club_of_person, consented_children
from app.schemas.agenda import AgendaEntry, AgendaPlanItem
from app.security import generate_url_token, sha256_hex
from app.services import agenda, club_time, ics
from app.services.attendance import KIND_LABELS
from app.services.event_pass import _b64, _unb64

BACK_DAYS = 30
AHEAD_DAYS = 180
FEED_PATH = "/api/v1/agenda/feed/"
FEED_NOT_FOUND = "feed_not_found"
CALENDAR_NAME = "Agenda del club"

_VERSION = "v1"
_INFO = b"adventist.club/agenda-feed/v1"
_AAD = b"agenda-feed"


# ----------------------------------------------------------------------------
# The link
# ----------------------------------------------------------------------------
def _key() -> bytes:
    if not settings.JWT_SECRET:
        raise RuntimeError("JWT_SECRET is not configured")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_INFO).derive(
        settings.JWT_SECRET.encode()
    )


def seal(secret: str) -> str:
    nonce = os.urandom(12)
    return f"{_VERSION}.{_b64(nonce + AESGCM(_key()).encrypt(nonce, secret.encode(), _AAD))}"


def unseal(value: str) -> str | None:
    """None for a copy that does not open: tampered with, or from before the key changed."""
    version, _, payload = value.partition(".")
    if version != _VERSION:
        return None
    try:
        raw = _unb64(payload)
        return AESGCM(_key()).decrypt(raw[:12], raw[12:], _AAD).decode()
    except (ValueError, InvalidTag, RuntimeError):
        return None


def feed_url(secret: str) -> str:
    return f"{settings.PUBLIC_BASE_URL.rstrip('/')}{FEED_PATH}{secret}.ics"


async def create(db: AsyncSession, user: User) -> tuple[str, datetime]:
    """A new link for `user`: -> (address, when). The one before it stops working."""
    secret = generate_url_token()
    values = {"secret_hash": sha256_hex(secret), "secret_enc": seal(secret), "created_at": func.now()}
    created_at = await db.scalar(
        pg_insert(AgendaFeed)
        .values(user_id=user.id, **values)
        .on_conflict_do_update(index_elements=[AgendaFeed.user_id], set_=values)
        .returning(AgendaFeed.created_at)
    )
    await db.commit()
    return feed_url(secret), created_at


async def show(db: AsyncSession, user: User) -> tuple[str, datetime] | None:
    """Their link as it is. None: there is none, or its copy no longer opens."""
    feed = await db.get(AgendaFeed, user.id)
    secret = unseal(feed.secret_enc) if feed else None
    return (feed_url(secret), feed.created_at) if secret else None


async def owner_of(db: AsyncSession, secret: str) -> User | None:
    """Whose link it is, while their account is active."""
    return await db.scalar(
        select(User)
        .join(AgendaFeed, AgendaFeed.user_id == User.id)
        .where(AgendaFeed.secret_hash == sha256_hex(secret), User.status == "ACTIVE")
    )


# ----------------------------------------------------------------------------
# The calendar
# ----------------------------------------------------------------------------
def summary(entry: AgendaEntry, club_name: str) -> str:
    mark = "Cancelada: " if entry.cancelled else ""
    return f"{mark}{entry.title or KIND_LABELS[entry.kind]} ({club_name})"


def _item_line(item: AgendaPlanItem) -> str:
    """One item of the plan. It does not say for which unit it is."""
    if item.kind == "NOTE":
        return f"• {item.note}"
    if item.kind == "HONOR":
        line = f"• Especialidad: {item.honor.name}"
    else:
        line = f"• {item.program.name}"
        if item.requirement:
            line += f" · {item.requirement.label}"
    return f"{line} — {item.note}" if item.note else line


def description(entry: AgendaEntry) -> str | None:
    blocks = []
    if entry.cancelled and entry.cancel_reason:
        blocks.append(f"Motivo: {entry.cancel_reason}")
    if entry.bring:
        blocks.append(f"Qué llevar: {entry.bring}")
    if entry.programme:
        lines = (f"{line.time} {line.title}" if line.time else line.title for line in entry.programme)
        blocks.append("\n".join(("Programa:", *lines)))
    if entry.plan:
        blocks.append("\n".join(("Plan del día:", *map(_item_line, entry.plan))))
    return "\n\n".join(blocks) or None


def _clock(value: str | None) -> time | None:
    return time.fromisoformat(value) if value else None


def _event(entry: AgendaEntry, club: Organization) -> ics.IcsEvent:
    return ics.IcsEvent(
        uid=f"{entry.id}@adventist.club",
        summary=summary(entry, club.name),
        day=entry.held_on,
        last_day=entry.ends_on,
        starts_at=_clock(entry.starts_at),
        ends_at=_clock(entry.ends_at),
        zone=club.time_zone,
        location=entry.place,
        description=description(entry),
        cancelled=entry.cancelled,
        stamp=entry.updated_at,
    )


async def calendar_of(db: AsyncSession, person: User) -> bytes:
    """Their agenda and that of each minor they answer for, each in their own club. A meeting of
    several of them goes once, with the items of all."""
    children = await db.scalars(
        select(User).where(User.id.in_(consented_children(person.id))).order_by(User.id)
    )
    found: dict[str, tuple[AgendaEntry, Organization]] = {}
    for somebody in (person, *children.all()):
        club = await club_of_person(db, somebody)
        if club is None:
            continue
        today = club_time.today_in(club.time_zone)
        first, last = today - timedelta(days=BACK_DAYS), today + timedelta(days=AHEAD_DAYS)
        for entry in await agenda.entries_for(db, somebody, club, first, last):
            known, _ = found.setdefault(entry.id, (entry, club))
            seen = {item.id for item in known.plan}
            known.plan.extend(item for item in entry.plan if item.id not in seen)
    return ics.calendar(CALENDAR_NAME, [_event(entry, club) for entry, club in found.values()])
