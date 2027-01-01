"""Carpeta de la clase — the live channel (D6): who hears of a change, when, and how it is written."""
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import SessionLocal, engine
from app.models import HonorEnrollment, User
from app.routers.live import (
    STREAM_PATH,
    LiveStream,
    NoTicketInAccessLog,
    hide_ticket_from_access_log,
)
from app.security import (
    TOKEN_LIVE,
    _create_token,
    create_access_token,
    create_live_ticket,
    utcnow,
)
from app.services import live, portfolio
from tests.conftest import fetch_all, module_factory, requires_db
from tests.folder_helpers import ENROLLMENTS, class_world, enroll_class
from tests.join_helpers import execute
from tests.test_club_classes import _program
from tests.test_portfolio import (  # noqa: F401 (r2: fixture)
    EVIDENCES,
    _enroll,
    _honor,
    _review,
    _submit,
    r2,
)

factory = module_factory("live")

TICKET = "/api/v1/live/ticket"
PING, BYE = b": ping\n\n", b"event: bye\ndata: {}\n\n"


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(live, "HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(live, "LIFETIME_SECONDS", 0.05)


async def _all_topics(person) -> frozenset[str]:
    async with SessionLocal() as db:
        return await live.topics_for(db, await db.get(User, uuid.UUID(person["id"])))


async def _topics(person) -> frozenset[str]:
    """Without the agendas, which `tests/test_live_agenda.py` covers."""
    return frozenset(t for t in await _all_topics(person) if not t.startswith("agenda:"))


@asynccontextmanager
async def listening(w, *keys):
    """Each person of `w` connected with their real topics: {key: subscription}."""
    subs = {}
    try:
        for key in keys:
            subs[key] = live.broker.subscribe(uuid.UUID(w[key]["id"]), await _all_topics(w[key]))
        yield subs
    finally:
        for sub in subs.values():
            live.broker.unsubscribe(sub)


def _told(card) -> list[dict]:
    return [{"kind": "enrollment", "id": card["id"]}]


def _enforce_letters(monkeypatch) -> None:
    monkeypatch.setattr(
        settings, "LEADER_VERIFICATION_ENFORCED_FROM", utcnow().date() - timedelta(days=1)
    )


# ----------------------------------------------------------------------------
# The broker and what the stream writes
# ----------------------------------------------------------------------------
async def test_the_stream_pings_tells_and_says_goodbye(fast):
    sub = live.Broker().subscribe(uuid.uuid4(), frozenset({"user:a"}))
    stream = live.events(sub)
    assert await anext(stream) == PING
    assert await anext(stream) == PING
    rest = [chunk async for chunk in stream]
    assert rest[-1] == BYE and set(rest[:-1]) <= {PING}


async def test_a_change_is_written_as_the_contract_says():
    broker, entity = live.Broker(), uuid.uuid4()
    sub = broker.subscribe(uuid.uuid4(), frozenset({"user:a", "club:c"}))
    stream = live.events(sub)
    assert await anext(stream) == PING
    broker.publish({"user:a", "club:c"}, "enrollment", entity)
    broker.publish({"user:b"}, "enrollment", uuid.uuid4())
    assert await anext(stream) == (
        f'event: change\ndata: {{"kind":"enrollment","id":"{entity}"}}\n\n').encode()
    assert sub.take() == []
    await stream.aclose()


async def test_a_busy_stream_still_ends(fast):
    broker = live.Broker()
    sub = broker.subscribe(uuid.uuid4(), frozenset({"user:a"}))
    last = None
    async for chunk in live.events(sub):
        last = chunk
        broker.publish({"user:a"}, "enrollment", uuid.uuid4())
    assert last == BYE


def test_a_slow_client_does_not_pile_up():
    broker, entity = live.Broker(), uuid.uuid4()
    sub = broker.subscribe(uuid.uuid4(), frozenset({"user:a"}))
    for _ in range(3):
        broker.publish({"user:a"}, "enrollment", entity)
    assert sub.take() == [{"kind": "enrollment", "id": str(entity)}]
    assert sub.take() == []
    broker.unsubscribe(sub)
    broker.publish({"user:a"}, "enrollment", entity)
    assert sub.take() == []


def test_five_connections_per_person():
    broker, person = live.Broker(), uuid.uuid4()
    subs = [broker.subscribe(person, frozenset()) for _ in range(5)]
    with pytest.raises(live.TooManyConnections):
        broker.subscribe(person, frozenset())
    broker.subscribe(uuid.uuid4(), frozenset())
    broker.unsubscribe(subs[0])
    broker.unsubscribe(subs[0])
    assert broker.connections(person) == 4


async def _vanish(send, receive=None) -> uuid.UUID:
    person = uuid.uuid4()
    response = LiveStream(live.broker.subscribe(person, frozenset()))
    assert live.broker.connections(person) == 1

    async def silent():
        return {"type": "http.disconnect"}

    scope = {"type": "http", "asgi": {"spec_version": "2.3" if receive is None else "2.4"}}
    try:
        await response(scope, receive or silent, send)
    except Exception:  # noqa: BLE001 — whatever the server raises, the place is what matters
        pass
    return person


async def test_a_client_that_vanishes_frees_its_place():
    started = []

    async def gone(message):
        started.append(message["type"])
        raise OSError("gone")

    async def never():
        raise AssertionError("not read")

    # The very first write fails: the generator never starts.
    assert live.broker.connections(await _vanish(gone, never)) == 0
    assert started == ["http.response.start"]

    async def quiet(message):
        pass

    # The server says it left while the stream waits for its heartbeat.
    assert live.broker.connections(await _vanish(quiet)) == 0


# ----------------------------------------------------------------------------
# The topics of a connection (D8)
# ----------------------------------------------------------------------------
@requires_db
async def test_the_topics_of_each_role(client, factory):
    w = await class_world(factory, "topics")
    own = {key: f"user:{person['id']}" for key, person in w.items()
           if isinstance(person, dict) and "headers" in person}
    club, ua, up = f"club:{w['club']['id']}", f"unit:{w['ua']}", f"unit:{w['up']}"
    expected = {"a1": set(), "a2": set(), "waiting": set(), "sec_a": set(), "admin": set(),
                "guardian": {own["a1"]}, "cou_a": {ua}, "cou_p": {up},
                "ins_a": {club}, "dir_a": {club}, "director": {club}}
    for key, extra in expected.items():
        assert await _topics(w[key]) == {own[key]} | extra, key


@requires_db
async def test_an_unverified_instructor_has_no_club(client, factory):
    w = await class_world(factory, "unverified")
    await execute("UPDATE users SET verification_status = 'PENDING' WHERE id = :u",
                  u=uuid.UUID(w["ins_a"]["id"]))
    assert await _topics(w["ins_a"]) == {f"user:{w['ins_a']['id']}"}


@requires_db
async def test_a_blocked_director_has_no_topics_of_the_club(client, factory):
    w = await class_world(factory, "blocked")
    director = w["director"]
    own, club, unit = f"user:{director['id']}", f"club:{w['club']['id']}", f"unit:{w['ua']}"
    await execute("UPDATE club_units SET counselor_id = :c WHERE id = :u",
                  c=uuid.UUID(director["id"]), u=uuid.UUID(w["ua"]))
    assert await _topics(director) == {own, club, unit}
    await execute("UPDATE users SET club_approval = 'PENDING' WHERE id = :u",
                  u=uuid.UUID(director["id"]))
    assert await _topics(director) == {own}


@requires_db
async def test_a_secretary_who_leads_a_unit_hears_of_it(client, factory):
    w = await class_world(factory, "leads")
    await execute("UPDATE club_units SET counselor_id = :c WHERE id = :u",
                  c=uuid.UUID(w["sec_a"]["id"]), u=uuid.UUID(w["ua"]))
    assert await _topics(w["sec_a"]) == {f"user:{w['sec_a']['id']}", f"unit:{w['ua']}"}


@requires_db
async def test_topics_ask_for_the_church_letter(client, factory, monkeypatch):
    w = await class_world(factory, "letter")
    _enforce_letters(monkeypatch)
    for key in ("cou_a", "ins_a"):
        assert await _topics(w[key]) == {f"user:{w[key]['id']}"}, key


@requires_db
async def test_a_guardianship_ends_at_18(client, factory):
    w = await class_world(factory, "adult")
    own, child = f"user:{w['guardian']['id']}", f"user:{w['a1']['id']}"
    # Without a birth date, having a guardian is what makes them a minor.
    await execute("UPDATE users SET is_minor = false WHERE id = :u", u=uuid.UUID(w["a1"]["id"]))
    assert await _topics(w["guardian"]) == {own, child}
    await execute("UPDATE users SET birth_date = :b WHERE id = :u",
                  b=utcnow().date() - timedelta(days=20 * 366), u=uuid.UUID(w["a1"]["id"]))
    assert await _topics(w["guardian"]) == {own}


# ----------------------------------------------------------------------------
# What is told, and to whom
# ----------------------------------------------------------------------------
@requires_db
async def test_a_change_reaches_whom_it_concerns(client, factory):
    w = await class_world(factory, "reach")
    card = await enroll_class(client, w["a1"], w["program"])
    async with listening(w, "a1", "guardian", "cou_a", "ins_a", "director", "cou_p", "a2", "sec_a",
                         "waiting", "admin", "x1") as subs:
        assert (await _submit(client, w["a1"], card["id"], 1)).status_code == 200
        assert {key for key, sub in subs.items() if sub.take() == _told(card)} == {
            "a1", "guardian", "cou_a", "ins_a", "director"}
        assert [key for key, sub in subs.items() if sub.take()] == []


@requires_db
async def test_nothing_is_told_when_the_transaction_rolls_back(client, factory):
    w = await class_world(factory, "rollback")
    card = await enroll_class(client, w["a1"], w["program"])
    card_id = uuid.UUID(card["id"])
    async with listening(w, "a1") as subs, SessionLocal() as db:
        await portfolio.touch(db, await db.get(HonorEnrollment, card_id))
        await db.rollback()
        await db.commit()
        assert subs["a1"].take() == []
        # Closed without a commit, and the session used again.
        await portfolio.touch(db, await db.get(HonorEnrollment, card_id))
        await db.close()
        await db.get(HonorEnrollment, card_id)
        await db.commit()
        assert subs["a1"].take() == []
        async with db.begin_nested():
            await portfolio.touch(db, await db.get(HonorEnrollment, card_id))
        assert subs["a1"].take() == []  # a savepoint is not a commit
        savepoint = await db.begin_nested()
        await savepoint.rollback()  # ...and undoing another one loses nothing
        await db.commit()
        assert subs["a1"].take() == _told(card)
        await db.commit()
        assert subs["a1"].take() == []


@requires_db
async def test_a_commit_that_fails_tells_nothing(client, factory):
    w = await class_world(factory, "failed")
    card = await enroll_class(client, w["a1"], w["program"])
    async with listening(w, "a1") as subs, SessionLocal() as db:
        await portfolio.touch(db, await db.get(HonorEnrollment, uuid.UUID(card["id"])))
        # A deferred constraint is checked by the COMMIT itself.
        await db.execute(text("CREATE TEMP TABLE twice (n int UNIQUE DEFERRABLE INITIALLY DEFERRED)"))
        await db.execute(text("INSERT INTO twice VALUES (1), (1)"))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()
        await db.commit()
        assert subs["a1"].take() == []


@requires_db
async def test_a_broken_channel_does_not_break_the_request(client, factory, monkeypatch, caplog):
    w = await class_world(factory, "broken")
    card = await enroll_class(client, w["a1"], w["program"])

    def publish(topics, kind, entity_id):
        raise RuntimeError(f"{topics} {entity_id}")

    monkeypatch.setattr(live.broker, "publish", publish)
    assert (await _submit(client, w["a1"], card["id"], 1)).status_code == 200
    [saved] = await fetch_all(
        "SELECT status FROM requirement_progress WHERE enrollment_id = :e AND requirement_position = 1",
        e=uuid.UUID(card["id"]))
    assert saved["status"] == "SUBMITTED"
    [record] = [r for r in caplog.records if r.name == live.__name__]
    assert record.getMessage() == "live channel: a change was not published (RuntimeError)"
    assert record.exc_info is None  # its text could name people


@requires_db
async def test_every_mutation_of_the_folder_is_told(client, factory, r2):  # noqa: F811
    w = await class_world(factory, "mutations")
    card = await enroll_class(client, w["a1"], w["program"])
    member, url = w["a1"]["headers"], f"{ENROLLMENTS}/{card['id']}/requirements/1"
    requirement = (await fetch_all(
        "SELECT program_requirement_id AS id FROM requirement_progress"
        " WHERE enrollment_id = :e AND requirement_position = 2", e=uuid.UUID(card["id"])))[0]["id"]

    async with listening(w, "cou_a") as subs:
        async def told(call, status=200) -> list[dict]:
            response = await call
            assert response.status_code == status, response.text
            return subs["cou_a"].take()

        assert await told(client.put(url, json={"member_note": "Borrador"}, headers=member)) == _told(card)
        assert await told(_submit(client, w["a1"], card["id"], 1)) == _told(card)
        assert await told(_submit(client, w["a1"], card["id"], 1, "PENDING")) == _told(card)

        reserved = await client.post(f"{url}/evidences", headers=member,
                                     json={"content_type": "image/jpeg", "size_bytes": 2048})
        assert reserved.status_code == 201, reserved.text
        assert subs["cou_a"].take() == []  # nothing to see until the file is there
        r2.store_last_upload(2048, "image/jpeg")
        photo = f"{EVIDENCES}/{reserved.json()['evidence']['id']}"
        assert await told(client.post(f"{photo}/complete", headers=member)) == _told(card)
        assert await told(client.delete(photo, headers=member), 204) == _told(card)

        assert await told(_review(client, w["cou_a"], card["id"], 1), 409) == []  # not sent
        assert await told(_submit(client, w["a1"], card["id"], 1)) == _told(card)
        assert await told(_review(client, w["cou_a"], card["id"], 1)) == _told(card)
        assert await told(client.post(
            f"/api/v1/clubs/{w['club']['id']}/classes/{w['program']['id']}/sign",
            json={"entries": [{"enrollment_id": card["id"], "requirement_id": str(requirement)}]},
            headers=w["director"]["headers"])) == _told(card)


@requires_db
async def test_an_investiture_is_told(client, factory, monkeypatch):
    w = await class_world(factory, "invest")
    monkeypatch.setattr(settings, "ISSUER_ORGANIZATION_CODE", w["issuer_code"])
    card = await enroll_class(client, w["a1"], w["program"])
    rows = await fetch_all(
        "SELECT program_requirement_id AS id FROM requirement_progress WHERE enrollment_id = :e",
        e=uuid.UUID(card["id"]))
    assert len(rows) == 4
    base = f"/api/v1/clubs/{w['club']['id']}/classes/{w['program']['id']}"
    entries = [{"enrollment_id": card["id"], "requirement_id": str(row["id"])} for row in rows]
    async with listening(w, "a1", "guardian", "cou_a") as subs:
        signed = await client.post(f"{base}/sign", json={"entries": entries},
                                   headers=w["director"]["headers"])
        assert signed.json() == {"signed": 4, "skipped": []}
        assert {key: sub.take() for key, sub in subs.items()} == dict.fromkeys(subs, _told(card))
        invested = await client.post(f"{base}/invest", json={"enrollment_ids": [card["id"]]},
                                     headers=w["director"]["headers"])
        assert [row["enrollment_id"] for row in invested.json()["invested"]] == [card["id"]]
        assert {key: sub.take() for key, sub in subs.items()} == dict.fromkeys(subs, _told(card))


@asynccontextmanager
async def no_commit(monkeypatch):
    """Every request in here fails when it tries to commit."""
    async def commit(self):
        raise RuntimeError("no commit")

    with monkeypatch.context() as broken:
        broken.setattr(AsyncSession, "commit", commit)
        with pytest.raises(RuntimeError, match="no commit"):
            yield


async def _told_once_committed(monkeypatch, subs, call) -> tuple[dict, dict]:
    """`call()` with a commit that fails tells nobody; then for real.
    -> (its answer, what each one heard)"""
    async with no_commit(monkeypatch):
        await call()
    assert {key: sub.take() for key, sub in subs.items()} == dict.fromkeys(subs, [])
    response = await call()
    assert response.status_code in (200, 201), response.text
    return response.json(), {key: sub.take() for key, sub in subs.items()}


@requires_db
async def test_a_new_enrollment_is_told(client, factory, monkeypatch):
    w = await class_world(factory, "enroll")
    async with listening(w, "a1", "guardian", "cou_a", "director", "a2", "cou_p") as subs:
        card, heard = await _told_once_committed(monkeypatch, subs, lambda: client.post(
            ENROLLMENTS, json={"program_id": w["program"]["id"]}, headers=w["a1"]["headers"]))
        everyone = dict.fromkeys(("a1", "guardian", "cou_a", "director"), _told(card))
        assert heard == {**everyone, "a2": [], "cou_p": []}
        again = await client.post(ENROLLMENTS, json={"program_id": w["program"]["id"]},
                                  headers=w["a1"]["headers"])
        assert again.json()["id"] == card["id"] and subs["a1"].take() == []  # it was already there


@requires_db
async def test_the_enrollments_of_the_club_are_told(client, factory, monkeypatch):
    w = await class_world(factory, "bulk")
    async with listening(w, "a1", "guardian", "cou_a", "director", "a2", "cou_p") as subs:
        body, heard = await _told_once_committed(monkeypatch, subs, lambda: client.post(
            f"/api/v1/clubs/{w['club']['id']}/classes/{w['program']['id']}/enroll",
            json={"membership_ids": [w["a1"]["membership_id"], w["a2"]["membership_id"]]},
            headers=w["dir_a"]["headers"]))
        card = {row["membership_id"]: {"id": row["enrollment_id"]} for row in body["enrolled"]}
        a1, a2 = (_told(card[w[key]["membership_id"]]) for key in ("a1", "a2"))
        assert heard.pop("director") in (a1 + a2, a2 + a1)
        assert heard == {"a1": a1, "guardian": a1, "cou_a": a1, "a2": a2, "cou_p": []}


async def _hours_class(client, factory, w, label: str, category: str) -> dict:
    """`a1` enrolled in a class that asks for 5 of `category`."""
    program = await _program(factory, label, hours_positions=(1,), ministry="adventurers")
    await execute("UPDATE program_requirements SET activity_category = :c"
                  " WHERE program_id = :p AND kind = 'HOURS'", c=category, p=uuid.UUID(program["id"]))
    return await enroll_class(client, w["a1"], program)


async def _hours(client, card, person) -> dict:
    detail = await client.get(f"{ENROLLMENTS}/{card['id']}", headers=person["headers"])
    return detail.json()["requirements"][0]["quantity"]


@requires_db
async def test_hours_that_do_not_complete_the_requirement_are_told(client, factory, monkeypatch):
    w = await class_world(factory, "hours")
    await enroll_class(client, w["a1"], w["program"])  # asks for no hours: never told below
    card = await _hours_class(client, factory, w, "horas", "SERVICE")
    await _hours_class(client, factory, w, "reuniones", "ATTENDANCE")
    logs, today = "/api/v1/activity/logs", utcnow().date()

    def outing(**fields):
        return client.post(logs, headers=w["director"]["headers"], json={
            "category": "SERVICE", "performed_on": today.isoformat(), "quantity": 1,
            "description": "Limpieza", "user_ids": [w["a1"]["id"]], **fields})

    async with listening(w, "a1", "guardian", "cou_a", "director", "a2") as subs:
        told = {**dict.fromkeys(("a1", "guardian", "cou_a", "director"), _told(card)), "a2": []}
        nothing = dict.fromkeys(subs, [])

        def heard():
            return {key: sub.take() for key, sub in subs.items()}

        _, first = await _told_once_committed(monkeypatch, subs, outing)
        assert first == told and await _hours(client, card, w["a1"]) == {"approved": 1, "target": 5}
        assert (await outing(performed_on=(today - timedelta(days=2)).isoformat())).status_code == 201
        assert heard() == nothing  # done before the class started: it does not count

        mine = await client.post(logs, headers=w["a1"]["headers"], json={
            "category": "SERVICE", "performed_on": today.isoformat(), "quantity": 2,
            "description": "Visita"})
        assert mine.status_code == 201 and heard() == nothing  # nobody approved it yet

        def decide(verdict):
            return client.post(f"{logs}/{mine.json()[0]['id']}/decision", headers=w["director"]["headers"],
                               json={"status": verdict, "note": "Revisado"})

        assert (await decide("REJECTED")).status_code == 200 and heard() == nothing
        _, approved = await _told_once_committed(monkeypatch, subs, lambda: decide("APPROVED"))
        assert approved == told and await _hours(client, card, w["a1"]) == {"approved": 3, "target": 5}
        assert (await decide("APPROVED")).status_code == 200 and heard() == nothing
        assert (await decide("REJECTED")).status_code == 200 and heard() == told


@requires_db
async def test_attendance_that_does_not_complete_the_requirement_is_told(client, factory, monkeypatch):
    w = await class_world(factory, "attendance")
    await _hours_class(client, factory, w, "servicio", "SERVICE")
    card = await _hours_class(client, factory, w, "asistencia", "ATTENDANCE")
    meetings = f"/api/v1/clubs/{w['club']['id']}/meetings"
    meeting = await client.post(meetings, headers=w["director"]["headers"], json={
        "held_on": utcnow().date().isoformat(), "kind": "REUNION", "title": "Nudos"})
    assert meeting.status_code == 201, meeting.text

    def take(status):
        return client.put(f"{meetings}/{meeting.json()['id']}/attendance", headers=w["director"]["headers"],
                          json={"entries": [{"membership_id": w["a1"]["membership_id"], "status": status}]})

    async with listening(w, "a1", "guardian", "cou_a", "director", "a2") as subs:
        told = {**dict.fromkeys(("a1", "guardian", "cou_a", "director"), _told(card)), "a2": []}
        _, heard = await _told_once_committed(monkeypatch, subs, lambda: take("PRESENT"))
        assert heard == told and await _hours(client, card, w["a1"]) == {"approved": 1, "target": 5}
        assert (await take("LATE")).status_code == 200
        assert {key: sub.take() for key, sub in subs.items()} == dict.fromkeys(subs, [])  # still there
        assert (await take("ABSENT")).status_code == 200
        assert {key: sub.take() for key, sub in subs.items()} == told


@requires_db
async def test_a_revoked_certificate_is_told(client, factory, monkeypatch):
    w = await class_world(factory, "revoke")
    monkeypatch.setattr(settings, "ISSUER_ORGANIZATION_CODE", w["issuer_code"])
    card = await enroll_class(client, w["a1"], w["program"])
    rows = await fetch_all(
        "SELECT program_requirement_id AS id FROM requirement_progress WHERE enrollment_id = :e",
        e=uuid.UUID(card["id"]))
    base = f"/api/v1/clubs/{w['club']['id']}/classes/{w['program']['id']}"
    signed = await client.post(f"{base}/sign", headers=w["director"]["headers"], json={
        "entries": [{"enrollment_id": card["id"], "requirement_id": str(row["id"])} for row in rows]})
    assert signed.json()["signed"] == len(rows)
    invested = await client.post(f"{base}/invest", json={"enrollment_ids": [card["id"]]},
                                 headers=w["director"]["headers"])
    assert len(invested.json()["invested"]) == 1
    [saved] = await fetch_all("SELECT certificate_id AS id FROM honor_enrollments WHERE id = :e",
                              e=uuid.UUID(card["id"]))
    async with listening(w, "a1", "guardian", "cou_a", "director", "a2") as subs:
        _, heard = await _told_once_committed(monkeypatch, subs, lambda: client.post(
            f"/api/v1/portfolio/certificates/{saved['id']}/revoke",
            json={"reason": "Se emitió por error"}, headers=w["admin"]["headers"]))
        assert heard == {**dict.fromkeys(("a1", "guardian", "cou_a", "director"), _told(card)), "a2": []}


@requires_db
async def test_an_honor_is_not_told_to_the_unit(client, factory):
    w = await class_world(factory, "honor")
    card = await _enroll(client, w["a1"], await _honor(factory, "honor-x"))
    async with listening(w, "a1", "director", "cou_a") as subs:
        assert (await _submit(client, w["a1"], card["id"], 1)).status_code == 200
        assert {key: sub.take() for key, sub in subs.items()} == {
            "a1": _told(card), "director": _told(card), "cou_a": []}


# ----------------------------------------------------------------------------
# The pass and the stream over HTTP
# ----------------------------------------------------------------------------
@requires_db
async def test_the_ticket(client, factory, monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://api.test/")
    person = await factory.user("ticket")
    assert (await client.post(TICKET)).status_code == 401
    response = await client.post(TICKET, headers=person["headers"])
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"ticket", "expires_in", "stream_url"}
    assert body["expires_in"] == 60
    assert body["stream_url"] == "https://api.test/api/v1/live/stream"
    assert response.headers["cache-control"] == "no-store"
    # It opens the stream and nothing else.
    as_session = {"Authorization": f"Bearer {body['ticket']}"}
    assert (await client.get("/api/v1/portfolio/me", headers=as_session)).status_code == 401


@requires_db
async def test_the_stream_refuses_a_bad_ticket(client, factory):
    person = await factory.user("refused")
    suspended = await factory.user("suspended", status="SUSPENDED")
    bad = {"none": {}, "junk": {"ticket": "x"},
           "session": {"ticket": create_access_token(person["id"])},
           "expired": {"ticket": create_live_ticket(person["id"], lifetime=timedelta(seconds=-1))},
           "suspended": {"ticket": create_live_ticket(suspended["id"])},
           "nobody": {"ticket": create_live_ticket(uuid.uuid4())}}
    for case, params in bad.items():
        response = await client.get(STREAM_PATH, params=params)
        assert response.status_code == 401, case
        assert response.headers["access-control-allow-origin"] == "*", case


@requires_db
async def test_the_stream_over_http(client, factory, fast):
    person = await factory.user("stream")
    person_id = uuid.UUID(person["id"])
    ticket = {"ticket": create_live_ticket(person["id"])}
    response = await client.get(STREAM_PATH, params=ticket)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert "no-store" in response.headers["cache-control"]
    assert response.headers["x-accel-buffering"] == "no"
    assert response.content.startswith(PING) and response.content.endswith(BYE)
    assert live.broker.connections(person_id) == 0
    assert engine.pool.checkedout() == 0

    subs = [live.broker.subscribe(person_id, frozenset()) for _ in range(5)]
    queries = []

    def count(conn, cursor, statement, *_):
        queries.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        refused = await client.get(STREAM_PATH, params={"ticket": create_live_ticket(person["id"])})
        assert refused.status_code == 429
        assert refused.json() == {"detail": "too_many_connections"}
        assert refused.headers["access-control-allow-origin"] == "*"
        assert queries == []  # a client that keeps retrying costs nothing
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)
        for sub in subs:
            live.broker.unsubscribe(sub)


