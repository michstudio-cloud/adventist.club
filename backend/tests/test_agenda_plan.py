"""Agenda del club — the plan of the day (D3): items for everybody or for one unit, who writes
each, what fits in a meeting, and who an item is for."""
import asyncio
import uuid
from datetime import timedelta

from sqlalchemy import event

from app.db import engine
from app.services import plan_sign
from tests.agenda_helpers import DAY, add_item, agenda_world, call, new_meeting, take_list
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db
from tests.folder_helpers import enroll_class
from tests.join_helpers import execute
from tests.reach_helpers import into_unit, staff, unit
from tests.test_club_classes import _program
from tests.test_live import _enforce_letters, listening
from tests.test_portfolio import _honor

factory = module_factory("agendaplan")

FORBIDDEN = "No tienes permiso para pasar lista en este club"
MEETING_NOT_FOUND = "Reunión no encontrada en este club"
UNIT_NOT_FOUND = "Unidad no encontrada en este club"
ITEM_NOT_FOUND = "Punto del plan no encontrado en esta reunión"
NOTE = {"unit_id": None, "kind": "NOTE", "note": "Traer cuerda"}


def _answer(response) -> tuple:
    return response.status_code, response.json()["detail"]


async def _added(client, w, meeting: dict, actor: str = "director", **body) -> dict:
    response = await add_item(client, w, meeting["id"], actor, **body)
    assert response.status_code == 201, response.text
    return response.json()


async def _patch(client, w, meeting: dict, item: dict, actor: str = "director", **body):
    return await call(
        client, w, actor, "PATCH", f"/meetings/{meeting['id']}/plan/{item['id']}", body)


async def _delete(client, w, meeting: dict, item: dict, actor: str = "director"):
    return await call(client, w, actor, "DELETE", f"/meetings/{meeting['id']}/plan/{item['id']}")


async def _detail(client, w, meeting: dict, actor: str = "director") -> dict:
    response = await call(client, w, actor, "GET", f"/meetings/{meeting['id']}")
    assert response.status_code == 200, response.text
    return response.json()


async def _order(client, w, meeting: dict) -> list[tuple[str, int]]:
    items = (await _detail(client, w, meeting))["plan_items"]
    return [(item["note"], item["position"]) for item in items]


def _class(w, unit_id: str | None, requirement: int | None = 0, program: str = "program") -> dict:
    return {"unit_id": unit_id, "kind": "CLASS", "program_id": w[program]["id"],
            "requirement_id": None if requirement is None
            else w[program]["requirements"][requirement]}


# ----------------------------------------------------------------------------
# What an item says
# ----------------------------------------------------------------------------
@requires_db
async def test_a_plan_of_several_items(client, factory):
    w = await agenda_world(factory, "several")
    m = await new_meeting(client, w)
    req = w["program"]["requirements"][0]
    bodies = ({"unit_id": None, "kind": "NOTE", "note": "Traer cuerda"},
              {"unit_id": None, "kind": "HONOR", "honor_id": w["honor"]["id"]},
              {"unit_id": w["ua"], "kind": "CLASS", "program_id": w["program"]["id"], "requirement_id": req,
               "note": "requisitos 1 a 3"})
    assert [(await add_item(client, w, m["id"], **body)).status_code for body in bodies] == [201, 201, 201]
    detail = (await call(client, w, "director", "GET", f"/meetings/{m['id']}")).json()
    assert [(i["kind"], i["position"]) for i in detail["plan_items"]] == [("NOTE", 1), ("HONOR", 2), ("CLASS", 3)]
    assert set(detail["plan_items"][0]) == {"id", "kind", "unit", "program", "requirement", "honor", "note",
                                            "position", "members", "signed", "ready", "can_edit", "can_sign"}
    honor, klass = detail["plan_items"][1:]
    assert honor["honor"] == {**w["honor"], "image_url": None} and (honor["members"], honor["can_sign"]) == (0, False)
    assert klass["unit"]["id"] == w["ua"] and klass["program"] == {"id": w["program"]["id"], "name": w["program"]["name"]}
    assert (klass["requirement"], klass["note"]) == ({"id": req, "label": "1.1"}, "requisitos 1 a 3")
    assert [p["unit_id"] for p in detail["plans"]] == [w["ua"]]          # the shape of today, untouched


