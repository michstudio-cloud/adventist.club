"""The iCalendar writer (D5): the hours in UTC, the whole days, the escaping and the folding."""
from datetime import date, datetime, time, timezone

from app.services import ics


def _event(day, zone="America/Matamoros", **more):
    return ics.IcsEvent(**{"uid": "m1@adventist.club", "summary": "Reunión (Club)", "day": day, "last_day": None,
                           "starts_at": time(16, 0), "ends_at": None, "zone": zone, "location": None,
                           "description": None, "cancelled": False,
                           "stamp": datetime(2027, 1, 2, 3, 4, 5, tzinfo=timezone.utc), **more})


def _times(event):
    lines = ics.event_lines(event)
    return next(l for l in lines if l.startswith("DTSTART")), next(l for l in lines if l.startswith("DTEND"))


def test_the_hour_on_both_sides_of_the_change():
    dst = {date(2027, 3, 13): "22", date(2027, 3, 20): "21", date(2027, 11, 6): "21", date(2027, 11, 13): "22"}
    for day, hour in dst.items():
        assert _times(_event(day))[0] == f"DTSTART:{day:%Y%m%d}T{hour}0000Z", day
        assert _times(_event(day, "America/Mexico_City"))[0] == f"DTSTART:{day:%Y%m%d}T220000Z", day
    assert _times(_event(date(2027, 3, 20))) == ("DTSTART:20270320T210000Z", "DTEND:20270320T230000Z")
    camp = _event(date(2027, 3, 13), last_day=date(2027, 3, 14), ends_at=time(12, 0))   # ends after the change
    assert _times(camp) == ("DTSTART:20270313T220000Z", "DTEND:20270314T170000Z")
    assert _times(_event(date(2027, 3, 13), last_day=date(2027, 3, 14)))[1] == "DTEND:20270315T050000Z"


def test_the_end_of_an_event_with_hours():
    day = date(2027, 3, 20)
    assert _times(_event(day, ends_at=time(17, 30)))[1] == "DTEND:20270320T223000Z"
    # Two hours later is already another day in UTC.
    assert _times(_event(day, starts_at=time(21, 30))) == ("DTSTART:20270321T023000Z", "DTEND:20270321T043000Z")


def test_an_end_inside_the_lost_hour():
    """02:30 does not exist that night, and read an hour later it falls after 03:00."""
    night = _event(date(2027, 3, 14), starts_at=time(2, 30), ends_at=time(3, 0))
    assert _times(night) == ("DTSTART:20270314T083000Z", "DTEND:20270314T103000Z")
    # Nor an event of no length.
    same = _event(date(2027, 3, 14), starts_at=time(2, 30), ends_at=time(3, 30))
    assert _times(same) == ("DTSTART:20270314T083000Z", "DTEND:20270314T103000Z")


def test_all_day_and_outings():
    day = date(2027, 3, 13)
    one_day = ("DTSTART;VALUE=DATE:20270313", "DTEND;VALUE=DATE:20270314")
    assert _times(_event(day, starts_at=None)) == one_day
    assert _times(_event(day, zone=None)) == one_day
    assert _times(_event(day, zone=None, ends_at=time(18, 0))) == one_day
    outing = _event(day, starts_at=None, last_day=date(2027, 3, 15))
    assert _times(outing) == ("DTSTART;VALUE=DATE:20270313", "DTEND;VALUE=DATE:20270316")


def test_lines_fold_at_75_octets():
    for text in ("SUMMARY:" + "ñ" * 100, "SUMMARY:" + "a" * 300, "SUMMARY:x" + "🏕" * 60):
        lines = ics.fold(text).split("\r\n")
        assert len(lines) > 1
        assert all(len(line.encode()) <= 75 for line in lines)
        assert all(line.startswith(" ") for line in lines[1:])
        assert lines[0] + "".join(line[1:] for line in lines[1:]) == text
    for short in ("SUMMARY:Reunión", "a" * 75, ""):
        assert ics.fold(short) == short
    assert ics.fold("a" * 76) == "a" * 75 + "\r\n a"


def test_text_is_escaped():
    assert ics.escape("Biblia; pañoleta, cuerda\r\ny \\ agua") == "Biblia\\; pañoleta\\, cuerda\\ny \\\\ agua"
    # A text cannot open a property of its own.
    lines = ics.event_lines(_event(date(2027, 3, 13), summary="Uno\r\nATTENDEE:x", location="a\nb",
                                   description="c\nEND:VEVENT"))
    assert "SUMMARY:Uno\\nATTENDEE:x" in lines
    assert not any("\n" in line or "\r" in line for line in lines)


def test_control_characters_stay_out():
    assert ics.escape("Biblia\x0bpañoleta\x0ccuerda") == "Biblia\\npañoleta\\ncuerda"
    dropped = "".join(map(chr, {*range(0x20), 0x7F} - set(b"\t\n\x0b\x0c")))
    assert ics.escape(f"a{dropped}b\tc") == "ab\tc"


def test_a_cancelled_event():
    day = date(2027, 3, 13)
    cancelled, held = ics.event_lines(_event(day, cancelled=True)), ics.event_lines(_event(day))
    assert "STATUS:CANCELLED" in cancelled and "STATUS:CONFIRMED" not in cancelled
    assert "STATUS:CONFIRMED" in held and "STATUS:CANCELLED" not in held


def test_the_calendar_wrapper():
    empty = ics.calendar("Agenda del club", []).decode()
    assert empty == ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//adventist.club//Agenda del club//ES\r\n"
                     "CALSCALE:GREGORIAN\r\nMETHOD:PUBLISH\r\nX-WR-CALNAME:Agenda del club\r\nEND:VCALENDAR\r\n")
    day = date(2027, 3, 13)
    full = _event(day, location="Templo", description="Qué llevar: " + "Biblia, " * 20)
    body = ics.calendar("Agenda del club", [full, _event(day, uid="m2@adventist.club")]).decode()
    assert body.count("BEGIN:VEVENT\r\n") == body.count("END:VEVENT\r\n") == 2
    assert "\n" not in body.replace("\r\n", "") and "\r" not in body.replace("\r\n", "")
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    lines = ics.event_lines(full)
    assert [line.partition(":")[0] for line in lines] == [
        "BEGIN", "UID", "DTSTAMP", "LAST-MODIFIED", "DTSTART", "DTEND", "SUMMARY", "LOCATION", "DESCRIPTION",
        "STATUS", "END"]
    assert lines[1:4] == ["UID:m1@adventist.club", "DTSTAMP:20270102T030405Z", "LAST-MODIFIED:20270102T030405Z"]
    bare = [line.partition(":")[0] for line in ics.event_lines(_event(day))]
    assert "LOCATION" not in bare and "DESCRIPTION" not in bare
