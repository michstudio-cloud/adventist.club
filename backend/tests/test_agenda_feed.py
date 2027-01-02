"""Agenda del club — the calendar of a person (D5): the secret link, what the public address brings,
what it never says, and the secret kept out of the logs."""
import logging
import re
import uuid
from datetime import date, datetime, time, timedelta, timezone

import pytest

from app import monitoring
from app.config import settings
from app.routers.live import NoTicketInAccessLog
from app.security import sha256_hex
from app.services import agenda_feed, club_time, event_pass
from tests.agenda_helpers import DAY, add_item, agenda_world, call, new_meeting
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import execute
from tests.reach_helpers import into_unit
from tests.test_rate_limit import limits_on  # noqa: F401  (fixture)

factory = module_factory("agendafeed")

NOT_FOUND = (404, {"detail": "Not Found"})
SECRET = "S3CRETO-del_enlace-" + "x" * 24   # as long as a real one
FEED = f"/api/v1/agenda/feed/{SECRET}.ics"
HIDDEN = "/api/v1/agenda/feed/[REDACTED]"


def _mine(person: dict) -> str:
    return f"/api/v1/users/{person['id']}/agenda/feed"


async def _link(client, person: dict) -> str:
    """Creates the link of `person`: its path."""
    response = await client.post(_mine(person), headers=person["headers"])
    assert response.status_code == 200, response.text
    return response.json()["url"].removeprefix(settings.PUBLIC_BASE_URL.rstrip("/"))


async def _body(client, link: str) -> str:
    """The calendar at `link`, read as a phone does: with no session."""
    response = await client.get(link)
    assert response.status_code == 200, response.text
    return response.text


def _unfolded(body: str) -> str:
    return body.replace("\r\n ", "")


def _events(body: str) -> list[dict]:
    """The properties of each event, unescaped, by name without its parameters."""
    events = []
    for line in _unfolded(body).split("\r\n"):
        name, _, value = line.partition(":")
        if line == "BEGIN:VEVENT":
            events.append({})
        elif events:
            plain = value.replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")
            events[-1].setdefault(name.partition(";")[0], plain)
    return events


def _utc(day: date, hour: int, zone: str) -> str:
    return f"{club_time.to_utc(day, time(hour, 0), zone):%Y%m%dT%H%M%SZ}"


async def _names(w: dict, *keys: str) -> list[str]:
    """The names of those people, and of every unit of the club."""
    people = await fetch_all("SELECT name FROM users WHERE id = ANY(:ids)",
                             ids=[uuid.UUID(w[key]["id"]) for key in keys])
    units = await fetch_all("SELECT name FROM club_units WHERE club_id = :c", c=uuid.UUID(w["club"]["id"]))
    assert len(people) == len(keys) and len(units) == 3
    return [row["name"] for row in (*people, *units)]


async def _tutor(guardian: dict, child: dict) -> None:
    await execute("UPDATE users SET is_minor = true WHERE id = :u", u=uuid.UUID(child["id"]))
    await execute("INSERT INTO guardianships (guardian_id, child_id, consent_status) VALUES (:g, :c, 'APPROVED')",
                  g=uuid.UUID(guardian["id"]), c=uuid.UUID(child["id"]))


