"""Agenda del club — the agenda of a person (D4): who reads it, which meetings and which items of
their plans it brings, and what never leaves."""
import json
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import event

from app.db import engine
from app.services import agenda, club_time
from tests.agenda_helpers import DAY, add_item, agenda_of, agenda_world, call, new_meeting
from tests.conftest import module_factory, requires_db
from tests.folder_helpers import enroll_class
from tests.join_helpers import execute
from tests.reach_helpers import into_unit, staff

factory = module_factory("agendaperson")

ENTRY = {"id", "held_on", "ends_on", "starts_at", "ends_at", "kind", "title", "place", "bring", "programme",
         "ministry", "cancelled", "cancel_reason", "updated_at", "plan"}
ITEM = {"id", "kind", "scope", "unit", "program", "requirement", "honor", "note", "enrollment_id", "done"}
NOT_FOUND = (404, {"detail": "user_not_found"})


async def _entries(client, viewer: dict, person: dict, club_id: str, **params) -> list[dict]:
    response = await agenda_of(client, viewer, person, club_id, **params)
    assert response.status_code == 200, response.text
    return response.json()["entries"]


async def _titles(client, person: dict, club_id: str, **params) -> list[str]:
    """The titles of their own agenda, in order."""
    return [entry["title"] for entry in await _entries(client, person, person, club_id, **params)]


async def _meeting_on(w: dict, held_on: date, title: str, *, ends_on: date | None = None,
                      starts_at: str | None = None) -> None:
    """A meeting of the whole club on a day that the API would not take."""
    await execute(
        "INSERT INTO club_meetings (id, club_id, held_on, kind, title, ends_on, starts_at)"
        " VALUES (gen_random_uuid(), :c, :on, 'REUNION', :t, :ends, CAST(CAST(:at AS text) AS time))",
        c=uuid.UUID(w["club"]["id"]), on=held_on, t=title, ends=ends_on, at=starts_at,
    )


async def _item(client, w: dict, meeting: dict, **body) -> dict:
    response = await add_item(client, w, meeting["id"], **body)
    assert response.status_code == 201, response.text
    return response.json()


def _class(w: dict, unit_id: str | None, requirement: int | None = 0) -> dict:
    return {
        "unit_id": unit_id, "kind": "CLASS", "program_id": w["program"]["id"],
        "requirement_id": None if requirement is None else w["program"]["requirements"][requirement],
    }


@requires_db
async def test_what_a_member_sees(client, factory):
    w = await agenda_world(factory, "member")
    club, req = w["club"]["id"], w["program"]["requirements"][0]
    whole = await new_meeting(client, w, starts_at="16:00", place="Templo", bring="Biblia", notes="Solo personal",
                              programme=[{"time": "16:00", "title": "Marchas"}])
    await new_meeting(client, w, actor="cou_p", held_on=(DAY + timedelta(days=7)).isoformat())   # pathfinders
    for body in ({"unit_id": None, "kind": "HONOR", "honor_id": w["honor"]["id"]},
                 {"unit_id": w["ua"], "kind": "CLASS", "program_id": w["program"]["id"], "requirement_id": req},
                 {"unit_id": w["u0"], "kind": "NOTE", "note": "De otra unidad"}):
        assert (await add_item(client, w, whole["id"], **body)).status_code == 201
    card = await enroll_class(client, w["a1"], w["program"])
    seen = (await agenda_of(client, w["a1"], w["a1"], club)).json()
    assert seen["club"] == {"id": club, "name": w["club_name"], "time_zone": "America/Matamoros"}
    [entry] = seen["entries"]
    assert set(entry) == ENTRY and all(set(item) == ITEM for item in entry["plan"])
    assert (entry["starts_at"], entry["place"], entry["bring"], entry["cancelled"]) == (
        "16:00", "Templo", "Biblia", False)
    assert entry["programme"] == [{"time": "16:00", "title": "Marchas"}]
    assert [(i["kind"], i["scope"]) for i in entry["plan"]] == [("HONOR", "all"), ("CLASS", "unit")]
    honor, lesson = entry["plan"]
    assert honor["honor"] == {**w["honor"], "image_url": None}
    assert (honor["unit"], honor["enrollment_id"], honor["done"]) == (None, None, False)
    assert lesson["unit"]["id"] == w["ua"]
    assert lesson["program"] == {"id": w["program"]["id"], "name": w["program"]["name"]}
    assert lesson["requirement"] == {"id": req, "label": "1.1", "text": "Requisito 1"}
    assert (lesson["enrollment_id"], lesson["done"]) == (card["id"], False)
    assert "Solo personal" not in json.dumps(seen)
    assert (await agenda_of(client, w["guardian"], w["a1"], club)).json() == seen


