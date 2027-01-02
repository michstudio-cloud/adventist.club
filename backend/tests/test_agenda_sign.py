"""Agenda del club — signing the requirement of the day to those present (D6): whom an item is
for, who signs whom, and what a refusal or a failure leaves."""
import asyncio
import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.db import SessionLocal
from app.models import (
    ClubMeeting,
    ClubMeetingPlanItem,
    HonorEnrollment,
    Organization,
    Program,
    User,
)
from app.schemas.agenda import PlanSignIn
from app.services import attendance, club_classes, notifications, plan_sign
from app.services import email as email_service
from tests.agenda_helpers import DAY, add_item, agenda_world, call, new_meeting, take_list
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db
from tests.folder_helpers import enroll_class
from tests.join_helpers import execute, mails  # noqa: F401 (mails: fixture)
from tests.reach_helpers import into_unit
from tests.test_club_classes import _program
from tests.test_live import _enforce_letters, listening

factory = module_factory("agendasign")

SIGN_FORBIDDEN = "No puedes firmar requisitos en este club"
NOT_ROSTER = "No tienes permiso para ver la nómina de este club"
MEETING_NOT_FOUND = "Reunión no encontrada en este club"
ITEM_NOT_FOUND = "Punto del plan no encontrado en esta reunión"


def _answer(response) -> tuple:
    return response.status_code, response.json()["detail"]


def _base(meeting: dict, item: dict) -> str:
    return f"/meetings/{meeting['id']}/plan/{item['id']}"


async def _item(client, w, meeting: dict, **body) -> dict:
    """An item for `ua`, the first requirement of the class unless `body` says otherwise."""
    if body.get("kind", "CLASS") == "CLASS":
        body = {"kind": "CLASS", "program_id": w["program"]["id"],
                "requirement_id": w["program"]["requirements"][0], **body}
    response = await add_item(client, w, meeting["id"], **{"unit_id": w["ua"], **body})
    assert response.status_code == 201, response.text
    return response.json()


async def _saturday(client, w) -> tuple[dict, dict]:
    """`a1` and `a2` in `ua` and enrolled (`w["cards"]`), and a meeting of adventurers of today
    with the first requirement of the class for that unit: `(meeting, item)`."""
    await into_unit(w["a2"], w["ua"])
    w["cards"] = {key: await enroll_class(client, w[key], w["program"]) for key in ("a1", "a2")}
    meeting = await new_meeting(client, w, ministry="adventurers")
    return meeting, await _item(client, w, meeting)


async def _list(client, w, meeting: dict, statuses: dict[str, str]) -> None:
    response = await take_list(client, w, meeting["id"], statuses)
    assert response.status_code == 200, response.text


async def _states(client, w, meeting: dict, item: dict, actor: str) -> dict[str, str]:
    """{membership_id: state}, as `actor` reads the item."""
    response = await call(client, w, actor, "GET", f"{_base(meeting, item)}/candidates")
    assert response.status_code == 200, response.text
    return {row["membership_id"]: row["state"] for row in response.json()["members"]}


async def _sign(client, w, meeting: dict, item: dict, actor: str = "cou_a", **body) -> tuple:
    """-> (signed, [(membership_id, reason)])"""
    response = await call(client, w, actor, "POST", f"{_base(meeting, item)}/sign", body)
    assert response.status_code == 200, response.text
    out = response.json()
    return out["signed"], [(row["membership_id"], row["reason"]) for row in out["skipped"]]


async def _complete(w) -> int:
    """How many requirements `a1` and `a2` have signed."""
    row = await fetch_one(
        "SELECT count(*) AS n FROM requirement_progress WHERE status = 'COMPLETE'"
        " AND enrollment_id = ANY(:e)",
        e=[uuid.UUID(card["id"]) for card in w["cards"].values()])
    return row["n"]


