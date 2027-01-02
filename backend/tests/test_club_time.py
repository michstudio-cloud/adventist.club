"""The club's time zone: what day it is there, and the instant of an hour on its clock."""

from datetime import date, datetime, time, timezone

from app.services import club_time

ZONE = "America/Matamoros"


def test_today_is_the_day_of_the_zone():
    # The night the clocks change: still Saturday in the club, already Sunday in UTC.
    now = datetime(2027, 3, 14, 4, 30, tzinfo=timezone.utc)
    assert club_time.today_in(ZONE, now) == date(2027, 3, 13)
    assert club_time.today_in(None, now) == date(2027, 3, 14)

    instant = club_time.to_utc(date(2027, 3, 20), time(16, 0), ZONE)
    assert instant == datetime(2027, 3, 20, 21, 0, tzinfo=timezone.utc)
    assert instant.tzinfo is timezone.utc


def test_today_without_an_instant_is_now(monkeypatch):
    now = datetime(2027, 3, 14, 4, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(club_time, "utcnow", lambda: now)
    assert club_time.today_in(ZONE) == date(2027, 3, 13)
    assert club_time.today_in(None) == date(2027, 3, 14)


def test_zone_names():
    import tzdata  # noqa: F401  (the image resolves the zones with this package alone)

    for name in (ZONE, "America/Mexico_City"):
        assert club_time.is_zone(name), name
    for name in ("", "Mars/Olympus", "../etc/passwd", "america/matamoros"):
        assert not club_time.is_zone(name), name
