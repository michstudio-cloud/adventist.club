"""An iCalendar file (RFC 5545), written by hand. Pure: neither the database nor the web.

An event with hours goes as instants in UTC, worked out with the time zone of its club, so the file
needs no description of any zone and a calendar cannot read it an hour off.
"""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from app.services import club_time

DEFAULT_HOURS = 2
MAX_OCTETS = 75

# A TEXT may hold no control character but the tab: the ones that break a line become a line break,
# the rest go.
_CONTROLS = {code: None for code in (*range(0x20), 0x7F) if code not in (0x09, 0x0A)} | {
    0x0B: "\n", 0x0C: "\n"
}


@dataclass(frozen=True)
class IcsEvent:
    uid: str
    summary: str
    day: date
    last_day: date | None
    # Hours of the clocks of `zone`. Without both, the event takes whole days.
    starts_at: time | None
    ends_at: time | None
    zone: str | None
    location: str | None
    description: str | None
    cancelled: bool
    stamp: datetime


def escape(text: str) -> str:
    return (
        text.translate(_CONTROLS)
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def fold(line: str) -> str:
    """`line` in pieces of at most 75 octets; the space that opens each following one counts. A
    character of several octets is never split."""
    pieces, piece, size = [], "", 0
    for char in line:
        octets = len(char.encode())
        if size + octets > MAX_OCTETS:
            pieces.append(piece)
            piece, size = " ", 1
        piece += char
        size += octets
    return "\r\n".join([*pieces, piece])


def _instant(moment: datetime) -> str:
    return f"{moment.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"


def _span(event: IcsEvent) -> tuple[str, str]:
    """DTSTART and DTEND. The end is never part of the event."""
    last_day = event.last_day or event.day
    day_after = last_day + timedelta(days=1)
    if event.starts_at is None or event.zone is None:
        return f"DTSTART;VALUE=DATE:{event.day:%Y%m%d}", f"DTEND;VALUE=DATE:{day_after:%Y%m%d}"
    start = club_time.to_utc(event.day, event.starts_at, event.zone)
    if event.ends_at is not None:
        end = club_time.to_utc(last_day, event.ends_at, event.zone)
    elif event.last_day is not None:
        end = club_time.to_utc(day_after, time(0, 0), event.zone)
    else:
        end = start
    if end <= start:  # none given, or one the spring change leaves before the start
        end = start + timedelta(hours=DEFAULT_HOURS)
    return f"DTSTART:{_instant(start)}", f"DTEND:{_instant(end)}"


def event_lines(event: IcsEvent) -> list[str]:
    """Its lines, not folded yet."""
    stamp = _instant(event.stamp)
    lines = [
        "BEGIN:VEVENT",
        f"UID:{event.uid}",
        f"DTSTAMP:{stamp}",
        f"LAST-MODIFIED:{stamp}",
        *_span(event),
        f"SUMMARY:{escape(event.summary)}",
    ]
    if event.location:
        lines.append(f"LOCATION:{escape(event.location)}")
    if event.description:
        lines.append(f"DESCRIPTION:{escape(event.description)}")
    lines.append(f"STATUS:{'CANCELLED' if event.cancelled else 'CONFIRMED'}")
    lines.append("END:VEVENT")
    return lines


def calendar(name: str, events: Iterable[IcsEvent]) -> bytes:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//adventist.club//Agenda del club//ES",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape(name)}",
    ]
    for event in events:
        lines += event_lines(event)
    lines.append("END:VCALENDAR")
    return "".join(f"{fold(line)}\r\n" for line in lines).encode()