@requires_db
async def test_signing_those_present(client, factory):
    w = await agenda_world(factory, "present")
    meeting, item = await _saturday(client, w)
    base, (a1, a2) = f"/meetings/{meeting['id']}/plan/{item['id']}", (w["a1"]["membership_id"], w["a2"]["membership_id"])
    empty = await call(client, w, "cou_a", "POST", f"{base}/sign", {})
    assert empty.json() == {"signed": 0, "skipped": [{"membership_id": m, "reason": "not_present"} for m in (a1, a2)]}
    await take_list(client, w, meeting["id"], {"a1": "LATE", "a2": "ABSENT"})
    listed = (await call(client, w, "cou_a", "GET", f"{base}/candidates")).json()["members"]
    assert [(m["membership_id"], m["attendance"], m["state"]) for m in listed] == [
        (a1, "LATE", "ready"), (a2, "ABSENT", "not_present")]
    assert set(listed[0]) == {"membership_id", "name", "unit", "attendance", "state"}
    assert listed[0]["unit"]["id"] == w["ua"]
    done = await call(client, w, "cou_a", "POST", f"{base}/sign", {"note": "Visto en la reunión"})
    assert done.json() == {"signed": 1, "skipped": [{"membership_id": a2, "reason": "not_present"}]}
    again = await call(client, w, "cou_a", "POST", f"{base}/sign", {})
    assert again.json()["skipped"][0] == {"membership_id": a1, "reason": "already_complete"}
    assert (await _states(client, w, meeting, item, "cou_a"))[a1] == "done"
    [trail] = await fetch_all("SELECT metadata_json, details FROM audit_log WHERE action = 'REQUIREMENT_REVIEW'"
                              " AND metadata_json->>'meeting_id' = :m", m=meeting["id"])
    assert (trail["metadata_json"]["plan_item_id"], trail["metadata_json"]["decided_via"]) == (item["id"], "block_sign")
    assert (trail["metadata_json"]["enrollment_id"], trail["details"]) == (
        w["cards"]["a1"]["id"], "Visto en la reunión")
    cell = await fetch_one(
        "SELECT review_note, reviewed_by_id FROM requirement_progress"
        " WHERE enrollment_id = :e AND program_requirement_id = :r",
        e=uuid.UUID(w["cards"]["a1"]["id"]), r=uuid.UUID(w["program"]["requirements"][0]))
    assert (cell["review_note"], str(cell["reviewed_by_id"])) == (
        "Visto en la reunión", w["cou_a"]["id"])


@requires_db
async def test_only_the_chosen_ones(client, factory):
    w = await agenda_world(factory, "chosen")
    meeting, item = await _saturday(client, w)
    a1, a2, p1 = (w[key]["membership_id"] for key in ("a1", "a2", "p1"))
    invented = str(uuid.uuid4())
    await _list(client, w, meeting, {"a1": "PRESENT", "a2": "PRESENT"})
    # Nobody the item is not for is an error, and they come last, as they were asked for.
    assert await _sign(client, w, meeting, item, membership_ids=[p1, invented]) == (
        0, [(p1, "not_found"), (invented, "not_found")])
    assert await _complete(w) == 0
    assert await _sign(client, w, meeting, item, membership_ids=[a1]) == (1, [])
    assert await _complete(w) == 1
    await _list(client, w, meeting, {"a1": "PRESENT", "a2": "ABSENT"})
    assert await _sign(client, w, meeting, item, membership_ids=[p1, a2, a1]) == (
        0, [(a1, "already_complete"), (a2, "not_present"), (p1, "not_found")])
    await _list(client, w, meeting, {"a1": "PRESENT", "a2": "JUSTIFIED"})
    assert await _sign(client, w, meeting, item, membership_ids=[a2]) == (0, [(a2, "not_present")])
    assert await _complete(w) == 1

    path = f"{_base(meeting, item)}/sign"
    many = [str(uuid.uuid4()) for _ in range(501)]
    for bad in ({"membership_ids": []}, {"membership_ids": [a2, a2]}, {"membership_ids": many},
                {"note": "x" * 201}, {"everybody": True}):
        assert (await call(client, w, "cou_a", "POST", path, bad)).status_code == 422, list(bad)