@requires_db
async def test_a_ticket_opens_one_stream(client, factory, fast):
    """The pass travels in the address, so it may end up in a log: read there, it opens nothing."""
    person = await factory.user("once")
    ticket = {"ticket": create_live_ticket(person["id"])}
    assert (await client.get(STREAM_PATH, params=ticket)).status_code == 200
    again = await client.get(STREAM_PATH, params=ticket)
    assert again.status_code == 401
    assert again.json() == {"detail": "invalid_ticket"}
    assert again.headers["access-control-allow-origin"] == "*"
    # Another pass of the same person is another pass.
    other = {"ticket": create_live_ticket(person["id"])}
    assert (await client.get(STREAM_PATH, params=other)).status_code == 200


@requires_db
async def test_a_ticket_refused_for_being_full_is_spent_too(client, factory, fast):
    person = await factory.user("fullonce")
    person_id = uuid.UUID(person["id"])
    ticket = {"ticket": create_live_ticket(person["id"])}
    subs = [live.broker.subscribe(person_id, frozenset()) for _ in range(5)]
    try:
        assert (await client.get(STREAM_PATH, params=ticket)).status_code == 429
    finally:
        for sub in subs:
            live.broker.unsubscribe(sub)
    assert (await client.get(STREAM_PATH, params=ticket)).status_code == 401


