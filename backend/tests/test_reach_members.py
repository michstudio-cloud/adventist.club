"""Members, requests and figures of a club, cut by the ministry of whoever asks (D3, D10)."""
import csv
import io
import uuid
from datetime import datetime, timezone

import pytest_asyncio

from tests.conftest import fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute, mails, verified  # noqa: F401 (mails: fixture)
from tests.reach_helpers import TWO, into_unit, staff, unit, world

factory = module_factory("reachmembers")

pytestmark = requires_db

NOT_FOUND = "Membresía no encontrada en este club"
ADVENTURERS = ("dir_a", "sec_a", "ins_a", "cou_a", "a1", "a2")
EVERYBODY = ("director", *ADVENTURERS, "p1", "n1")


@pytest_asyncio.fixture(scope="module")
async def w(factory):
    """The world of the tests that write nothing the others read."""
    return await world(factory, "main")


def _today():
    return datetime.now(timezone.utc).date()


def _ids(w: dict, keys) -> set[str]:
    return {w[key]["id"] for key in keys}


async def _get(client, w: dict, actor: str, tail: str, **params):
    response = await client.get(
        f"/api/v1/clubs/{w['club']['id']}{tail}", params=params, headers=w[actor]["headers"]
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _people(client, w: dict, actor: str, **params) -> set[str]:
    rows = await _get(client, w, actor, "/members", **params)
    assert len({row["user_id"] for row in rows}) == len(rows)
    return {row["user_id"] for row in rows}


async def _directory(client, w: dict, actor: str) -> set[str]:
    response = await client.get(
        "/api/v1/users",
        params={"organization_id": w["club"]["id"]},
        headers=w[actor]["headers"],
    )
    assert response.status_code == 200, response.text
    return {row["id"] for row in response.json()}


async def _csv(client, w: dict, actor: str) -> set[str]:
    """The names of the exported roster."""
    response = await client.get(
        f"/api/v1/clubs/{w['club']['id']}/members/export.csv", headers=w[actor]["headers"]
    )
    assert response.status_code == 200, response.text
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    return {row[0] for row in rows[1:]}


async def _names(w: dict, keys) -> set[str]:
    return {
        (await fetch_one("SELECT name FROM users WHERE id = :u", u=uuid.UUID(w[key]["id"])))["name"]
        for key in keys
    }


async def _award(w: dict, key: str, points: int) -> None:
    await execute(
        "INSERT INTO xp_awards (id, user_id, club_id, category, points, occurred_on)"
        " VALUES (gen_random_uuid(), :u, :c, 'servicio', :p, :on)",
        u=uuid.UUID(w[key]["id"]), c=uuid.UUID(w["club"]["id"]), p=points, on=_today(),
    )


async def _service(w: dict, key: str, hours: float) -> None:
    await execute(
        "INSERT INTO activity_logs (id, user_id, club_id, category, performed_on, quantity,"
        " description, status, decided_at)"
        " VALUES (gen_random_uuid(), :u, :c, 'SERVICE', :on, :q, 'Limpieza', 'APPROVED', now())",
        u=uuid.UUID(w[key]["id"]), c=uuid.UUID(w["club"]["id"]), on=_today(), q=hours,
    )


async def _request(factory, label: str, club: dict, ministry: str | None) -> dict:
    """An adult who asked to join `club` as a member, in `ministry`."""
    person = await verified(factory, label)
    membership_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, ministry_id)"
        " VALUES (:id, :u, :c, 'STUDENT', 'PENDING_APPROVAL', 'REQUEST',"
        " (SELECT id FROM ministries WHERE slug = :m))",
        id=membership_id, u=uuid.UUID(person["id"]), c=uuid.UUID(club["id"]), m=ministry,
    )
    return {**person, "membership_id": str(membership_id)}