@requires_db
async def test_who_signs_whom(client, factory, monkeypatch):
    w = await agenda_world(factory, "whom")
    meeting, item = await _saturday(client, w)
    a1, a2, cou_a = (w[key]["membership_id"] for key in ("a1", "a2", "cou_a"))
    await _list(client, w, meeting, {"a1": "PRESENT", "a2": "PRESENT"})
    for actor in ("cou_a", "ins_a", "dir_a", "director"):
        assert await _states(client, w, meeting, item, actor) == {a1: "ready", a2: "ready"}, actor
    sign, candidates = f"{_base(meeting, item)}/sign", f"{_base(meeting, item)}/candidates"
    for actor in ("sec_a", "admin"):
        assert await _states(client, w, meeting, item, actor) == {
            a1: "not_allowed", a2: "not_allowed"}, actor
        assert _answer(await call(client, w, actor, "POST", sign, {})) == (403, SIGN_FORBIDDEN), actor
    for method, path in (("GET", candidates), ("POST", sign)):
        body = {} if method == "POST" else None
        assert _answer(await call(client, w, "cou_p", method, path, body)) == (404, MEETING_NOT_FOUND)
        for actor in ("a1", "guardian", "x1"):
            assert _answer(await call(client, w, actor, method, path, body)) == (403, NOT_ROSTER), actor
        url = f"/api/v1/clubs/{w['club']['id']}{path}"
        assert (await client.request(method, url, json=body)).status_code == 401
        other = f"/meetings/{(await new_meeting(client, w))['id']}/plan/{item['id']}"
        elsewhere = await call(client, w, "director", method, f"{other}/{path.rsplit('/', 1)[1]}", body)
        assert _answer(elsewhere) == (404, ITEM_NOT_FOUND)
    assert await _complete(w) == 0

    # For everybody: a counselor reads, and signs, only those of the unit they lead.
    everybody = await _item(client, w, meeting, unit_id=None)
    assert set(await _states(client, w, meeting, everybody, "cou_a")) == {a1, a2}
    assert set(await _states(client, w, meeting, everybody, "director")) > {a1, a2, cou_a}
    await into_unit(w["a2"], w["u0"])
    assert await _sign(client, w, meeting, everybody, membership_ids=[a2]) == (0, [(a2, "not_found")])
    await into_unit(w["a2"], w["ua"])

    # Without the letter of the church, no minor is signed.
    with monkeypatch.context() as patch:
        _enforce_letters(patch)
        assert await _states(client, w, meeting, item, "cou_a") == {a2: "ready"}
        assert await _sign(client, w, meeting, item, membership_ids=[a1]) == (0, [(a1, "not_found")])
    assert await _complete(w) == 0

    # Nobody signs themselves.
    await into_unit(w["cou_a"], w["ua"])
    await enroll_class(client, w["cou_a"], w["program"])
    await _list(client, w, meeting, {"a1": "PRESENT", "a2": "PRESENT", "cou_a": "PRESENT"})
    assert (await _states(client, w, meeting, item, "cou_a"))[cou_a] == "not_allowed"
    assert await _sign(client, w, meeting, item) == (2, [(cou_a, "own_enrollment")])
    assert (await _states(client, w, meeting, item, "director"))[cou_a] == "ready"