@requires_db
async def test_changing_what_an_item_is(client, factory):
    w = await agenda_world(factory, "change")
    m = await new_meeting(client, w)
    item = await _added(client, w, m, **_class(w, w["ua"]), note="Juntos")

    async def changed(**body) -> dict:
        response = await _patch(client, w, m, item, **body)
        assert response.status_code == 200, response.text
        return response.json()

    # What belonged to the previous kind goes; the unit and the note, which every kind has, stay.
    honor = await changed(kind="HONOR", honor_id=w["honor"]["id"])
    assert (honor["id"], honor["program"], honor["requirement"]) == (item["id"], None, None)
    assert (honor["honor"]["id"], honor["unit"]["id"], honor["note"]) == (
        w["honor"]["id"], w["ua"], "Juntos")
    note = await changed(kind="NOTE", unit_id=None)
    assert (note["honor"], note["unit"], note["note"]) == (None, None, "Juntos")
    assert _answer(await _patch(client, w, m, item, note=" ")) == (422, "plan_item_shape")
    assert _answer(await _patch(client, w, m, item, kind="CLASS")) == (422, "plan_item_shape")
    assert _answer(await _patch(client, w, m, item)) == (400, "No hay nada que actualizar")
    for bad in ({"kind": None}, {"position": None}, {"room": "1"}, {"note": "x" * 201}):
        assert (await _patch(client, w, m, item, **bad)).status_code == 422, bad
    assert (await _detail(client, w, m))["plan_items"] == [note]

    trail = await fetch_all(
        "SELECT metadata_json FROM audit_log WHERE action = 'MEETING_PLAN_SET' AND entity_id = :m"
        " ORDER BY created_at", m=m["id"])
    assert [(row["metadata_json"]["kind"], row["metadata_json"]["unit_id"]) for row in trail] == [
        ("CLASS", w["ua"]), ("HONOR", w["ua"]), ("NOTE", None)]
    assert [row["metadata_json"]["honor_id"] for row in trail] == [None, w["honor"]["id"], None]
    assert {row["metadata_json"]["item_id"] for row in trail} == {item["id"]}
    assert (await _delete(client, w, m, item)).status_code == 204
    cleared = await fetch_one(
        "SELECT metadata_json FROM audit_log WHERE action = 'MEETING_PLAN_CLEAR' AND entity_id = :m",
        m=m["id"])
    assert cleared["metadata_json"] == {
        "club_id": w["club"]["id"], "unit_id": None, "item_id": item["id"], "kind": "NOTE"}


