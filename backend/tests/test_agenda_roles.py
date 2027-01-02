"""Agenda del club — what each role may and may not do (D10): the rows of its table that the tests
of each part do not cover."""
import uuid
from datetime import timedelta

from tests.agenda_helpers import DAY, add_item, agenda_of, agenda_world, call, new_meeting, take_list
from tests.conftest import fetch_one, module_factory, requires_db
from tests.folder_helpers import enroll_class

pytestmark = requires_db

factory = module_factory("agendaroles")

NOTE = {"unit_id": None, "kind": "NOTE", "note": "Traer cuerda"}
MEETING_NOT_FOUND = (404, "Reunión no encontrada en este club")
USER_NOT_FOUND = (404, "user_not_found")


def _answer(response) -> tuple:
    return response.status_code, response.json()["detail"]


async def _class_item(client, w, meeting: dict) -> dict:
    """The first requirement of the class, for `ua`."""
    response = await add_item(
        client, w, meeting["id"], unit_id=w["ua"], kind="CLASS", program_id=w["program"]["id"],
        requirement_id=w["program"]["requirements"][0])
    assert response.status_code == 201, response.text
    return response.json()


async def _with_a1_present(client, w, **body) -> tuple[dict, dict]:
    """A meeting with the class item of `ua` and `a1`, enrolled, on its list: `(meeting, item)`."""
    await enroll_class(client, w["a1"], w["program"])
    meeting = await new_meeting(client, w, **body)
    item = await _class_item(client, w, meeting)
    taken = await take_list(client, w, meeting["id"], {"a1": "PRESENT"})
    assert taken.status_code == 200, taken.text
    return meeting, item


def _meeting_writes(meeting: dict) -> list[tuple]:
    """Editing, moving, cancelling, repeating and deleting it: `(method, path, body)`."""
    path = f"/meetings/{meeting['id']}"
    return [
        ("PATCH", path, {"place": "Patio"}),
        ("PATCH", path, {"held_on": DAY + timedelta(days=1)}),
        ("PATCH", path, {"cancelled": True}),
        ("POST", f"{path}/repeat", {"until": DAY + timedelta(days=8)}),
        ("DELETE", path, None),
    ]


def _plan_writes(meeting: dict, item: dict) -> list[tuple]:
    path = f"/meetings/{meeting['id']}/plan"
    return [
        ("POST", path, NOTE),
        ("PATCH", f"{path}/{item['id']}", {"note": "Otra"}),
        ("DELETE", f"{path}/{item['id']}", None),
    ]


async def test_an_instructor_reads_and_signs(client, factory):
    w = await agenda_world(factory, "instructor")
    club = w["club"]["id"]
    meeting, item = await _with_a1_present(client, w, title="aventureros", ministry="adventurers")
    await new_meeting(client, w, title="club")
    await new_meeting(client, w, title="conquistadores", ministry="pathfinders")

    seen = await agenda_of(client, w["ins_a"], w["ins_a"], club)
    assert seen.status_code == 200, seen.text
    assert {entry["title"] for entry in seen.json()["entries"]} == {"club", "aventureros"}
    feed = await client.post(
        f"/api/v1/users/{w['ins_a']['id']}/agenda/feed", headers=w["ins_a"]["headers"])
    assert feed.status_code == 200 and feed.json()["url"].endswith(".ics"), feed.text

    for method, path, body in (*_meeting_writes(meeting), *_plan_writes(meeting, item)):
        refused = await call(client, w, "ins_a", method, path, body)
        assert refused.status_code == 403, (method, path, body)
    signed = await call(
        client, w, "ins_a", "POST", f"/meetings/{meeting['id']}/plan/{item['id']}/sign", {})
    assert (signed.status_code, signed.json()) == (200, {"signed": 1, "skipped": []})