@requires_db
async def test_the_unit_of_today_decides(client, factory):
    w = await agenda_world(factory, "today")
    meeting, item = await _saturday(client, w)
    a1, a2 = w["a1"]["membership_id"], w["a2"]["membership_id"]
    await _list(client, w, meeting, {"a1": "PRESENT"})

    async def members(actor: str) -> int:
        detail = (await call(client, w, actor, "GET", f"/meetings/{meeting['id']}")).json()
        return detail["plan_items"][0]["members"]

    await into_unit(w["a1"], w["u0"])
    for actor in ("cou_a", "director"):
        assert await _states(client, w, meeting, item, actor) == {a2: "not_present"}, actor
        assert await members(actor) == 1, actor
        assert await _sign(client, w, meeting, item, actor, membership_ids=[a1]) == (
            0, [(a1, "not_found")]), actor
    assert await _complete(w) == 0
    await into_unit(w["a1"], w["ua"])
    assert await _states(client, w, meeting, item, "cou_a") == {a1: "ready", a2: "not_present"}
    assert await members("cou_a") == 2


@requires_db
async def test_when_nothing_is_signed(client, factory):
    w = await agenda_world(factory, "nothing")
    meeting, item = await _saturday(client, w)
    a1, a2 = w["a1"]["membership_id"], w["a2"]["membership_id"]
    await _list(client, w, meeting, {"a1": "PRESENT"})

    off = await new_meeting(client, w, ministry="adventurers")
    later = await new_meeting(client, w, ministry="adventurers", held_on=DAY + timedelta(days=2))
    planned = {"meeting_cancelled": (off, await _item(client, w, off)),
               "meeting_not_yet": (later, await _item(client, w, later))}
    cancelled = await call(client, w, "director", "PATCH", f"/meetings/{off['id']}", {"cancelled": True})
    assert cancelled.status_code == 200, cancelled.text
    for code, (m, i) in planned.items():
        assert _answer(await call(client, w, "cou_a", "POST", f"{_base(m, i)}/sign", {})) == (409, code)
        assert await _states(client, w, m, i, "cou_a") == {a1: "not_present", a2: "not_present"}

    for body in ({"requirement_id": None}, {"kind": "HONOR", "honor_id": w["honor"]["id"]},
                 {"kind": "NOTE", "note": "Traer cuerda"}):
        other = _base(meeting, await _item(client, w, meeting, **body))
        for method, path in (("GET", "candidates"), ("POST", "sign")):
            response = await call(client, w, "cou_a", method, f"{other}/{path}",
                                  {} if method == "POST" else None)
            assert _answer(response) == (422, "plan_item_not_signable"), (body, method)

    hours = await _program(factory, "nothing-hours", hours_positions=(1,), ministry="adventurers")
    by_hours = await _item(client, w, meeting, program_id=hours["id"],
                           requirement_id=hours["requirements"][0])
    assert await _states(client, w, meeting, by_hours, "cou_a") == {
        a1: "not_enrolled", a2: "not_enrolled"}
    await enroll_class(client, w["a1"], hours)
    assert (await _states(client, w, meeting, by_hours, "cou_a"))[a1] == "not_allowed"
    assert await _sign(client, w, meeting, by_hours) == (
        0, [(a1, "hours_only"), (a2, "not_enrolled")])

    await execute("UPDATE honor_enrollments SET status = 'CERTIFIED', certified_at = now() WHERE id = :e",
                  e=uuid.UUID(w["cards"]["a1"]["id"]))
    assert (await _states(client, w, meeting, item, "cou_a"))[a1] == "not_allowed"
    assert await _sign(client, w, meeting, item) == (0, [(a1, "closed"), (a2, "not_present")])
    assert await _complete(w) == 0