# ----------------------------------------------------------------------------
# Who writes, and what fits
# ----------------------------------------------------------------------------
@requires_db
async def test_who_writes_which_item(client, factory):
    w = await agenda_world(factory, "who")
    # Another unit of adventurers, which `cou_a` reaches and does not lead.
    w["ub"] = await unit(factory, "who-ub", w["club"], "adventurers")
    ma = await new_meeting(client, w, ministry="adventurers")
    whole = await new_meeting(client, w)

    def note(unit_key: str | None) -> dict:
        return {**NOTE, "unit_id": w[unit_key] if unit_key else None}

    async def refused(meeting: dict, actor: str, unit_key: str | None, answer: tuple) -> None:
        """The same answer to adding an item, and to changing and removing one that is there."""
        there = await _added(client, w, meeting, **note(unit_key))
        for response in (
            await add_item(client, w, meeting["id"], actor, **note(unit_key)),
            await _patch(client, w, meeting, there, actor, note="Otra"),
            await _delete(client, w, meeting, there, actor),
        ):
            assert _answer(response) == answer, (actor, unit_key, response.request.method)
        assert (await _delete(client, w, meeting, there)).status_code == 204

    async def allowed(meeting: dict, actor: str, unit_key: str | None) -> None:
        item = await _added(client, w, meeting, actor, **note(unit_key))
        assert item["can_edit"] is True, actor
        changed = await _patch(client, w, meeting, item, actor, note="Otra")
        assert (changed.status_code, changed.json()["note"]) == (200, "Otra"), actor
        assert (await _delete(client, w, meeting, item, actor)).status_code == 204, actor

    for actor in ("director", "dir_a", "sec_a", "cou_a"):
        await allowed(ma, actor, "ua")
    for actor in ("ins_a", "a1", "guardian", "admin", "x1"):
        await refused(ma, actor, "ua", (403, FORBIDDEN))
    await refused(ma, "cou_p", "ua", (404, MEETING_NOT_FOUND))
    for actor in ("director", "dir_a", "sec_a"):
        await allowed(ma, actor, None)
    await refused(ma, "cou_a", None, (403, FORBIDDEN))

    await allowed(whole, "cou_a", "ua")
    await refused(whole, "cou_a", "ub", (403, FORBIDDEN))
    # Out of the reach of a counselor with a ministry, as for the plan of a unit today.
    for unit_key in ("u0", "up"):
        await refused(whole, "cou_a", unit_key, (404, UNIT_NOT_FOUND))
    await refused(whole, "cou_a", None, (403, FORBIDDEN))
    for actor in ("dir_a", "sec_a"):
        for unit_key in ("ua", None):
            await refused(whole, actor, unit_key, (404, MEETING_NOT_FOUND))

    # Neither out of the scope they write, nor into it.
    own = await _added(client, w, whole, "cou_a", **note("ua"))
    everybody = await _added(client, w, whole, **note(None))
    assert _answer(await _patch(client, w, whole, own, "cou_a", unit_id=None)) == (403, FORBIDDEN)
    assert _answer(await _patch(client, w, whole, own, "cou_a", unit_id=w["ub"])) == (403, FORBIDDEN)
    assert _answer(await _patch(client, w, whole, everybody, "cou_a", unit_id=w["ua"])) == (
        403, FORBIDDEN)
    seen = (await _detail(client, w, whole, "cou_a"))["plan_items"]
    assert [(item["id"], item["can_edit"]) for item in seen] == [
        (own["id"], True), (everybody["id"], False)]

    path = f"/api/v1/clubs/{w['club']['id']}/meetings/{whole['id']}/plan"
    for method, route in (("POST", path), ("PATCH", f"{path}/{own['id']}"),
                          ("DELETE", f"{path}/{own['id']}")):
        assert (await client.request(method, route, json=NOTE)).status_code == 401, method


@requires_db
async def test_a_reader_sees_the_items_of_their_units(client, factory):
    w = await agenda_world(factory, "sees")
    m = await new_meeting(client, w)
    for unit_id in (None, w["ua"], w["up"], w["u0"]):
        await _added(client, w, m, **{**NOTE, "unit_id": unit_id})

    async def units(actor: str) -> list[str | None]:
        items = (await _detail(client, w, m, actor))["plan_items"]
        return [item["unit"] and item["unit"]["id"] for item in items]

    assert await units("director") == [None, w["ua"], w["up"], w["u0"]]
    assert await units("cou_a") == [None, w["ua"]]
    assert await units("cou_p") == [None, w["up"]]


