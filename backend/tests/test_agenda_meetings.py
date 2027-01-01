"""Agenda del club — the meeting with its hour and place; moved, cancelled, deleted, repeated
(D1, D2)."""
import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.db import SessionLocal
from app.models import ClubMeeting, Organization, User
from app.schemas.secretaria import SheetEntry
from app.services import attendance
from tests.agenda_helpers import DAY, agenda_world, call, new_meeting, take_list, url
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import execute
from tests.test_live import listening

pytestmark = requires_db

factory = module_factory("agendameet")

DUPLICATE = "Ya existe una reunión con esa fecha, tipo y título"
NOT_FOUND = "Reunión no encontrada en este club"


def _on(days: int) -> str:
    return (DAY + timedelta(days=days)).isoformat()


def _answer(response) -> tuple:
    return response.status_code, response.json()["detail"]


async def _patch(client, w, meeting: dict, actor: str = "director", **body):
    return await call(client, w, actor, "PATCH", f"/meetings/{meeting['id']}", body)


async def _changed(client, w, meeting: dict, **body) -> dict:
    response = await _patch(client, w, meeting, **body)
    assert response.status_code == 200, response.text
    return response.json()


async def _detail(client, w, meeting: dict) -> dict:
    response = await call(client, w, "director", "GET", f"/meetings/{meeting['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def _delete(client, w, meeting: dict, actor: str = "director"):
    return await call(client, w, actor, "DELETE", f"/meetings/{meeting['id']}")


async def _repeat(client, w, meeting: dict, until: str, actor: str = "director"):
    return await call(
        client, w, actor, "POST", f"/meetings/{meeting['id']}/repeat", {"until": until}
    )


async def _with_a_row(client, w, **body) -> dict:
    """A meeting whose list has somebody."""
    meeting = await new_meeting(client, w, **body)
    taken = await take_list(client, w, meeting["id"], {"a1": "PRESENT"})
    assert taken.status_code == 200, taken.text
    return meeting


async def _add_note(meeting: dict) -> None:
    await execute(
        "INSERT INTO club_meeting_plan_items (meeting_id, kind, note) VALUES (:m, 'NOTE', 'Cuerda')",
        m=uuid.UUID(meeting["id"]),
    )


async def _plan_rows(*meetings: dict) -> int:
    row = await fetch_one(
        "SELECT count(*) AS n FROM club_meeting_plan_items WHERE meeting_id = ANY(:ids)",
        ids=[uuid.UUID(meeting["id"]) for meeting in meetings],
    )
    return row["n"]


async def _audit(action: str, *meetings: dict) -> list[dict]:
    rows = await fetch_all(
        "SELECT metadata_json FROM audit_log WHERE action = :a AND entity_id = ANY(:ids)",
        a=action, ids=[meeting["id"] for meeting in meetings],
    )
    return [row["metadata_json"] for row in rows]


# ----------------------------------------------------------------------------
# Hour, place and «qué llevar»
# ----------------------------------------------------------------------------
async def test_the_published_web_still_prepares_a_meeting(client, factory):
    w = await agenda_world(factory, "oldweb")
    made = await new_meeting(client, w, starts_at="16:00", place="Templo")
    lines = [{"time": "17:30", "title": "Marchas"}]
    old = await call(client, w, "director", "PATCH", f"/meetings/{made['id']}",
                     {"title": "Investidura", "notes": "Interna", "programme": lines})
    assert old.status_code == 200 and (old.json()["starts_at"], old.json()["place"]) == ("16:00", "Templo")
    assert old.json()["programme"] == lines and old.json()["updated_at"] > made["updated_at"]
    plain = await call(client, w, "director", "POST", "/meetings", {"held_on": DAY.isoformat(), "title": "Sin hora"})
    assert plain.status_code == 201 and plain.json()["starts_at"] is None


async def test_a_meeting_carries_hour_place_and_what_to_bring(client, factory):
    w = await agenda_world(factory, "fields")
    made = await new_meeting(
        client, w, starts_at="16:00", ends_at="18:00", place=" Templo  central ",
        bring="Biblia\nPañoleta",
    )
    listed = await call(client, w, "director", "GET", "/meetings")
    (row,) = [row for row in listed.json() if row["id"] == made["id"]]
    for card in (made, await _detail(client, w, made), row):
        assert (card["starts_at"], card["ends_at"]) == ("16:00", "18:00")
        assert (card["ends_on"], card["cancelled_at"], card["cancel_reason"]) == (None, None, None)
        assert (card["place"], card["bring"]) == ("Templo central", "Biblia\nPañoleta")
        assert card["time_zone"] == "America/Matamoros"
        assert card["updated_at"] == made["updated_at"]
    emptied = await _changed(client, w, made, place=" ", bring=None)
    assert (emptied["place"], emptied["bring"], emptied["starts_at"]) == (None, None, "16:00")


async def test_an_hour_needs_the_time_zone_of_the_club(client, factory):
    w = await agenda_world(factory, "zone", zone=None)
    timed = {"held_on": DAY, "title": "Con hora", "starts_at": "16:00"}
    for actor in ("director", "sec_a", "cou_a"):
        refused = await call(client, w, actor, "POST", "/meetings", timed)
        assert _answer(refused) == (409, "club_time_zone_missing"), actor
    meeting = await new_meeting(client, w)
    assert meeting["time_zone"] is None
    refused = await _patch(client, w, meeting, starts_at="16:00")
    assert _answer(refused) == (409, "club_time_zone_missing")
    assert (await _changed(client, w, meeting, place="Templo"))["place"] == "Templo"
    # Nothing to convert: an empty hour asks for no zone.
    assert (await _changed(client, w, meeting, starts_at=None, ends_at=None))["starts_at"] is None

    await execute("UPDATE organizations SET time_zone = 'America/Cancun' WHERE id = :id",
                  id=uuid.UUID(w["club"]["id"]))
    assert (await new_meeting(client, w, "cou_a", **timed))["time_zone"] == "America/Cancun"


async def test_hours_and_last_day_are_validated(client, factory):
    w = await agenda_world(factory, "rules")

    async def refused(**body) -> tuple:
        body = {"held_on": DAY, "title": "Mal", **body}
        return _answer(await call(client, w, "director", "POST", "/meetings", body))

    for hours in ({"ends_at": "18:00"}, {"starts_at": "16:00", "ends_at": "16:00"},
                  {"starts_at": "16:00", "ends_at": "15:59"}):
        assert await refused(**hours) == (422, "invalid_hours"), hours
    for days in (-1, 0, 31):
        assert await refused(ends_on=_on(days)) == (422, "invalid_ends_on"), days
    for bad in ({"starts_at": "24:00"}, {"starts_at": "7:5"}, {"place": "x" * 161},
                {"bring": "x" * 501}):
        assert (await refused(**bad))[0] == 422, bad
    assert (await new_meeting(client, w, ends_on=_on(30), place="x" * 160, bring="x" * 500))[
        "ends_on"] == _on(30)

    camp = await new_meeting(
        client, w, kind="CAMPAMENTO", starts_at="16:00", ends_at="09:00", ends_on=_on(1))
    assert (camp["ends_at"], camp["ends_on"]) == ("09:00", _on(1))
    # The rules look at the meeting that results, not at what came.
    assert _answer(await _patch(client, w, camp, ends_on=None)) == (422, "invalid_hours")
    assert _answer(await _patch(client, w, camp, ends_on=_on(0))) == (422, "invalid_ends_on")
    assert _answer(await _patch(client, w, camp, starts_at=None, ends_at="10:00")) == (
        422, "invalid_hours")
    emptied = await _changed(client, w, camp, starts_at=None)
    assert (emptied["starts_at"], emptied["ends_at"]) == (None, None)
    assert _answer(await _patch(client, w, camp, ends_at="10:00")) == (422, "invalid_hours")


# ----------------------------------------------------------------------------
# Moving, cancelling, deleting
# ----------------------------------------------------------------------------
async def test_moving_a_meeting(client, factory):
    w = await agenda_world(factory, "move")
    meeting = await new_meeting(client, w, title="Sábado")
    await _changed(client, w, meeting, held_on=_on(7))
    assert (await _detail(client, w, meeting))["held_on"] == _on(7)

    camp = await new_meeting(client, w, ends_on=_on(2))
    moved = await _changed(client, w, camp, held_on=_on(7))
    assert (moved["held_on"], moved["ends_on"]) == (_on(7), _on(9))
    both = await _changed(client, w, camp, held_on=_on(1), ends_on=_on(5))
    assert (both["held_on"], both["ends_on"]) == (_on(1), _on(5))

    assert _answer(await _patch(client, w, meeting, held_on=_on(181))) == (422, "meeting_too_far")
    await new_meeting(client, w, title="Sábado")
    assert _answer(await _patch(client, w, meeting, held_on=_on(0))) == (409, DUPLICATE)
    for bad in (None, "2026-02-30"):
        assert (await _patch(client, w, meeting, held_on=bad)).status_code == 422

    taken = await _with_a_row(client, w)
    assert _answer(await _patch(client, w, taken, held_on=_on(1))) == (409, "meeting_has_attendance")
    # Its own date moves nothing.
    assert (await _changed(client, w, taken, held_on=_on(0), place="Patio"))["place"] == "Patio"

    (trail,) = await _audit("MEETING_UPDATE", meeting)
    assert (trail["held_on_from"], trail["held_on"]) == (_on(0), _on(7))
    (unmoved,) = await _audit("MEETING_UPDATE", taken)
    assert "held_on_from" not in unmoved


async def test_moving_a_meeting_resets_its_frozen_sheet(client, factory):
    w = await agenda_world(factory, "sheet")
    meeting = await new_meeting(client, w)
    entry = {"membership_id": w["a1"]["membership_id"], "status": "PRESENT", "marks": []}
    saved = await call(client, w, "director", "PUT", f"/meetings/{meeting['id']}/sheet",
                       {"entries": [entry]})
    assert saved.status_code == 200 and saved.json()["sheet"]["frozen"] is True, saved.text
    emptied = await take_list(client, w, meeting["id"], {})
    assert emptied.status_code == 200 and sum(emptied.json()["counts"].values()) == 0

    for body in ({"place": "Patio"}, {"held_on": _on(0)}):  # neither moves it
        await _changed(client, w, meeting, **body)
        assert (await _detail(client, w, meeting))["sheet"]["frozen"] is True, body
    await _changed(client, w, meeting, held_on=_on(7))
    assert (await _detail(client, w, meeting))["sheet"]["frozen"] is False
    # SQL NULL, as in a meeting whose sheet was never saved.
    stored = await fetch_one("SELECT sheet IS NULL AS unset FROM club_meetings WHERE id = :id",
                             id=uuid.UUID(meeting["id"]))
    assert stored["unset"]


async def test_cancelling_and_reactivating(client, factory):
    w = await agenda_world(factory, "cancel")
    meeting = await new_meeting(client, w)
    assert _answer(await _patch(client, w, meeting, cancel_reason="Lluvia")) == (422, "not_cancelled")

    cancelled = await _changed(client, w, meeting, cancelled=True, cancel_reason="Lluvia")
    assert cancelled["cancelled_at"] and cancelled["cancel_reason"] == "Lluvia"
    stored = await fetch_one("SELECT cancelled_by_id FROM club_meetings WHERE id = :id",
                             id=uuid.UUID(meeting["id"]))
    assert str(stored["cancelled_by_id"]) == w["director"]["id"]
    entry = {"membership_id": w["a1"]["membership_id"], "status": "PRESENT"}
    for path, row in (("attendance", entry), ("sheet", {**entry, "marks": []})):
        refused = await call(client, w, "director", "PUT", f"/meetings/{meeting['id']}/{path}",
                             {"entries": [row]})
        assert _answer(refused) == (409, "meeting_cancelled"), path

    for body, reason in (({"cancel_reason": "Otra"}, "Otra"), ({"cancelled": True}, "Otra"),
                         ({"cancelled": True, "cancel_reason": None}, None),
                         ({"title": "Sigue cancelada"}, None)):
        again = await _changed(client, w, meeting, **body)
        assert (again["cancelled_at"], again["cancel_reason"]) == (cancelled["cancelled_at"], reason)
    assert (await _patch(client, w, meeting, cancel_reason="x" * 201)).status_code == 422

    await _changed(client, w, meeting, cancel_reason="Lluvia")
    for _ in range(2):  # the second one finds it active
        active = await _changed(client, w, meeting, cancelled=False)
        assert (active["cancelled_at"], active["cancel_reason"]) == (None, None)
    assert (await take_list(client, w, meeting["id"], {"a1": "PRESENT"})).status_code == 200
    assert _answer(await _patch(client, w, meeting, cancelled=True)) == (409, "meeting_has_attendance")

    (cancel,) = await _audit("MEETING_CANCEL", meeting)
    assert cancel["reason"] == "Lluvia"
    assert len(await _audit("MEETING_REACTIVATE", meeting)) == 1


async def test_deleting_a_meeting(client, factory):
    w = await agenda_world(factory, "delete")
    meeting = await new_meeting(client, w)
    await _add_note(meeting)
    assert await _plan_rows(meeting) == 1
    assert (await _delete(client, w, meeting)).status_code == 204
    gone = await call(client, w, "director", "GET", f"/meetings/{meeting['id']}")
    assert _answer(gone) == (404, NOT_FOUND)
    assert await _plan_rows(meeting) == 0
    (trail,) = await _audit("MEETING_DELETE", meeting)
    assert (trail["held_on"], trail["title"]) == (meeting["held_on"], meeting["title"])

    taken = await _with_a_row(client, w)
    assert _answer(await _delete(client, w, taken)) == (409, "meeting_has_attendance")
    for missing in (meeting, {"id": str(uuid.uuid4())}):
        assert _answer(await _delete(client, w, missing)) == (404, NOT_FOUND)


async def test_a_meeting_changed_by_somebody_else_meanwhile(client, factory):
    """Whoever waited for the lock works on the meeting as the other person left it."""
    w = await agenda_world(factory, "meanwhile")
    meeting = await new_meeting(client, w)
    sight = attendance.Sight(True, frozenset(), club_wide=True)
    async with SessionLocal() as db:
        loaded = await db.get(ClubMeeting, uuid.UUID(meeting["id"]))
        await _changed(client, w, meeting, held_on=_on(7), starts_at="16:00", cancelled=True)
        await attendance.lock_meeting(db, loaded, sight)
        assert loaded.held_on == DAY + timedelta(days=7) and loaded.starts_at is not None
        with pytest.raises(HTTPException) as refused:
            attendance.require_active(loaded)
        assert (refused.value.status_code, refused.value.detail) == (409, "meeting_cancelled")
        await db.rollback()

        loaded = await db.get(ClubMeeting, uuid.UUID(meeting["id"]))
        assert (await _delete(client, w, meeting)).status_code == 204
        with pytest.raises(HTTPException) as refused:
            await attendance.lock_meeting(db, loaded, sight)
        assert (refused.value.status_code, refused.value.detail) == (404, NOT_FOUND)


async def test_the_list_of_a_meeting_cancelled_meanwhile(client, factory):
    """Whoever read the meeting before it was cancelled saves neither its list nor its sheet."""
    w = await agenda_world(factory, "stale")
    membership = uuid.UUID(w["a1"]["membership_id"])
    for save, entries in (
        (attendance.record, {membership: "PRESENT"}),
        (attendance.save_sheet, [SheetEntry(membership_id=membership, status="PRESENT", marks=[])]),
    ):
        meeting = await new_meeting(client, w)
        async with SessionLocal() as db:
            actor = await db.get(User, uuid.UUID(w["director"]["id"]))
            club = await db.get(Organization, uuid.UUID(w["club"]["id"]))
            sight = await attendance.meeting_sight(db, actor, club)
            loaded = await db.get(ClubMeeting, uuid.UUID(meeting["id"]))
            await _changed(client, w, meeting, cancelled=True)
            assert loaded.cancelled_at is None
            with pytest.raises(HTTPException) as refused:
                await save(db, club=club, meeting=loaded, actor=actor, sight=sight, entries=entries)
        assert (refused.value.status_code, refused.value.detail) == (409, "meeting_cancelled")
        assert sum((await _detail(client, w, meeting))["counts"].values()) == 0


# ----------------------------------------------------------------------------
# Repeating
# ----------------------------------------------------------------------------
async def test_repeating_a_meeting(client, factory):
    w = await agenda_world(factory, "repeat")
    same = {"title": "Cada sábado", "kind": "SERVICIO", "ministry": "adventurers"}
    meeting = await new_meeting(
        client, w, **same, starts_at="16:00", ends_at="18:00", place="Templo", bring="Biblia",
        notes="Interna", programme=[{"time": "16:30", "title": "Marchas"}],
    )
    await _add_note(meeting)
    await new_meeting(client, w, **same, held_on=_on(14))

    response = await _repeat(client, w, meeting, _on(28))
    assert response.status_code == 200, response.text
    created = response.json()["created"]
    assert [copy["held_on"] for copy in created] == [_on(7), _on(21), _on(28)]
    assert response.json()["skipped"] == [{"held_on": _on(14), "reason": "duplicate_meeting"}]
    for copy in created:
        for key in ("kind", "ministry", "title", "starts_at", "ends_at", "place", "bring",
                    "programme", "time_zone"):
            assert copy[key] == meeting[key], key
        assert copy["notes"] is None and copy["ends_on"] is None
        assert (await _detail(client, w, copy))["updated_at"] == copy["updated_at"]
    assert await _plan_rows(*created) == 0
    trail = await _audit("MEETING_CREATE", *created)
    assert [row["repeated_from"] for row in trail] == [meeting["id"]] * 3

    for until, code in ((_on(6), "invalid_range"), (_on(-30), "invalid_range"),
                        (_on(181), "meeting_too_far")):
        assert _answer(await _repeat(client, w, meeting, until)) == (422, code), until
    again = (await _repeat(client, w, meeting, _on(28))).json()
    assert again["created"] == [] and len(again["skipped"]) == 4


async def test_repeating_an_old_meeting(client, factory):
    """The dates stay on its weekday, and only those from today on are created."""
    w = await agenda_world(factory, "old")

    async def held(days_ago: int) -> dict:
        meeting = await new_meeting(client, w)
        await execute("UPDATE club_meetings SET held_on = :on WHERE id = :id",
                      on=DAY - timedelta(days=days_ago), id=uuid.UUID(meeting["id"]))
        return meeting

    for days_ago, dates in ((70, [_on(0), _on(7), _on(14)]), (68, [_on(2), _on(9)])):
        meeting = await held(days_ago)
        response = await _repeat(client, w, meeting, _on(14))
        assert response.status_code == 200, response.text
        assert [copy["held_on"] for copy in response.json()["created"]] == dates, days_ago
        assert response.json()["skipped"] == []
        assert _answer(await _repeat(client, w, meeting, _on(-1))) == (422, "invalid_range")
    # None of its dates falls between today and then.
    assert _answer(await _repeat(client, w, await held(68), _on(1))) == (422, "invalid_range")

    ancient = (await _repeat(client, w, await held(3654), _on(180))).json()  # 522 weeks
    assert [copy["held_on"] for copy in ancient["created"]] == [_on(7 * k) for k in range(26)]
    assert ancient["skipped"] == []


async def test_the_copies_of_an_outing_and_of_a_cancelled_one(client, factory):
    w = await agenda_world(factory, "copies")
    camp = await new_meeting(client, w, ends_on=_on(2))
    await _changed(client, w, camp, cancelled=True, cancel_reason="Lluvia")
    (copy,) = (await _repeat(client, w, camp, _on(13))).json()["created"]
    assert (copy["held_on"], copy["ends_on"]) == (_on(7), _on(9))
    assert (copy["cancelled_at"], copy["cancel_reason"]) == (None, None)


async def test_a_copy_that_loses_a_race_is_skipped(client, factory, monkeypatch):
    w = await agenda_world(factory, "race")
    meeting = await new_meeting(client, w, title="Carrera")
    await new_meeting(client, w, title="Carrera", held_on=_on(14))

    async def unseen(*args, **kwargs) -> bool:
        return False  # somebody else's is written right after looking

    monkeypatch.setattr(attendance, "_title_taken", unseen)
    response = await _repeat(client, w, meeting, _on(21))
    assert response.status_code == 200, response.text
    assert [copy["held_on"] for copy in response.json()["created"]] == [_on(7), _on(21)]
    assert response.json()["skipped"] == [{"held_on": _on(14), "reason": "duplicate_meeting"}]


# ----------------------------------------------------------------------------
# Who, and who hears of it
# ----------------------------------------------------------------------------
async def test_who_changes_a_meeting(client, factory):
    w = await agenda_world(factory, "who")

    async def each(actor: str, meeting: dict) -> list[int]:
        """Moving, cancelling, repeating and deleting it."""
        return [
            response.status_code
            for response in (
                await _patch(client, w, meeting, actor, held_on=_on(1)),
                await _patch(client, w, meeting, actor, cancelled=True),
                await _repeat(client, w, meeting, _on(8), actor),
                await _delete(client, w, meeting, actor),
            )
        ]

    for actor in ("director", "dir_a", "sec_a"):
        meeting = await new_meeting(client, w, ministry="adventurers")
        assert await each(actor, meeting) == [200, 200, 200, 204], actor
    meeting = await new_meeting(client, w, ministry="adventurers")
    for actor in ("cou_a", "ins_a", "a1", "guardian", "admin", "x1"):
        assert await each(actor, meeting) == [403] * 4, actor
    for method, path in (("PATCH", ""), ("DELETE", ""), ("POST", "/repeat")):
        unsigned = await client.request(method, url(w, f"/meetings/{meeting['id']}{path}"), json={})
        assert unsigned.status_code == 401, method
    other = await new_meeting(client, w, ministry="pathfinders")
    for actor in ("dir_a", "sec_a"):
        assert await each(actor, other) == [404] * 4, actor
    await new_meeting(client, w, "cou_a")


async def test_every_change_of_a_meeting_is_told(client, factory):
    w = await agenda_world(factory, "told")
    told = [{"kind": "agenda", "id": w["club"]["id"]}]
    async with listening(w, "a1", "x1") as subs:
        def heard(what: str) -> None:
            assert (subs["a1"].take(), subs["x1"].take()) == (told, []), what

        meeting = await new_meeting(client, w)
        heard("create")
        for what, body in (("edit", {"place": "Templo"}), ("move", {"held_on": _on(1)}),
                           ("cancel", {"cancelled": True}), ("reactivate", {"cancelled": False})):
            await _changed(client, w, meeting, **body)
            heard(what)
        assert len((await _repeat(client, w, meeting, _on(15))).json()["created"]) == 2
        heard("repeat")
        assert (await _delete(client, w, meeting)).status_code == 204
        heard("delete")

        taken = await new_meeting(client, w)
        heard("create")
        assert (await take_list(client, w, taken["id"], {"a1": "PRESENT"})).status_code == 200
        assert (await _patch(client, w, taken, cancelled=True)).status_code == 409
        assert (await _delete(client, w, taken)).status_code == 409
        assert [change for change in subs["a1"].take() if change["kind"] == "agenda"] == []