@requires_db
async def test_signing_tells_like_the_block_sign(client, factory, mails, monkeypatch):
    sent = []

    async def progress(to, name, kind, honor_name, note, link, **kwargs):
        sent.append({"to": to, "kind": kind, **kwargs})
        return True

    monkeypatch.setattr(email_service, "send_progress_email", progress)
    w = await agenda_world(factory, "tells")
    meeting, item = await _saturday(client, w)
    card, requirements = w["cards"]["a1"]["id"], w["program"]["requirements"]
    await _list(client, w, meeting, {"a1": "PRESENT"})
    last = await _item(client, w, meeting, requirement_id=requirements[-1])

    async def inbox() -> list[tuple]:
        rows = await fetch_all(
            "SELECT user_id, kind, count FROM notifications WHERE entity_id = :e"
            " ORDER BY created_at DESC", e=card)
        assert {str(row["user_id"]) for row in rows} == {w["a1"]["id"]}
        return [(row["kind"], row["count"]) for row in rows]

    told = [{"kind": "enrollment", "id": card}]
    async with listening(w, "a1", "guardian", "cou_a", "a2", "x1") as subs:
        assert (await _sign(client, w, meeting, item))[0] == 1
        # And nobody hears of the agenda.
        assert {key: sub.take() for key, sub in subs.items()} == {
            "a1": told, "guardian": told, "cou_a": told, "a2": [], "x1": []}
        assert (await _sign(client, w, meeting, item))[0] == 0
        assert all(sub.take() == [] for sub in subs.values())
    assert await inbox() == [("REQUIREMENT_APPROVED", 1)]
    assert sent == []

    rest = await call(client, w, "cou_a", "POST", f"/classes/{w['program']['id']}/sign", {
        "entries": [{"enrollment_id": card, "requirement_id": r} for r in requirements[1:-1]]})
    assert rest.json()["signed"] == len(requirements) - 2, rest.text
    assert (await _sign(client, w, meeting, last))[0] == 1
    assert [kind for kind, _ in await inbox()] == ["PROGRESS_READY", "REQUIREMENT_APPROVED"]
    assert sent == [{"to": w["a1"]["email"], "kind": "PROGRESS_READY", "award_type": "program"}]
    assert mails == []


# ----------------------------------------------------------------------------
# One transaction, and what changed while it waited
# ----------------------------------------------------------------------------
@requires_db
async def test_a_failure_leaves_nothing_signed(client, factory, monkeypatch):
    w = await agenda_world(factory, "fails")
    meeting, item = await _saturday(client, w)
    await _list(client, w, meeting, {"a1": "PRESENT", "a2": "PRESENT"})

    async def explode(*args, **kwargs):
        raise RuntimeError("boom")

    with monkeypatch.context() as patch:
        patch.setattr(notifications, "queue_block_signed", explode)
        with pytest.raises(RuntimeError, match="boom"):
            await _sign(client, w, meeting, item)
    assert await _complete(w) == 0
    assert await _sign(client, w, meeting, item) == (2, [])


@requires_db
async def test_the_core_does_not_commit(client, factory):
    w = await agenda_world(factory, "core")
    await _saturday(client, w)
    cards = {key: uuid.UUID(card["id"]) for key, card in w["cards"].items()}
    requirement = uuid.UUID(w["program"]["requirements"][0])

    async def sign(db):
        return await club_classes.sign_cells(
            db,
            await db.get(User, uuid.UUID(w["cou_a"]["id"])),
            await db.get(Organization, uuid.UUID(w["club"]["id"])),
            await db.get(Program, uuid.UUID(w["program"]["id"])),
            [(card, requirement) for card in cards.values()],
            note=None,
            request=None,
        )

    async with SessionLocal() as db:
        out = await sign(db)
        assert (out.signed, out.skipped) == (2, [])
        await db.rollback()
    assert await _complete(w) == 0

    # A card the caller had already read (and keeps: the session forgets what nobody holds),
    # closed by somebody else meanwhile.
    async with SessionLocal() as db:
        read = await db.get(HonorEnrollment, cards["a1"])
        assert read.status == "IN_PROGRESS"
        await execute("UPDATE honor_enrollments SET status = 'CERTIFIED', certified_at = now()"
                      " WHERE id = :e", e=cards["a1"])
        out = await sign(db)
        assert (out.signed, [cell.reason for cell in out.skipped]) == (1, ["closed"])
        assert read.status == "CERTIFIED"
        await db.rollback()