@requires_db
async def test_items_are_validated(client, factory):
    w = await agenda_world(factory, "valid")
    m, other = await new_meeting(client, w), await new_meeting(client, w)
    w["draft"] = await _program(factory, "valid-draft", status="DRAFT", ministry="adventurers")
    w["second"] = await _program(factory, "valid-second", ministry="adventurers")
    draft_honor = await _honor(factory, "valid-draft-honor", status="DRAFT")
    retired = await _honor(factory, "valid-retired")
    await execute("UPDATE honors SET active = false WHERE id = :id", id=uuid.UUID(retired["id"]))
    klass, honor = _class(w, w["ua"]), {"unit_id": None, "kind": "HONOR", "honor_id": w["honor"]["id"]}
    program_id, requirement_id = klass["program_id"], klass["requirement_id"]

    for body, answer in (
        ({"unit_id": None, "kind": "CLASS"}, (422, "plan_item_shape")),
        ({"unit_id": None, "kind": "CLASS", "requirement_id": requirement_id}, (422, "plan_item_shape")),
        ({**klass, "honor_id": honor["honor_id"]}, (422, "plan_item_shape")),
        ({"unit_id": None, "kind": "HONOR"}, (422, "plan_item_shape")),
        ({**honor, "program_id": program_id}, (422, "plan_item_shape")),
        ({**honor, "requirement_id": requirement_id}, (422, "plan_item_shape")),
        ({"unit_id": None, "kind": "NOTE"}, (422, "plan_item_shape")),
        ({**NOTE, "note": "   "}, (422, "plan_item_shape")),
        ({**NOTE, "honor_id": honor["honor_id"]}, (422, "plan_item_shape")),
        ({**klass, "requirement_id": w["second"]["requirements"][0]}, (422, "requirement_not_in_program")),
        ({**honor, "honor_id": draft_honor["id"]}, (422, "honor_not_available")),
        ({**honor, "honor_id": retired["id"]}, (422, "honor_not_available")),
        ({**honor, "honor_id": str(uuid.uuid4())}, (422, "honor_not_available")),
        (_class(w, w["ua"], program="draft"), (404, "Programa no encontrado")),
    ):
        assert _answer(await add_item(client, w, m["id"], **body)) == answer, body
    for body in ({**NOTE, "note": "x" * 201}, {**NOTE, "room": "1"}, {"kind": "NOTE", "note": "Sin unidad"},
                 {**NOTE, "kind": "GAME"}, {**NOTE, "position": 0}, {**NOTE, "position": 1000}):
        assert (await add_item(client, w, m["id"], **body)).status_code == 422, body
    assert (await _detail(client, w, m))["plan_items"] == []

    item = await _added(client, w, m, **NOTE)
    for response in (await _patch(client, w, other, item, note="Otra"), await _delete(client, w, other, item)):
        assert _answer(response) == (404, ITEM_NOT_FOUND)
    # The class changes and its requirement stays behind: it is not one of the new class.
    planned = await _added(client, w, m, **klass)
    moved = await _patch(client, w, m, planned, program_id=w["second"]["id"])
    assert _answer(moved) == (422, "requirement_not_in_program")

    for _ in range(28):
        await _added(client, w, m, **NOTE)
    assert _answer(await add_item(client, w, m["id"], **NOTE)) == (409, "plan_full")
    full = await call(client, w, "director", "PUT", f"/meetings/{m['id']}/units/{w['u0']}/plan",
                      {"program_id": program_id})
    assert _answer(full) == (409, "plan_full")
    # Replacing adds nothing.
    again = await call(client, w, "director", "PUT", f"/meetings/{m['id']}/units/{w['ua']}/plan",
                       {"program_id": program_id})
    assert again.status_code == 200, again.text


@requires_db
async def test_items_follow_the_ministry_of_the_meeting(client, factory):
    w = await agenda_world(factory, "fits")
    w["theirs"] = await _program(factory, "fits-theirs", ministry="pathfinders")
    ma = await new_meeting(client, w, ministry="adventurers")
    other_program = (409, "program_not_in_club_ministry")
    for unit_id in (w["ua"], None):
        refused = await add_item(client, w, ma["id"], **_class(w, unit_id, program="theirs"))
        assert _answer(refused) == other_program
    for body in ({**NOTE, "unit_id": w["up"]}, _class(w, w["up"])):
        assert _answer(await add_item(client, w, ma["id"], **body)) == (409, "unit_ministry_mismatch")
    honor = {"unit_id": None, "kind": "HONOR"}
    assert _answer(await add_item(client, w, ma["id"], **honor, honor_id=w["honor_p"]["id"])) == other_program
    await _added(client, w, ma, **honor, honor_id=w["honor"]["id"])
    await _added(client, w, ma, **{**NOTE, "unit_id": w["u0"]})

    async def takes_the_ministry(meeting: dict) -> tuple:
        response = await call(client, w, "director", "PATCH", f"/meetings/{meeting['id']}",
                              {"ministry": "adventurers"})
        return response.status_code, response.json().get("detail")

    for body, answer in (
        ({**honor, "honor_id": w["honor_p"]["id"]}, other_program),
        (_class(w, None, program="theirs"), other_program),
        ({**NOTE, "unit_id": w["up"]}, (409, "unit_ministry_mismatch")),
        ({**honor, "honor_id": w["honor"]["id"]}, (200, None)),
    ):
        whole = await new_meeting(client, w)
        await _added(client, w, whole, **body)
        assert await takes_the_ministry(whole) == answer, body