async def _status(person: dict) -> str:
    row = await fetch_one(
        "SELECT status FROM club_memberships WHERE id = :id",
        id=uuid.UUID(person["membership_id"]),
    )
    return row["status"]


# ----------------------------------------------------------------------------
# The roster
# ----------------------------------------------------------------------------
async def test_the_roster_shows_only_my_ministry(client, w):
    for actor in ("dir_a", "sec_a", "ins_a"):
        assert await _people(client, w, actor) == _ids(w, ADVENTURERS), actor

    rows = {row["user_id"]: row for row in await _get(client, w, "director", "/members")}
    assert set(rows) == _ids(w, EVERYBODY)
    for key in EVERYBODY:
        ministry = rows[w[key]["id"]]["ministry"]
        expected = "adventurers" if key in ADVENTURERS else "pathfinders" if key == "p1" else None
        assert (ministry and ministry["slug"]) == expected, key


async def test_a_counselor_keeps_their_units(client, w):
    assert await _people(client, w, "cou_a") == _ids(w, ["a1"])


async def test_filters_do_not_widen_it(client, factory):
    w = await world(factory, "filters")
    asked = await _request(factory, "filters-ask-a", w["club"], "adventurers")
    await _request(factory, "filters-ask-p", w["club"], "pathfinders")
    await _request(factory, "filters-ask-n", w["club"], None)

    assert await _people(client, w, "dir_a", unit_id=w["up"]) == set()
    assert await _people(client, w, "dir_a", unit_id=w["ua"]) == _ids(w, ["a1"])
    assert await _people(client, w, "dir_a", role="STUDENT") == _ids(w, ["a1", "a2"])
    assert await _people(client, w, "dir_a", status="PENDING_APPROVAL") == {asked["id"]}


async def test_the_csv_has_only_my_ministry(client, w):
    assert await _csv(client, w, "dir_a") == await _names(w, ADVENTURERS)

    audit = await fetch_one(
        "SELECT metadata_json FROM audit_log WHERE entity_type = 'CLUB_ROSTER'"
        " AND action = 'EXPORT' AND user_id = :u",
        u=uuid.UUID(w["dir_a"]["id"]),
    )
    assert audit["metadata_json"]["rows"] == len(ADVENTURERS)


# ----------------------------------------------------------------------------
# Figures
# ----------------------------------------------------------------------------
async def test_points_hours_and_attendance_follow_the_roster(client, factory):
    w = await world(factory, "figures")
    await _award(w, "p1", 10)
    await _award(w, "a1", 5)
    await _service(w, "p1", 4)
    await _service(w, "a1", 2)
    meeting_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_meetings (id, club_id, held_on, kind) VALUES (:id, :c, :on, 'REUNION')",
        id=meeting_id, c=uuid.UUID(w["club"]["id"]), on=_today(),
    )
    for key in ("a1", "p1"):
        await execute(
            "INSERT INTO club_attendance (meeting_id, membership_id, status)"
            " VALUES (:meeting, :m, 'PRESENT')",
            meeting=meeting_id, m=uuid.UUID(w[key]["membership_id"]),
        )

    for tail in ("/xp", "/service-hours", "/attendance/summary"):
        mine = await _get(client, w, "dir_a", tail)
        assert {row["user_id"] for row in mine["members"]} == _ids(w, ADVENTURERS), tail
        assert {row["unit_id"] for row in mine["units"]} == {w["ua"]}, tail
        whole = await _get(client, w, "director", tail)
        assert {row["user_id"] for row in whole["members"]} == _ids(w, EVERYBODY), tail
        assert {row["unit_id"] for row in whole["units"]} == {w["ua"], w["up"]}, tail

    assert (await _get(client, w, "dir_a", "/xp"))["club_points_week"] == 5
    assert (await _get(client, w, "director", "/xp"))["club_points_week"] == 15
    assert (await _get(client, w, "dir_a", "/service-hours"))["service_month"] == 2
    assert (await _get(client, w, "director", "/service-hours"))["service_month"] == 6
    a1 = next(
        row
        for row in (await _get(client, w, "dir_a", "/attendance/summary"))["members"]
        if row["user_id"] == w["a1"]["id"]
    )
    # D9: a member's own figures count every meeting they were on the list of.
    assert (a1["meetings"], a1["present"], a1["pct"]) == (1, 1, 100.0)