@requires_db
async def test_what_changed_before_the_lock(client, factory):
    """The meeting and the item are asked again once the meeting is locked."""
    w = await agenda_world(factory, "stale")
    meeting, item = await _saturday(client, w)
    path = _base(meeting, item)

    async def signing_after(change) -> tuple:
        async with SessionLocal() as db:
            actor = await db.get(User, uuid.UUID(w["director"]["id"]))
            club = await db.get(Organization, uuid.UUID(w["club"]["id"]))
            read = (await db.get(ClubMeeting, uuid.UUID(meeting["id"])),
                    await db.get(ClubMeetingPlanItem, uuid.UUID(item["id"])))
            sight = await attendance.meeting_sight(db, actor, club)
            response = await change
            assert response.status_code in (200, 204), response.text
            with pytest.raises(HTTPException) as refused:
                await plan_sign.sign_present(db, actor, club, *read, sight, PlanSignIn(), None)
            return refused.value.status_code, refused.value.detail

    def patch(where: str, **body):
        return call(client, w, "director", "PATCH", where, body)

    at = f"/meetings/{meeting['id']}"
    assert await signing_after(patch(at, cancelled=True)) == (409, "meeting_cancelled")
    assert (await patch(at, cancelled=False)).status_code == 200
    assert await signing_after(patch(path, requirement_id=None)) == (422, "plan_item_not_signable")
    assert (await patch(path, requirement_id=w["program"]["requirements"][0])).status_code == 200
    assert await signing_after(call(client, w, "director", "DELETE", path)) == (404, ITEM_NOT_FOUND)


@requires_db
async def test_signing_waits_for_a_list_being_saved(client, factory):
    """Who came is read under the lock: whoever the list has just marked absent is not signed."""
    w = await agenda_world(factory, "waits")
    meeting, item = await _saturday(client, w)
    a1, a2 = w["a1"]["membership_id"], w["a2"]["membership_id"]
    await _list(client, w, meeting, {"a1": "PRESENT", "a2": "PRESENT"})

    async with SessionLocal() as roll:
        actor = await roll.get(User, uuid.UUID(w["director"]["id"]))
        club = await roll.get(Organization, uuid.UUID(w["club"]["id"]))
        sight = await attendance.meeting_sight(roll, actor, club)
        await attendance.record(
            roll, club=club, meeting=await roll.get(ClubMeeting, uuid.UUID(meeting["id"])),
            actor=actor, sight=sight,
            entries={uuid.UUID(a1): "ABSENT", uuid.UUID(a2): "PRESENT"},
        )
        pid = await roll.scalar(text("SELECT pg_backend_pid()"))
        signing = asyncio.create_task(_sign(client, w, meeting, item))
        async with asyncio.timeout(10):
            while not (await fetch_all(
                "SELECT 1 FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))", pid=pid
            )):
                assert not signing.done(), "it did not wait for the list"
                await asyncio.sleep(0.02)
        await roll.commit()
    assert await signing == (1, [(a1, "not_present")])
    assert await _complete(w) == 1


@requires_db
async def test_who_the_signature_itself_skips(client, factory, monkeypatch):
    """A card closed after the candidates were read comes back under its member."""
    w = await agenda_world(factory, "late")
    meeting, item = await _saturday(client, w)
    a1, a2 = w["a1"]["membership_id"], w["a2"]["membership_id"]
    await _list(client, w, meeting, {"a1": "PRESENT", "a2": "PRESENT"})
    sign_cells = club_classes.sign_cells

    async def closed_just_before(*args, **kwargs):
        await execute("UPDATE honor_enrollments SET status = 'CERTIFIED', certified_at = now()"
                      " WHERE id = :e", e=uuid.UUID(w["cards"]["a1"]["id"]))
        return await sign_cells(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(club_classes, "sign_cells", closed_just_before)
        assert await _sign(client, w, meeting, item) == (1, [(a1, "closed")])
    assert await _complete(w) == 1
    assert (await _states(client, w, meeting, item, "cou_a"))[a2] == "done"