async def test_a_ministry_direction_reads_the_whole_club_dates(client, factory):
    w = await agenda_world(factory, "ministry")
    meeting = await new_meeting(client, w, notes="Solo personal", place="Templo")
    assert (await add_item(client, w, meeting["id"], **NOTE)).status_code == 201
    path = f"/meetings/{meeting['id']}"
    before = (await call(client, w, "director", "GET", path)).json()
    for actor in ("dir_a", "sec_a"):
        assert _answer(await call(client, w, actor, "GET", path)) == MEETING_NOT_FOUND, actor
        seen = await agenda_of(client, w[actor], w[actor], w["club"]["id"])
        [entry] = seen.json()["entries"]
        assert (entry["id"], entry["place"]) == (meeting["id"], "Templo"), actor
        assert [item["note"] for item in entry["plan"]] == [NOTE["note"]], actor
        assert "notes" not in entry and "Solo personal" not in seen.text, actor
        for method, where, body in _meeting_writes(meeting):
            refused = await call(client, w, actor, method, where, body)
            assert _answer(refused) == MEETING_NOT_FOUND, (actor, method, body)
    assert (await call(client, w, "director", "GET", path)).json() == before
    listed = (await call(client, w, "director", "GET", "/meetings")).json()
    assert [row["id"] for row in listed] == [meeting["id"]]


async def test_the_direction_does_not_reach_another_club(client, factory):
    w = await agenda_world(factory, "direction")
    other = f"/api/v1/clubs/{w['other_club_id']}/meetings"
    headers = w["director"]["headers"]
    body = {"held_on": DAY.isoformat(), "title": "Ajena"}
    assert (await client.post(other, json=body, headers=headers)).status_code == 403
    assert (await client.get(other, headers=headers)).status_code == 403
    made = await fetch_one("SELECT count(*) AS n FROM club_meetings WHERE club_id = :c",
                           c=uuid.UUID(w["other_club_id"]))
    assert made["n"] == 0
    for club_id in (w["other_club_id"], w["club"]["id"]):
        assert _answer(await agenda_of(client, w["director"], w["x1"], club_id)) == USER_NOT_FOUND


async def test_the_hierarchy_reads_as_before(client, factory):
    w = await agenda_world(factory, "hierarchy")
    meeting, item = await _with_a1_present(client, w)
    path = f"/meetings/{meeting['id']}"
    listed = await call(client, w, "admin", "GET", "/meetings")
    assert (listed.status_code, [row["id"] for row in listed.json()]) == (200, [meeting["id"]])
    detail = await call(client, w, "admin", "GET", path)
    assert detail.status_code == 200, detail.text
    [planned] = detail.json()["plan_items"]
    assert (planned["id"], planned["can_edit"], planned["can_sign"]) == (item["id"], False, False)
    seen = await agenda_of(client, w["admin"], w["a1"], w["club"]["id"])
    assert [entry["id"] for entry in seen.json()["entries"]] == [meeting["id"]], seen.text

    for method, where, body in (
        ("POST", "/meetings", {"held_on": DAY, "title": "De la asociación"}),
        *_meeting_writes(meeting),
        *_plan_writes(meeting, item),
        ("POST", f"{path}/plan/{item['id']}/sign", {}),
    ):
        refused = await call(client, w, "admin", method, where, body)
        assert refused.status_code == 403, (method, where, body)
    assert (await call(client, w, "admin", "GET", path)).json() == detail.json()


async def test_another_club_and_no_session(client, factory):
    w = await agenda_world(factory, "outside")
    meeting, item = await _with_a1_present(client, w)
    path = f"/meetings/{meeting['id']}"
    before = (await call(client, w, "director", "GET", path)).json()
    nobody = {**w, "nobody": {"headers": {}}}
    for method, where, body in (
        *_meeting_writes(meeting),
        *_plan_writes(meeting, item),
        ("GET", f"{path}/plan/{item['id']}/candidates", None),
        ("POST", f"{path}/plan/{item['id']}/sign", {}),
    ):
        assert (await call(client, w, "x1", method, where, body)).status_code == 403, (method, where)
        unsigned = await call(client, nobody, "nobody", method, where, body)
        assert unsigned.status_code == 401, (method, where)
    assert (await call(client, w, "director", "GET", path)).json() == before

    assert _answer(await agenda_of(client, w["x1"], w["a1"], w["club"]["id"])) == USER_NOT_FOUND
    assert (await agenda_of(client, None, w["a1"], w["club"]["id"])).status_code == 401
    feed = f"/api/v1/users/{w['a1']['id']}/agenda/feed"
    for method in ("GET", "POST"):
        refused = await client.request(method, feed, headers=w["x1"]["headers"])
        assert _answer(refused) == USER_NOT_FOUND, method
        assert (await client.request(method, feed)).status_code == 401, method