async def test_the_score_of_a_ministry(client, factory):
    w = await world(factory, "score")
    await _award(w, "p1", 10)
    await _award(w, "a1", 5)

    mine = await _get(client, w, "dir_a", "/score")
    assert (mine["total"], mine["by_source"]["awards"]) == (5, 5)
    assert [(row["unit_id"], row["total"]) for row in mine["units"]] == [(w["ua"], 5)]
    assert [row["total"] for row in mine["months"]] == [5]

    for actor in ("p1", "director"):
        whole = await _get(client, w, actor, "/score")
        assert whole["total"] == 15, actor
        assert {row["unit_id"] for row in whole["units"]} == {w["ua"], w["up"]}, actor

    # A unit of the whole club is not one of the ministry's: the points stay, its name does not.
    await into_unit(w["a1"], w["u0"])
    mine = await _get(client, w, "dir_a", "/score")
    assert [(row["unit_id"], row["name"], row["total"]) for row in mine["units"]] == [(None, None, 5)]


async def test_users_of_the_club_are_those_of_my_ministry(client, w):
    for actor in ("dir_a", "ins_a"):
        assert await _directory(client, w, actor) == _ids(w, ADVENTURERS), actor
    assert await _directory(client, w, "director") == _ids(w, EVERYBODY)


# ----------------------------------------------------------------------------
# One row, by its id
# ----------------------------------------------------------------------------
async def test_a_row_of_another_ministry_is_not_found(client, factory):
    w = await world(factory, "byid")
    club = f"/api/v1/clubs/{w['club']['id']}"
    award = {"category": "servicio", "points": 5}

    # `x1` is of another club: what is out of reach answers the same.
    for key in ("p1", "n1", "x1"):
        membership_id = w[key]["membership_id"]
        row = f"{club}/members/{membership_id}"
        for method, url, body in (
            ("PATCH", row, {"role": "COUNSELOR"}),
            ("POST", f"{row}/remove", {"reason": "Se mudó de ciudad"}),
            ("PUT", f"{row}/unit", {"unit_id": w["ua"]}),
            ("POST", f"{row}/xp", award),
            ("POST", f"{club}/officers", {"membership_id": membership_id, "title": "TESORERO"}),
            ("PUT", f"{club}/units/{w['ua']}/counselor", {"membership_id": membership_id}),
        ):
            response = await client.request(method, url, json=body, headers=w["dir_a"]["headers"])
            assert (response.status_code, response.json()["detail"]) == (404, NOT_FOUND), (key, url)

    for key, status in (("p1", 404), ("a1", 201)):
        response = await client.post(
            f"{club}/members/{w[key]['membership_id']}/xp", json=award, headers=w["sec_a"]["headers"]
        )
        assert response.status_code == status, response.text
        if status == 404:
            assert response.json()["detail"] == NOT_FOUND

    row = await fetch_one(
        "SELECT role, status, unit_id FROM club_memberships WHERE id = :id",
        id=uuid.UUID(w["p1"]["membership_id"]),
    )
    assert (row["role"], row["status"], str(row["unit_id"])) == ("STUDENT", "ACTIVE", w["up"])