# ----------------------------------------------------------------------------
# The routes of the published web
# ----------------------------------------------------------------------------
@requires_db
async def test_the_old_routes_work_on_the_new_table(client, factory):
    w = await agenda_world(factory, "facade")
    second = await _program(factory, "facade-second", ministry="adventurers")
    m = await new_meeting(client, w)
    path, req = f"/meetings/{m['id']}/units/{w['ua']}/plan", w["program"]["requirements"][0]
    await _added(client, w, m, **{**NOTE, "unit_id": w["ua"]})  # not a class: the facade skips it
    saved = await call(client, w, "cou_a", "PUT", path,
                       {"program_id": w["program"]["id"], "requirement_id": req, "note": "Biblia"})
    assert (saved.status_code, saved.json()) == (200, {
        "unit_id": w["ua"], "program_id": w["program"]["id"], "program_name": w["program"]["name"],
        "requirement_id": req, "requirement_label": "1.1", "note": "Biblia", "signed": 0, "members": 1})

    async def classes() -> list[dict]:
        items = (await _detail(client, w, m))["plan_items"]
        return [item for item in items if item["kind"] == "CLASS"]

    (first,) = await classes()
    assert (first["unit"]["id"], first["program"]["id"], first["position"]) == (
        w["ua"], w["program"]["id"], 2)
    again = await call(client, w, "director", "PUT", path, {"program_id": second["id"]})
    assert again.status_code == 200, again.text
    (replaced,) = await classes()
    assert (replaced["id"], replaced["program"]["id"], replaced["requirement"], replaced["note"]) == (
        first["id"], second["id"], None, None)

    added = await _added(client, w, m, **_class(w, w["ua"]))
    assert (await _detail(client, w, m))["plans"] == [again.json()]
    assert (await call(client, w, "director", "DELETE", path)).status_code == 204
    assert [item["id"] for item in await classes()] == [added["id"]]
    assert (await call(client, w, "director", "DELETE", path)).status_code == 204
    assert await classes() == []
    assert (await call(client, w, "director", "DELETE", path)).status_code == 204
    assert await _order(client, w, m) == [("Traer cuerda", 1)]
    old = await fetch_all("SELECT 1 FROM club_meeting_unit_plans WHERE meeting_id = :m",
                          m=uuid.UUID(m["id"]))
    assert old == []


# ----------------------------------------------------------------------------
# Who an item is for
# ----------------------------------------------------------------------------
def test_the_state_of_a_member():
    ready = {"enrolled": True, "complete": False, "present": True, "own": False, "frozen": False,
             "hours_only": False, "may_sign": True}
    assert plan_sign.candidate_state(**ready) == ("ready", None)
    # From the last condition to the first: each one wins over those already there.
    state = dict(ready)
    for change, expected in (
        ({"may_sign": False}, ("not_allowed", "not_allowed")),
        ({"hours_only": True}, ("not_allowed", "hours_only")),
        ({"frozen": True}, ("not_allowed", "closed")),
        ({"own": True}, ("not_allowed", "own_enrollment")),
        ({"present": False}, ("not_present", "not_present")),
        ({"complete": True}, ("done", "already_complete")),
        ({"enrolled": False}, ("not_enrolled", "not_enrolled")),
    ):
        state |= change
        assert plan_sign.candidate_state(**state) == expected, change


async def _count_of(client, w, meeting: dict, item: dict, actor: str = "director") -> tuple:
    items = (await _detail(client, w, meeting, actor))["plan_items"]
    (found,) = [row for row in items if row["id"] == item["id"]]
    return found["members"], found["signed"], found["ready"]