@requires_db
async def test_which_meetings_each_person_gets(client, factory):
    w = await agenda_world(factory, "which")
    club = w["club"]["id"]
    await new_meeting(client, w, title="club")
    await new_meeting(client, w, title="aventureros", ministry="adventurers")
    await new_meeting(client, w, title="conquistadores", ministry="pathfinders")
    adventurers, pathfinders = {"club", "aventureros"}, {"club", "conquistadores"}
    expected = {
        **dict.fromkeys(("a1", "a2", "sec_a", "ins_a", "dir_a", "cou_a"), adventurers),
        **dict.fromkeys(("p1", "cou_p"), pathfinders),
        "n1": {"club"},
        "director": adventurers | pathfinders,
    }
    assert {key: set(await _titles(client, w[key], club)) for key in expected} == expected
    await execute("UPDATE club_units SET counselor_id = :c WHERE id = :u",
                  c=uuid.UUID(w["cou_p"]["id"]), u=uuid.UUID(w["ua"]))
    assert set(await _titles(client, w["cou_p"], club)) == adventurers | pathfinders


@requires_db
async def test_which_items_each_person_gets(client, factory):
    w = await agenda_world(factory, "items")
    club = w["club"]["id"]
    meeting = await new_meeting(client, w)
    for note, unit_id in (("todos", None), ("ua", w["ua"]), ("up", w["up"]), ("u0", w["u0"])):
        await _item(client, w, meeting, unit_id=unit_id, kind="NOTE", note=note)

    async def notes(key: str) -> list[str]:
        [entry] = await _entries(client, w[key], w[key], club)
        return [item["note"] for item in entry["plan"]]

    expected = {
        "a1": ["todos", "ua"], "cou_a": ["todos", "ua"], "p1": ["todos", "up"],
        "a2": ["todos"], "n1": ["todos"], "dir_a": ["todos"], "director": ["todos"],
    }
    assert {key: await notes(key) for key in expected} == expected
    # It goes by the person of the agenda, not by whoever asks.
    [entry] = await _entries(client, w["director"], w["a1"], club)
    assert [item["note"] for item in entry["plan"]] == ["todos", "ua"]
    # And by the unit of today.
    await into_unit(w["a1"], w["u0"])
    assert await notes("a1") == ["todos", "u0"]


@requires_db
async def test_staff_without_a_ministry(client, factory):
    """Every ministry, as the staff of the whole club they are; and nothing more than anybody."""
    w = await agenda_world(factory, "nomin")
    club = w["club"]["id"]
    w["ins"] = await staff(factory, "nomin-ins", w["club"], "INSTRUCTOR")
    for title, ministry in (("club", None), ("aventureros", "adventurers"),
                            ("conquistadores", "pathfinders")):
        meeting = await new_meeting(client, w, title=title, ministry=ministry, notes="Solo personal")
        unit_id = w["up"] if ministry == "pathfinders" else w["ua"]
        await _item(client, w, meeting, unit_id=None, kind="NOTE", note="todos")
        await _item(client, w, meeting, unit_id=unit_id, kind="NOTE", note="De una unidad")
    response = await agenda_of(client, w["ins"], w["ins"], club)
    assert response.status_code == 200, response.text
    entries = response.json()["entries"]
    assert {entry["title"] for entry in entries} == {"club", "aventureros", "conquistadores"}
    assert [[item["note"] for item in entry["plan"]] for entry in entries] == [["todos"]] * 3
    assert all(set(entry) == ENTRY for entry in entries)
    for secret in ("Solo personal", "De una unidad", w["a1"]["id"], w["a1"]["membership_id"],
                   w["director"]["id"], "attendees", '"notes"'):
        assert secret not in response.text, secret


