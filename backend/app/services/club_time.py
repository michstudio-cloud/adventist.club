"""The time zone of a club: what day it is there, and the instant of an hour on its clock."""

import zoneinfo
from datetime import date, datetime, time, timezone

from app.security import utcnow


def is_zone(name: str) -> bool:
    """An exact IANA name. Looked up in the list, so no name ever becomes a path."""
    return name in zoneinfo.available_timezones()


def today_in(zone: str | None, now: datetime | None = None) -> date:
    """The date in `zone`; the UTC one for a club that has not set its zone."""
    return (now or utcnow()).astimezone(zoneinfo.ZoneInfo(zone) if zone else timezone.utc).date()


def to_utc(day: date, at: time, zone: str) -> datetime:
    """The instant, in UTC, when the clocks of `zone` show `at` on `day`."""
    return datetime.combine(day, at, zoneinfo.ZoneInfo(zone)).astimezone(timezone.utc)