@requires_db
async def test_the_counts_of_an_item(client, factory, monkeypatch):
    w = await agenda_world(factory, "counts")
    w["a3"] = await staff(factory, "counts-a3", w["club"], "STUDENT", "adventurers")
    for key in ("a2", "a3"):
        await into_unit(w[key], w["ua"])
    cards = {key: await enroll_class(client, w[key], w["program"]) for key in ("a1", "a2")}
    m = await new_meeting(client, w)
    taken = await take_list(client, w, m["id"], {"a1": "PRESENT", "a2": "ABSENT", "a3": "PRESENT"})
    assert taken.status_code == 200, taken.text
    item = await _added(client, w, m, **_class(w, w["ua"]))
    assert (item["members"], item["signed"], item["ready"]) == (3, 0, 1)
    assert item["can_edit"] is True and item["can_sign"] is True

    signed = await call(client, w, "director", "POST", f"/classes/{w['program']['id']}/sign", {
        "entries": [{"enrollment_id": cards["a1"]["id"],
                     "requirement_id": w["program"]["requirements"][0]}]})
    assert (signed.status_code, signed.json()["signed"]) == (200, 1), signed.text
    assert await _count_of(client, w, m, item) == (3, 1, 0)

    # For everybody: whom each reader sees. The counselor, those of the unit they lead.
    everybody = await _added(client, w, m, **_class(w, None, 1))
    total = await fetch_one(
        "SELECT count(*) AS n FROM club_memberships WHERE club_id = :c AND status = 'ACTIVE'",
        c=uuid.UUID(w["club"]["id"]))
    assert await _count_of(client, w, m, everybody) == (total["n"], 0, 1)
    assert await _count_of(client, w, m, everybody, "cou_a") == (3, 0, 1)
    # The secretary reads them all and signs nobody.
    ma = await new_meeting(client, w, ministry="adventurers")
    assert (await take_list(client, w, ma["id"], {"a1": "PRESENT", "a2": "LATE"})).status_code == 200
    theirs = await _added(client, w, ma, "sec_a", **_class(w, w["ua"], 1))
    assert (theirs["members"], theirs["ready"], theirs["can_edit"], theirs["can_sign"]) == (
        3, 0, True, False)
    assert await _count_of(client, w, ma, theirs, "dir_a") == (3, 0, 2)
    assert await _count_of(client, w, ma, theirs, "cou_a") == (3, 0, 2)
    with monkeypatch.context() as patch:
        _enforce_letters(patch)  # a counselor without a letter no longer reads a minor
        assert await _count_of(client, w, ma, theirs, "cou_a") == (2, 0, 1)
    # The unit of today decides.
    await into_unit(w["a1"], w["u0"])
    assert await _count_of(client, w, m, item) == (2, 0, 0)

    later = await new_meeting(client, w, held_on=DAY + timedelta(days=2))
    planned = await _added(client, w, later, **_class(w, w["ua"]))
    assert (planned["members"], planned["can_edit"], planned["can_sign"]) == (2, True, False)
    off = await new_meeting(client, w)
    await _added(client, w, off, **_class(w, w["ua"]))
    cancelled = await call(client, w, "director", "PATCH", f"/meetings/{off['id']}", {"cancelled": True})
    assert cancelled.status_code == 200, cancelled.text
    assert [row["can_sign"] for row in (await _detail(client, w, off))["plan_items"]] == [False]

    bare = await _added(client, w, m, **_class(w, w["ua"], None))
    assert (bare["members"], bare["signed"], bare["ready"], bare["can_sign"]) == (0, 0, 0, False)


@requires_db
async def test_a_card_without_the_requirement_is_not_ready(client, factory):
    """Enrolled before the requirement was in the class: there is nothing to sign."""
    w = await agenda_world(factory, "older")
    card = await enroll_class(client, w["a1"], w["program"])
    m = await new_meeting(client, w)
    assert (await take_list(client, w, m["id"], {"a1": "LATE"})).status_code == 200
    item = await _added(client, w, m, **_class(w, w["ua"]))
    assert item["ready"] == 1
    await execute(
        "DELETE FROM requirement_progress WHERE enrollment_id = :e AND program_requirement_id = :r",
        e=uuid.UUID(card["id"]), r=uuid.UUID(w["program"]["requirements"][0]))
    assert await _count_of(client, w, m, item) == (1, 0, 0)