@requires_db
async def test_who_reads_the_agenda_of_a_person(client, factory):
    w = await agenda_world(factory, "who")
    club = w["club"]["id"]
    meeting = await new_meeting(client, w)

    async def answer(viewer: str) -> tuple:
        response = await agenda_of(client, w[viewer], w["a1"], club)
        return response.status_code, response.json()

    for viewer in ("a1", "guardian", "director", "dir_a", "ins_a", "admin"):
        status, body = await answer(viewer)
        assert status == 200, (viewer, body)
        assert [entry["id"] for entry in body["entries"]] == [meeting["id"]], viewer
    for viewer in ("waiting", "a2", "cou_a", "cou_p", "sec_a", "x1"):
        assert await answer(viewer) == NOT_FOUND, viewer
    assert (await agenda_of(client, None, w["a1"], club)).status_code == 401
    # Club staff read the agenda of this club only.
    other = await agenda_of(client, w["director"], w["a1"], w["other_club_id"])
    assert (other.status_code, other.json()) == NOT_FOUND

    consent = "UPDATE guardianships SET consent_status = :s WHERE guardian_id = :g"
    guardian = uuid.UUID(w["guardian"]["id"])
    await execute(consent, s="REJECTED", g=guardian)
    assert await answer("guardian") == NOT_FOUND
    await execute(consent, s="APPROVED", g=guardian)
    assert (await answer("guardian"))[0] == 200
    await execute("UPDATE users SET is_minor = false, birth_date = :b WHERE id = :u",
                  b=DAY - timedelta(days=20 * 366), u=uuid.UUID(w["a1"]["id"]))
    assert await answer("guardian") == NOT_FOUND


@requires_db
async def test_another_club_is_an_empty_agenda(client, factory):
    w = await agenda_world(factory, "another")
    await new_meeting(client, w)
    assert await _entries(client, w["x1"], w["x1"], w["club"]["id"]) == []
    # An organization that is not a club is no club either.
    association = await factory.org("another-node", "association")
    for club_id in (str(uuid.uuid4()), association["id"]):
        assert (await agenda_of(client, w["x1"], w["x1"], club_id)).status_code == 404


@requires_db
async def test_who_left_the_club_sees_nothing(client, factory):
    w = await agenda_world(factory, "left")
    await new_meeting(client, w)
    club = w["club"]["id"]
    assert len(await _titles(client, w["a1"], club)) == 1
    await execute("UPDATE club_memberships SET status = 'ENDED', ended_at = now() WHERE id = :id",
                  id=uuid.UUID(w["a1"]["membership_id"]))
    assert await _titles(client, w["a1"], club) == []


@requires_db
async def test_the_card_of_a_class_item(client, factory):
    w = await agenda_world(factory, "card")
    club, req = w["club"]["id"], w["program"]["requirements"][0]
    meeting = await new_meeting(client, w)
    await _item(client, w, meeting, **_class(w, None))
    await _item(client, w, meeting, **_class(w, None, 1))
    await _item(client, w, meeting, **_class(w, None, None))

    async def cards(key: str) -> list[tuple]:
        [entry] = await _entries(client, w[key], w[key], club)
        return [(item["enrollment_id"], item["done"]) for item in entry["plan"]]

    assert await cards("a1") == [(None, False)] * 3
    card = await enroll_class(client, w["a1"], w["program"])
    assert await cards("a1") == [(card["id"], False)] * 3
    signed = await call(client, w, "director", "POST", f"/classes/{w['program']['id']}/sign", {
        "entries": [{"enrollment_id": card["id"], "requirement_id": req}]})
    assert (signed.status_code, signed.json()["signed"]) == (200, 1), signed.text
    assert await cards("a1") == [(card["id"], True), (card["id"], False), (card["id"], False)]
    # Each agenda has the card of its own person.
    assert await cards("a2") == [(None, False)] * 3
    await execute(
        "UPDATE honor_enrollments SET status = 'WITHDRAWN', withdrawn_at = now() WHERE id = :id",
        id=uuid.UUID(card["id"]))
    assert await cards("a1") == [(None, False)] * 3