@requires_db
async def test_a_ticket_without_a_number_opens_nothing(client, factory):
    """What the API signed before passes had a number."""
    person = await factory.user("numberless")
    old = _create_token(person["id"], TOKEN_LIVE, timedelta(seconds=60))
    assert (await client.get(STREAM_PATH, params={"ticket": old})).status_code == 401


def test_spent_tickets_are_forgotten_once_they_expire():
    spent = live.SpentTickets()
    assert spent.spend("a", expires=100.0, now=50.0) is True
    assert spent.spend("a", expires=100.0, now=60.0) is False
    assert spent.spend("b", expires=160.0, now=70.0) is True
    assert len(spent) == 2
    # Expired, the signature already refuses it: no need to remember it.
    assert spent.spend("c", expires=200.0, now=150.0) is True
    assert len(spent) == 2
    assert spent.spend("b", expires=160.0, now=155.0) is False
    for bad in (None, "", 7):
        assert spent.spend(bad, expires=100.0, now=50.0) is False


def test_the_ticket_stays_out_of_the_access_log():
    hide = NoTicketInAccessLog()

    def line(path):
        record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                                   '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "GET", path, "1.1", 200), None)
        assert hide.filter(record) is True
        return record.getMessage()

    assert line(STREAM_PATH + "?ticket=abc.def.ghi") == f'1.2.3.4:5 - "GET {STREAM_PATH} HTTP/1.1" 200'
    assert line(STREAM_PATH) == f'1.2.3.4:5 - "GET {STREAM_PATH} HTTP/1.1" 200'
    # Any other line is left as it is.
    assert "?page=2" in line("/api/v1/honors?page=2")
    odd = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, "plain", None, None)
    assert hide.filter(odd) is True and odd.getMessage() == "plain"