# ----------------------------------------------------------------------------
# The link
# ----------------------------------------------------------------------------
@requires_db
async def test_a_regenerated_link_kills_the_old_one(client, factory, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://api.test/")
    w = await agenda_world(factory, "regen")
    mine, headers = f"/api/v1/users/{w['a1']['id']}/agenda/feed", w["a1"]["headers"]
    first = await client.post(mine, headers=headers)
    assert first.status_code == 200 and set(first.json()) == {"url", "created_at"}
    assert first.headers["cache-control"] == "no-store"
    url = first.json()["url"]
    assert re.fullmatch(r"https://api\.test/api/v1/agenda/feed/[A-Za-z0-9_-]{43}\.ics", url)
    shown = await client.get(mine, headers=headers)
    assert shown.json() == first.json() and shown.headers["cache-control"] == "no-store"
    read = await client.get(url.removeprefix("https://api.test"))
    assert (read.status_code, read.headers["content-type"], read.headers["cache-control"]) == (
        200, "text/calendar; charset=utf-8", "private, max-age=900")
    second = (await client.post(mine, headers=headers)).json()["url"]
    gone, unknown = await client.get(url.removeprefix("https://api.test")), await client.get("/api/v1/agenda/nothing")
    assert second != url and (gone.status_code, gone.json()) == (unknown.status_code, unknown.json()) == (
        404, {"detail": "Not Found"})
    assert dict(gone.headers) == dict(unknown.headers)
    row = await fetch_one("SELECT secret_hash, secret_enc FROM agenda_feeds WHERE user_id = :u", u=uuid.UUID(w["a1"]["id"]))
    secret = second.rsplit("/", 1)[1].removesuffix(".ics")
    assert row["secret_hash"] == sha256_hex(secret) and secret not in row["secret_enc"]
    assert (await client.get(second.removeprefix("https://api.test"))).status_code == 200


@requires_db
async def test_the_link_is_only_ones_own(client, factory):
    w = await agenda_world(factory, "own")
    mine = _mine(w["a1"])
    none_yet = await client.get(mine, headers=w["a1"]["headers"])
    assert (none_yet.status_code, none_yet.json()) == (404, {"detail": "feed_not_found"})
    link = await _link(client, w["a1"])
    for viewer in ("guardian", "director", "admin"):
        for method in ("GET", "POST"):
            refused = await client.request(method, mine, headers=w[viewer]["headers"])
            assert (refused.status_code, refused.json()) == (404, {"detail": "user_not_found"}), (viewer, method)
    for method in ("GET", "POST"):
        assert (await client.request(method, mine)).status_code == 401
    assert (await client.get(link)).status_code == 200   # nobody else's POST touched it

    # A copy that no longer opens: there is nothing to show, and a new link can be made.
    person = uuid.UUID(w["a1"]["id"])
    await execute("UPDATE agenda_feeds SET secret_enc = 'v1.AAAA' WHERE user_id = :u", u=person)
    closed = await client.get(mine, headers=w["a1"]["headers"])
    assert (closed.status_code, closed.json()) == (404, {"detail": "feed_not_found"})
    link = await _link(client, w["a1"])
    assert (await client.get(mine, headers=w["a1"]["headers"])).status_code == 200

    await execute("UPDATE users SET status = 'SUSPENDED' WHERE id = :u", u=person)
    suspended = await client.get(link)
    assert (suspended.status_code, suspended.json()) == NOT_FOUND


def test_the_copy_opens_only_with_its_key(monkeypatch):
    sealed = agenda_feed.seal("abc")
    assert agenda_feed.unseal(sealed) == "abc" and "abc" not in sealed
    swapped = "A" if sealed[10] != "A" else "B"
    for bad in (sealed[:10] + swapped + sealed[11:], "", "v1.", "v2" + sealed[2:], "plain", event_pass.encrypt("abc")):
        assert agenda_feed.unseal(bad) is None, bad
    assert event_pass.decrypt(sealed) is None
    monkeypatch.setattr(settings, "JWT_SECRET", "another-secret-of-the-tests-" + "x" * 32)
    assert agenda_feed.unseal(sealed) is None


# ----------------------------------------------------------------------------
# What it brings
# ----------------------------------------------------------------------------
@requires_db
async def test_the_feed_of_a_member(client, factory):
    w = await agenda_world(factory, "member")
    req = w["program"]["requirements"][0]
    meeting = await new_meeting(client, w, title="Sábado, club", starts_at="16:00", place="Templo", bring="Biblia",
                                notes="Solo personal", programme=[{"time": "16:00", "title": "Marchas"},
                                                                  {"title": "Cierre"}])
    for body in ({"unit_id": None, "kind": "HONOR", "honor_id": w["honor"]["id"]},
                 {"unit_id": w["ua"], "kind": "CLASS", "program_id": w["program"]["id"], "requirement_id": req},
                 {"unit_id": w["u0"], "kind": "NOTE", "note": "De otra unidad"}):
        assert (await add_item(client, w, meeting["id"], **body)).status_code == 201
    link = await _link(client, w["a1"])
    body = await _body(client, link)
    [event] = _events(body)
    assert event["UID"] == f"{meeting['id']}@adventist.club"
    assert (event["SUMMARY"], event["LOCATION"], event["STATUS"]) == (
        f"Sábado, club ({w['club_name']})", "Templo", "CONFIRMED")
    assert event["DTSTART"] == _utc(DAY, 16, "America/Matamoros")
    assert event["DESCRIPTION"] == (
        "Qué llevar: Biblia\n\nPrograma:\n16:00 Marchas\nCierre\n\nPlan del día:\n"
        f"• Especialidad: {w['honor']['name']}\n• {w['program']['name']} · 1.1")
    for hidden in ("Solo personal", "De otra unidad", *await _names(w, "a1", "director", "cou_a")):
        assert hidden not in _unfolded(body), hidden

    path = f"/meetings/{meeting['id']}"
    assert (await call(client, w, "director", "PATCH", path,
                       {"cancelled": True, "cancel_reason": "Lluvia"})).status_code == 200
    [event] = _events(await _body(client, link))
    assert event["STATUS"] == "CANCELLED"
    assert event["SUMMARY"] == f"Cancelada: Sábado, club ({w['club_name']})"
    assert event["DESCRIPTION"].startswith("Motivo: Lluvia\n\nQué llevar: Biblia")
    assert (await call(client, w, "director", "DELETE", path)).status_code == 204
    assert _events(await _body(client, link)) == []

    await new_meeting(client, w, title=None)
    [event] = _events(await _body(client, link))
    assert event["SUMMARY"] == f"Reunión ({w['club_name']})"
    assert event["DTSTART"] == f"{DAY:%Y%m%d}" and "DESCRIPTION" not in event


@requires_db
async def test_the_feed_of_a_guardian_names_nobody(client, factory):
    w = await agenda_world(factory, "tutor")
    far = await agenda_world(factory, "far", zone="America/Mexico_City")
    await _tutor(w["guardian"], far["a1"])
    near_one = await new_meeting(client, w, title="Cerca", starts_at="16:00")
    await new_meeting(client, far, title="Lejos", starts_at="16:00")
    for unit_id, note in ((w["ua"], "Nudos"), (w["u0"], "Fogata"), (None, "Himno")):
        response = await add_item(client, w, near_one["id"], unit_id=unit_id, kind="NOTE", note=note)
        assert response.status_code == 201, response.text
    link = await _link(client, w["guardian"])

    events = {event["SUMMARY"]: event for event in _events(await _body(client, link))}
    near, away = f"Cerca ({w['club_name']})", f"Lejos ({far['club_name']})"
    assert set(events) == {near, away}
    assert events[near]["DTSTART"] == _utc(DAY, 16, "America/Matamoros")
    assert events[away]["DTSTART"] == _utc(DAY, 16, "America/Mexico_City")
    assert "• Nudos" in events[near]["DESCRIPTION"] and "Fogata" not in events[near]["DESCRIPTION"]

    await _tutor(w["guardian"], w["a2"])
    await into_unit(w["a2"], w["u0"])
    body = await _body(client, link)
    found = _events(body)
    assert sorted(event["SUMMARY"] for event in found) == sorted((near, away))
    [both] = [event for event in found if event["SUMMARY"] == near]
    for note in ("Nudos", "Fogata", "Himno"):
        assert both["DESCRIPTION"].count(f"• {note}") == 1, note
    for name in (*await _names(w, "a1", "a2", "guardian"), *await _names(far, "a1")):
        assert name not in _unfolded(body), name


@requires_db
async def test_a_withdrawn_consent_leaves_the_feed(client, factory):
    w = await agenda_world(factory, "consent")
    await new_meeting(client, w)
    link = await _link(client, w["guardian"])

    async def count() -> int:
        return len(_events(await _body(client, link)))

    consent = "UPDATE guardianships SET consent_status = :s WHERE guardian_id = :g"
    guardian, child = uuid.UUID(w["guardian"]["id"]), uuid.UUID(w["a1"]["id"])
    membership = uuid.UUID(w["a1"]["membership_id"])
    assert await count() == 1
    await execute(consent, s="REJECTED", g=guardian)
    assert await count() == 0
    await execute(consent, s="APPROVED", g=guardian)
    assert await count() == 1
    await execute("UPDATE club_memberships SET status = 'ENDED', ended_at = now() WHERE id = :id", id=membership)
    assert await count() == 0
    await execute("UPDATE club_memberships SET status = 'ACTIVE', ended_at = NULL WHERE id = :id", id=membership)
    assert await count() == 1
    await execute("UPDATE users SET is_minor = false, birth_date = :b WHERE id = :u",
                  b=DAY - timedelta(days=20 * 366), u=child)
    assert await count() == 0


@requires_db
async def test_the_feed_window(client, factory, monkeypatch):
    # Sunday in UTC, still Saturday night in Matamoros: each club counts from its own today.
    monkeypatch.setattr(club_time, "utcnow", lambda: datetime(2027, 3, 14, 4, 30, tzinfo=timezone.utc))
    for zone, today in (("America/Matamoros", date(2027, 3, 13)), (None, date(2027, 3, 14))):
        w = await agenda_world(factory, f"window-{zone is None}", zone=zone)
        for offset in (-31, -30, 180, 181):
            await execute(
                "INSERT INTO club_meetings (id, club_id, held_on, kind, title)"
                " VALUES (gen_random_uuid(), :c, :on, 'REUNION', :t)",
                c=uuid.UUID(w["club"]["id"]), on=today + timedelta(days=offset), t=f"día {offset}")
        events = _events(await _body(client, await _link(client, w["a1"])))
        assert [event["SUMMARY"].partition(" (")[0] for event in events] == ["día -30", "día 180"], zone


@requires_db
async def test_the_hierarchy_gets_no_club_in_its_feed(client, factory):
    w = await agenda_world(factory, "hierarchy")
    await new_meeting(client, w)
    body = await _body(client, await _link(client, w["admin"]))
    assert body.startswith("BEGIN:VCALENDAR\r\n") and body.endswith("END:VCALENDAR\r\n")
    assert _events(body) == []


@requires_db
async def test_120_reads_an_hour_per_link(client, factory, limits_on):  # noqa: F811
    one, other = await factory.user("limit-one"), await factory.user("limit-other")
    old = await _link(client, one)
    link, others = await _link(client, one), await _link(client, other)
    for _ in range(3):   # a dead link spends nothing
        assert (await client.get(old)).status_code == 404
    for _ in range(120):
        assert (await client.get(link)).status_code == 200
    refused = await client.get(link)
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 0
    assert (await client.get(others)).status_code == 200
    for _ in range(125):
        assert (await client.get(FEED)).status_code == 404
    # A new link is no way around it: the limit goes by its owner.
    assert (await client.get(await _link(client, one))).status_code == 429


# ----------------------------------------------------------------------------
# The secret, out of the logs
# ----------------------------------------------------------------------------
def test_the_secret_stays_out_of_logs_and_sentry(monkeypatch):
    hide = NoTicketInAccessLog()

    def logged(path: str) -> str:
        record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                                   '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "GET", path, "1.1", 200), None)
        assert hide.filter(record) is True
        return record.getMessage()

    assert logged(FEED) == f'1.2.3.4:5 - "GET {HIDDEN} HTTP/1.1" 200'
    assert SECRET not in logged(FEED + "?v=2") and HIDDEN in logged(FEED + "?v=2")
    for other in ("/api/v1/honors?page=2", "/api/v1/users/7/agenda/feed", "/api/v1/users/7/agenda?from=2027-01-01"):
        assert f"GET {other} HTTP" in logged(other)

    assert monitoring.hide_feed_secret(f"GET {FEED}?v=1#x y") == f"GET {HIDDEN}?v=1#x y"
    # Inside the text of something else, only the address goes.
    for quote in ("'", '"'):
        written = f"{{{quote}path{quote}: {quote}%s{quote}, {quote}n{quote}: 1}}"
        assert monitoring.hide_feed_secret(written % FEED) == written % HIDDEN
    assert monitoring.hide_feed_secret(f"{FEED},{FEED}") == f"{HIDDEN},{HIDDEN}"

    import sentry_sdk
    given = {}
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: given.update(kwargs))
    monkeypatch.setattr(monitoring.settings, "SENTRY_DSN", "https://key@sentry.test/1")
    monkeypatch.setattr(monitoring.settings, "SENTRY_DEBUG_MODE", True)
    assert monitoring.init_sentry() is True
    for clean in (monitoring.before_send, given["before_send_transaction"]):
        event = {
            "request": {"url": f"https://api.test{FEED}", "method": "GET"},
            "transaction": FEED,
            "breadcrumbs": {"values": [{"message": f"GET {FEED}", "data": {"url": FEED}}, {"category": "query"}]},
            "spans": [{"description": f"GET {FEED}", "data": {"http.target": FEED}}],
            # What the SDK writes of the variables of each frame.
            "exception": {"values": [{"type": "ValueError", "value": f"bad {FEED}", "stacktrace": {"frames": [
                {"function": "app", "lineno": 7, "vars": {
                    "scope": {"path": f"'{FEED}'", "path_params": {"secret": f"'{SECRET}'"}}}},
                {"function": "run", "vars": {"values": {"secret": f"'{SECRET}'"},
                                             "solved": f"SolvedDependency(values={{'secret': '{SECRET}'}})"}},
            ]}}]},
        }
        cleaned = clean(event, {})
        assert SECRET not in str(cleaned)
        assert cleaned["request"] == {"url": f"https://api.test{HIDDEN}", "method": "GET"}
        assert cleaned["transaction"] == HIDDEN
        assert cleaned["exception"]["values"][0]["stacktrace"]["frames"][0]["lineno"] == 7
    # An address with something else in that place does not take its letters out of the event.
    odd = {"request": {"url": "https://api.test/api/v1/agenda/feed/a.ics"}, "message": "a banana"}
    assert monitoring.before_send(odd, {})["message"] == "a banana"