@requires_db
async def test_the_language_of_a_requirement(client, factory):
    w = await agenda_world(factory, "locale")
    club, req = w["club"]["id"], w["program"]["requirements"][0]
    meeting = await new_meeting(client, w)
    await _item(client, w, meeting, **_class(w, None))
    await _item(client, w, meeting, **_class(w, None, 1))
    await _item(client, w, meeting, **_class(w, None, 2))
    await execute("INSERT INTO program_requirement_texts (requirement_id, locale, description)"
                  " VALUES (:r, 'en', 'Requirement 1')", r=uuid.UUID(req))
    await execute("DELETE FROM program_requirement_texts WHERE requirement_id = :r",
                  r=uuid.UUID(w["program"]["requirements"][2]))

    async def texts(**params) -> list[str]:
        [entry] = await _entries(client, w["a1"], w["a1"], club, **params)
        return [item["requirement"]["text"] for item in entry["plan"]]

    assert await texts() == ["Requisito 1", "Requisito 2", ""]
    # One without an English text keeps the Spanish one.
    assert await texts(locale="en") == ["Requirement 1", "Requisito 2", ""]
    assert await texts(locale="fr") == ["Requisito 1", "Requisito 2", ""]
    assert (await agenda_of(client, w["a1"], w["a1"], club, locale="x")).status_code == 422


@requires_db
async def test_what_never_leaves(client, factory):
    w = await agenda_world(factory, "never")
    club = w["club"]["id"]
    meeting = await new_meeting(client, w, notes="Solo personal")
    await _item(client, w, meeting, **_class(w, None))
    await _item(client, w, meeting, unit_id=w["u0"], kind="NOTE", note="De otra unidad")
    for key in ("a1", "a2"):
        await enroll_class(client, w[key], w["program"])
    saved = await call(client, w, "director", "PUT", f"/meetings/{meeting['id']}/sheet", {
        "entries": [{"membership_id": w[key]["membership_id"], "status": "PRESENT", "marks": []}
                    for key in ("a1", "a2")]})
    assert saved.status_code == 200, saved.text
    detail = (await call(client, w, "director", "GET", f"/meetings/{meeting['id']}")).json()
    assert detail["sheet"]["frozen"] is True
    [other] = [row for row in detail["attendees"] if row["membership_id"] == w["a2"]["membership_id"]]

    for viewer in ("a1", "guardian", "director"):
        response = await agenda_of(client, w[viewer], w["a1"], club)
        assert len(response.json()["entries"][0]["plan"]) == 1
        for secret in (
            other["name"], w["a2"]["id"], w["a2"]["membership_id"], w["director"]["id"], w["u0"],
            "Solo personal", "De otra unidad", "membership_id", "attendees", "counts", '"notes"', "sheet",
            "points", "created_at", "created_by", "members", "signed",
        ):
            assert secret not in response.text, (viewer, secret)


@requires_db
async def test_a_cancelled_meeting_stays(client, factory):
    w = await agenda_world(factory, "cancelled")
    club = w["club"]["id"]
    meeting = await new_meeting(client, w)
    path = f"/meetings/{meeting['id']}"
    cancelled = await call(client, w, "director", "PATCH", path,
                           {"cancelled": True, "cancel_reason": "Lluvia"})
    assert cancelled.status_code == 200, cancelled.text
    [entry] = await _entries(client, w["a1"], w["a1"], club)
    assert entry["cancelled"] is True and entry["cancel_reason"] == "Lluvia"
    assert (await call(client, w, "director", "DELETE", path)).status_code == 204
    assert await _entries(client, w["a1"], w["a1"], club) == []


def test_the_window_is_cut():
    today = date(2027, 3, 13)

    def days(count: int) -> date:
        return today + timedelta(days=count)

    assert agenda.window(today, None, None) == (today, days(60))
    assert agenda.window(today, None, days(5)) == (today, days(5))
    assert agenda.window(today, None, today) == (today, today)
    assert agenda.window(today, days(-30), None) == (days(-30), days(30))
    assert agenda.window(today, today, days(180)) == (today, days(180))
    for count in (181, 400):
        assert agenda.window(today, today, days(count)) == (today, days(180))
    # The end of the calendar is no error.
    assert agenda.window(today, date.max, None) == (date.max, date.max)
    for starts_on, ends_on in ((today, days(-1)), (None, days(-1)), (days(3), days(2))):
        with pytest.raises(HTTPException) as refused:
            agenda.window(today, starts_on, ends_on)
        assert (refused.value.status_code, refused.value.detail) == (422, "invalid_range")