# ----------------------------------------------------------------------------
# The order
# ----------------------------------------------------------------------------
@requires_db
async def test_moving_an_item_makes_room(client, factory):
    w = await agenda_world(factory, "moving")
    m = await new_meeting(client, w)
    items = {name: await _added(client, w, m, **{**NOTE, "note": name}) for name in "abc"}

    async def moved(name: str, position: int) -> list[tuple[str, int]]:
        response = await _patch(client, w, m, items[name], position=position)
        assert response.status_code == 200, response.text
        order = await _order(client, w, m)
        assert (name, response.json()["position"]) in order
        return order

    assert await moved("c", 1) == [("c", 1), ("a", 2), ("b", 3)]
    assert await moved("c", 99) == [("a", 1), ("b", 2), ("c", 3)]
    assert await moved("a", 2) == [("b", 1), ("a", 2), ("c", 3)]
    first = await _added(client, w, m, **{**NOTE, "note": "d"}, position=1)
    assert first["position"] == 1
    assert await _order(client, w, m) == [("d", 1), ("b", 2), ("a", 3), ("c", 4)]
    # Removing one closes the gap.
    assert (await _delete(client, w, m, items["b"])).status_code == 204
    assert await _order(client, w, m) == [("d", 1), ("a", 2), ("c", 3)]
    assert (await _patch(client, w, m, items["a"], position=0)).status_code == 422
    # A counselor moves their own among all of them, also those they do not write.
    own = await _added(client, w, m, "cou_a", **{**NOTE, "unit_id": w["ua"], "note": "e"})
    assert (await _patch(client, w, m, own, "cou_a", position=2)).status_code == 200
    assert await _order(client, w, m) == [("d", 1), ("e", 2), ("a", 3), ("c", 4)]

    # The ones copied by the migration are all at 0.
    copied = await new_meeting(client, w)
    for note, age in (("x", "2 hours"), ("y", "1 hour")):
        await execute(
            "INSERT INTO club_meeting_plan_items (meeting_id, kind, note, position, created_at)"
            f" VALUES (:m, 'NOTE', :note, 0, now() - interval '{age}')",
            m=uuid.UUID(copied["id"]), note=note)
    assert await _order(client, w, copied) == [("x", 0), ("y", 0)]
    (_, second) = (await _detail(client, w, copied))["plan_items"]
    assert (await _patch(client, w, copied, second, position=1)).status_code == 200
    assert await _order(client, w, copied) == [("y", 1), ("x", 2)]


@requires_db
async def test_an_item_that_is_no_longer_valid_still_moves(client, factory):
    w = await agenda_world(factory, "stillmoves")
    m = await new_meeting(client, w)
    await _added(client, w, m, **NOTE)
    honor = await _added(client, w, m, unit_id=None, kind="HONOR", honor_id=w["honor"]["id"])
    theirs = await _added(client, w, m, **{**NOTE, "unit_id": w["u0"]})
    await execute("UPDATE honors SET status = 'DRAFT' WHERE id = :id", id=uuid.UUID(w["honor"]["id"]))
    await execute("UPDATE club_units SET status = 'archived' WHERE id = :id", id=uuid.UUID(w["u0"]))

    for item, refusal in ((honor, (422, "honor_not_available")), (theirs, (404, UNIT_NOT_FOUND))):
        moved = await _patch(client, w, m, item, position=1)
        assert (moved.status_code, moved.json().get("position")) == (200, 1), moved.text
        assert (await _detail(client, w, m))["plan_items"][0]["id"] == item["id"]
        # Saying something else is asked what a new item is, also when it moves too.
        for body in ({"note": "Otra"}, {"note": "Otra", "position": 3}):
            assert _answer(await _patch(client, w, m, item, **body)) == refusal, body
    # Moving is still for whoever writes the item.
    assert _answer(await _patch(client, w, m, honor, "cou_a", position=1)) == (403, FORBIDDEN)
    places = [(i["id"], i["position"]) for i in (await _detail(client, w, m))["plan_items"]]
    assert places[:2] == [(theirs["id"], 1), (honor["id"], 2)]