# ----------------------------------------------------------------------------
# Requests
# ----------------------------------------------------------------------------
async def test_requests_follow_the_reach(client, factory, mails):  # noqa: F811
    w = await world(factory, "requests")
    mine = await _request(factory, "requests-ask-a", w["club"], "adventurers")
    other = await _request(factory, "requests-ask-p", w["club"], "pathfinders")
    requests = f"/api/v1/clubs/{w['club']['id']}/requests"

    assert [row["user_id"] for row in await _get(client, w, "dir_a", "/requests")] == [mine["id"]]
    listed = await _get(client, w, "director", "/requests")
    assert {row["user_id"] for row in listed} == {mine["id"], other["id"]}

    for verb, body in (("approve", {}), ("reject", {"reason": "No es de este club"})):
        response = await client.post(
            f"{requests}/{other['membership_id']}/{verb}", json=body, headers=w["dir_a"]["headers"]
        )
        assert (response.status_code, response.json()["detail"]) == (404, NOT_FOUND), verb

    response = await client.post(f"{requests}/approve-all", headers=w["dir_a"]["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["approved"] == 1
    assert await _status(mine) == "ACTIVE"
    assert await _status(other) == "PENDING_APPROVAL"


# ----------------------------------------------------------------------------
# Who is not narrowed
# ----------------------------------------------------------------------------
async def _assert_reads_the_whole_club(client, w: dict, actor: str, keys) -> None:
    people = _ids(w, keys)
    assert await _people(client, w, actor) == people, actor
    for tail in ("/xp", "/service-hours", "/attendance/summary"):
        body = await _get(client, w, actor, tail)
        assert {row["user_id"] for row in body["members"]} == people, (actor, tail)


async def test_a_club_whose_staff_have_no_ministry_is_unchanged(client, factory):
    club = await club_with(factory, "plain-club", TWO)
    w = {
        "club": club,
        "director": club["director"],
        "sec": await staff(factory, "plain-sec", club, "CLUB_SECRETARY"),
        "ins": await staff(factory, "plain-ins", club, "INSTRUCTOR"),
        "cou": await staff(factory, "plain-cou", club, "COUNSELOR"),
        "a": await staff(factory, "plain-a", club, "STUDENT", "adventurers"),
        "p": await staff(factory, "plain-p", club, "STUDENT", "pathfinders"),
        "n": await staff(factory, "plain-n", club, "STUDENT"),
    }
    everybody = ("director", "sec", "ins", "cou", "a", "p", "n")
    led = await unit(factory, "plain-unit", club, None, w["cou"])
    for key in ("a", "p"):
        await into_unit(w[key], led)
        await _award(w, key, 5)
    asked = {
        (await _request(factory, f"plain-ask-{index}", club, ministry))["id"]
        for index, ministry in enumerate(("adventurers", "pathfinders", None))
    }

    for actor in ("director", "sec", "ins"):
        await _assert_reads_the_whole_club(client, w, actor, everybody)
        assert (await _get(client, w, actor, "/score"))["total"] == 10, actor
    await _assert_reads_the_whole_club(client, w, "cou", ("a", "p"))
    for actor in ("director", "ins"):
        assert await _directory(client, w, actor) == _ids(w, everybody), actor
    for actor in ("director", "sec"):
        assert await _csv(client, w, actor) == await _names(w, everybody), actor
        listed = await _get(client, w, actor, "/requests")
        assert {row["user_id"] for row in listed} == asked, actor


async def test_a_one_ministry_club_lists_everyone(client, factory):
    club = await club_with(factory, "single-club", ["pathfinders"])
    w = {
        "club": club,
        "director": club["director"],
        "sec": await staff(factory, "single-sec", club, "CLUB_SECRETARY", "pathfinders"),
        "n": await staff(factory, "single-n", club, "STUDENT"),
    }
    everybody = ("director", "sec", "n")

    await _assert_reads_the_whole_club(client, w, "sec", everybody)
    assert await _csv(client, w, "sec") == await _names(w, everybody)
    response = await client.post(
        f"/api/v1/clubs/{club['id']}/members/{w['n']['membership_id']}/xp",
        json={"category": "servicio", "points": 5},
        headers=w["sec"]["headers"],
    )
    assert response.status_code == 201, response.text