@requires_db
async def test_the_window(client, factory):
    w = await agenda_world(factory, "window", zone=None)
    club = w["club"]["id"]
    for offset in (-1, 0, 60, 61, 180, 181):
        await _meeting_on(w, DAY + timedelta(days=offset), str(offset))
    await _meeting_on(w, DAY - timedelta(days=1), "salida", ends_on=DAY + timedelta(days=1))

    async def titles(**params) -> list[str]:
        query = {"from" if key == "start" else "to": (DAY + timedelta(days=offset)).isoformat()
                 for key, offset in params.items()}
        return await _titles(client, w["a1"], club, **query)

    assert await titles() == ["salida", "0", "60"]
    assert await titles(to=0) == ["salida", "0"]
    assert await titles(start=1) == ["salida", "60", "61"]
    assert await titles(start=2) == ["60", "61"]
    assert await titles(start=0, to=180) == ["salida", "0", "60", "61", "180"]
    for to in (181, 400):
        assert await titles(start=0, to=to) == ["salida", "0", "60", "61", "180"]
    refused = await agenda_of(client, w["a1"], w["a1"], club, **{
        "from": DAY.isoformat(), "to": (DAY - timedelta(days=1)).isoformat()})
    assert (refused.status_code, refused.json()) == (422, {"detail": "invalid_range"})


@requires_db
async def test_the_order_of_a_day(client, factory):
    w = await agenda_world(factory, "order")
    for day, title, starts_at in ((1, "mañana", None), (0, "tarde", "16:00"), (0, "temprano", "09:00"),
                                  (0, "sin hora", None), (0, "sin hora 2", None)):
        await _meeting_on(w, DAY + timedelta(days=day), title, starts_at=starts_at)
    assert await _titles(client, w["a1"], w["club"]["id"]) == [
        "sin hora", "sin hora 2", "temprano", "tarde", "mañana"]


@requires_db
async def test_today_is_the_day_of_the_club(client, factory, monkeypatch):
    # Sunday in UTC, still Saturday night in Matamoros.
    monkeypatch.setattr(club_time, "utcnow", lambda: datetime(2027, 3, 14, 4, 30, tzinfo=timezone.utc))
    for zone, expected in (("America/Matamoros", ["sábado"]), (None, [])):
        w = await agenda_world(factory, f"today-{zone is None}", zone=zone)
        await _meeting_on(w, date(2027, 3, 13), "sábado")
        response = await agenda_of(client, w["a1"], w["a1"], w["club"]["id"])
        assert response.json()["club"]["time_zone"] == zone
        assert [entry["title"] for entry in response.json()["entries"]] == expected


@requires_db
async def test_the_agenda_costs_the_same_queries(client, factory):
    w = await agenda_world(factory, "queries")
    club = w["club"]["id"]
    await enroll_class(client, w["a1"], w["program"])

    async def meetings(count: int) -> None:
        for _ in range(count):
            meeting = await new_meeting(client, w, ministry="adventurers")
            await _item(client, w, meeting, unit_id=None, kind="HONOR", honor_id=w["honor"]["id"])
            await _item(client, w, meeting, **_class(w, w["ua"]))
            await _item(client, w, meeting, **_class(w, None, 1))

    async def statements(key: str, expected: int) -> int:
        seen = []

        def count(conn, cursor, statement, parameters, context, executemany):
            seen.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", count)
        try:
            entries = await _entries(client, w[key], w[key], club)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", count)
        assert len(entries) == expected
        return len(seen)

    readers = ("a1", "cou_a", "dir_a")
    await meetings(2)
    two = {key: await statements(key, 2) for key in readers}
    await meetings(6)
    assert {key: await statements(key, 8) for key in readers} == two