def test_the_access_log_filter_is_installed_once():
    access = logging.getLogger("uvicorn.access")
    hide_ticket_from_access_log()
    hide_ticket_from_access_log()
    assert sum(isinstance(f, NoTicketInAccessLog) for f in access.filters) == 1


@requires_db
async def test_an_open_stream_holds_no_database_connection(client, factory, monkeypatch):
    person = await factory.user("idle")
    held = []

    async def events(sub):
        held.append((sub.topics, engine.pool.checkedout()))
        yield PING

    monkeypatch.setattr(live, "events", events)
    response = await client.get(STREAM_PATH, params={"ticket": create_live_ticket(person["id"])})
    assert response.content == PING
    assert held == [(frozenset({f"user:{person['id']}"}), 0)]


@requires_db
async def test_only_the_stream_is_open_to_any_origin(client, factory, fast):
    person = await factory.user("origins")
    ours, other = settings.cors_list[0], "https://club.test"
    for origin in (ours, other):
        response = await client.get(STREAM_PATH, headers={"Origin": origin},
                                    params={"ticket": create_live_ticket(person["id"])})
        assert response.status_code == 200
        assert response.headers.get_list("access-control-allow-origin") == ["*"]
        assert "access-control-allow-credentials" not in response.headers
    ticket = {origin: await client.post(TICKET, headers={**person["headers"], "Origin": origin})
              for origin in (ours, other)}
    assert "access-control-allow-origin" not in ticket[other].headers
    assert ticket[ours].headers["access-control-allow-origin"] == ours