@requires_db
async def test_writes_at_once_leave_neither_a_gap_nor_a_tie(client, factory):
    w = await agenda_world(factory, "atonce")
    m = await new_meeting(client, w)

    async def places() -> list[int]:
        return [position for _, position in await _order(client, w, m)]

    added = await asyncio.gather(
        *(_added(client, w, m, **NOTE, position=1) for _ in range(3)),
        *(_added(client, w, m, **NOTE) for _ in range(3)),
    )
    assert await places() == [1, 2, 3, 4, 5, 6]
    answers = await asyncio.gather(
        _delete(client, w, m, added[0]), _delete(client, w, m, added[0]),
        _patch(client, w, m, added[1], position=5), _delete(client, w, m, added[4]),
        _added(client, w, m, **NOTE, position=2),
    )
    assert sorted(answer.status_code for answer in answers[:2]) == [204, 404]
    assert await places() == [1, 2, 3, 4, 5]


@requires_db
async def test_plan_items_add_no_query_per_item(client, factory):
    w = await agenda_world(factory, "queries")
    w["second"] = await _program(factory, "queries-second", ministry="adventurers")
    await into_unit(w["a2"], w["ua"])
    for key in ("a1", "a2"):
        for program in ("program", "second"):
            await enroll_class(client, w[key], w[program])
    m = await new_meeting(client, w, ministry="adventurers")
    assert (await take_list(client, w, m["id"], {"a1": "PRESENT", "a2": "PRESENT"})).status_code == 200

    async def statements(actor: str) -> int:
        seen = []

        def count(conn, cursor, statement, parameters, context, executemany):
            seen.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", count)
        try:
            await _detail(client, w, m, actor)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", count)
        return len(seen)

    readers = ("director", "dir_a", "cou_a")
    for requirement in (0, 1):
        await _added(client, w, m, **_class(w, w["ua"], requirement))
    two = {actor: await statements(actor) for actor in readers}
    for unit_id, requirement, program in (
        (None, 2, "program"), (None, 0, "second"), (w["ua"], 1, "second"), (w["u0"], 0, "program"),
    ):
        await _added(client, w, m, **_class(w, unit_id, requirement, program))
    assert len((await _detail(client, w, m))["plan_items"]) == 6
    assert {actor: await statements(actor) for actor in readers} == two


# ----------------------------------------------------------------------------
# The live notice
# ----------------------------------------------------------------------------
@requires_db
async def test_every_change_of_the_plan_is_told(client, factory):
    w = await agenda_world(factory, "told")
    m = await new_meeting(client, w)
    told = [{"kind": "agenda", "id": w["club"]["id"]}]
    old = f"/meetings/{m['id']}/units/{w['ua']}/plan"
    async with listening(w, "a1", "x1") as subs:
        stamp = (await _detail(client, w, m))["updated_at"]

        async def heard(what: str) -> None:
            nonlocal stamp
            assert (subs["a1"].take(), subs["x1"].take()) == (told, []), what
            before, stamp = stamp, (await _detail(client, w, m))["updated_at"]
            assert stamp > before, what

        item = await _added(client, w, m, **NOTE)
        await heard("add")
        assert (await _patch(client, w, m, item, note="Otra")).status_code == 200
        await heard("change")
        assert (await _delete(client, w, m, item)).status_code == 204
        await heard("remove")
        body = {"program_id": w["program"]["id"]}
        assert (await call(client, w, "director", "PUT", old, body)).status_code == 200
        await heard("the old PUT")
        assert (await call(client, w, "director", "DELETE", old)).status_code == 204
        await heard("the old DELETE")
        # Nothing to remove, or refused: nothing is told.
        assert (await call(client, w, "director", "DELETE", old)).status_code == 204
        assert (await add_item(client, w, m["id"], unit_id=None, kind="NOTE")).status_code == 422
        assert subs["a1"].take() == []
        assert (await _detail(client, w, m))["updated_at"] == stamp
