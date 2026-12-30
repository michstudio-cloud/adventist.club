"""What a club's staff reads and decides about ONE person, and the club's classes, cut by the
ministry of whoever asks (D1, D3, D10)."""
import uuid

import pytest_asyncio
from sqlalchemy import event

from app import rbac
from app.db import SessionLocal, engine
from app.models import ClubMembership, HonorEnrollment, Organization, User
from app.security import utcnow
from tests.conftest import fetch_one, module_factory, requires_db
from tests.join_helpers import execute
from tests.reach_helpers import into_unit, staff, world
from tests.test_club_classes import _program
from tests.test_portfolio import _enroll, _honor, _review, _submit, r2  # noqa: F401 (r2: fixture)

factory = module_factory("reachperson")

pytestmark = requires_db

STAFF = ("dir_a", "ins_a")
LOGS = "/api/v1/activity/logs"
HOURS_QUEUE = "/api/v1/activity/queue"
REVIEW_QUEUE = "/api/v1/portfolio/review/queue"
ENROLLMENTS = "/api/v1/portfolio/enrollments"


# ----------------------------------------------------------------------------
# A person with something to read
# ----------------------------------------------------------------------------
async def _service_log(client, person: dict) -> str:
    response = await client.post(
        LOGS,
        json={"category": "SERVICE", "performed_on": utcnow().date().isoformat(), "quantity": 2,
              "description": "Limpieza del parque"},
        headers=person["headers"],
    )
    assert response.status_code == 201, response.text
    return response.json()[0]["id"]


async def _furnish(client, factory, w: dict, label: str, keys) -> None:
    """Each person of `keys` gets a @handle, a SUBMITTED requirement with an evidence file
    (`enrollment`, `evidence`), a READY enrollment (`ready`) and a SUBMITTED service log
    (`log`)."""
    submitted = await _honor(factory, f"{label}-submitted", (True,))
    ready = await _honor(factory, f"{label}-ready", (True,))
    for key in keys:
        person = w[key]
        person["handle"] = f"r{uuid.uuid4().hex[:12]}"
        await execute(
            "UPDATE users SET handle = :h WHERE id = :u",
            h=person["handle"], u=uuid.UUID(person["id"]),
        )
        person["enrollment"] = (await _enroll(client, person, submitted))["id"]
        person["evidence"] = str(uuid.uuid4())
        await execute(
            "INSERT INTO evidences (id, progress_id, uploaded_by_id, kind, status, storage_key,"
            " content_type, size_bytes) SELECT :id, p.id, :u, 'IMAGE', 'ACTIVE', :key,"
            " 'image/jpeg', 2048 FROM requirement_progress p WHERE p.enrollment_id = :e",
            id=uuid.UUID(person["evidence"]), u=uuid.UUID(person["id"]),
            key=f"evidence/{person['evidence']}", e=uuid.UUID(person["enrollment"]),
        )
        sent = await _submit(client, person, person["enrollment"], 1)
        assert sent.status_code == 200, sent.text
        person["ready"] = (await _enroll(client, person, ready))["id"]
        await execute(
            "UPDATE honor_enrollments SET status = 'READY', ready_at = now() WHERE id = :e",
            e=uuid.UUID(person["ready"]),
        )
        person["log"] = await _service_log(client, person)


@pytest_asyncio.fixture(scope="module")
async def w(client, factory):
    """The world of the tests that write nothing the others read."""
    w = await world(factory, "main")
    await _furnish(client, factory, w, "main", ("a1", "p1", "n1", "x1"))
    return w


async def _answers(client, w: dict, actor: str, key: str) -> dict:
    """What every read of one person answers `actor`: route -> (status, body)."""
    person = w[key]
    reads = {
        "user": (f"/api/v1/users/{person['id']}", {}),
        "attendance": (f"/api/v1/users/{person['id']}/attendance", {"club_id": w["club"]["id"]}),
        "xp": (f"/api/v1/users/{person['id']}/xp", {}),
        "profile": (f"/api/v1/profiles/{person['handle']}", {}),
        "portfolio": (f"/api/v1/portfolio/users/{person['id']}", {}),
        "enrollment": (f"{ENROLLMENTS}/{person['enrollment']}", {}),
        "evidence": (f"/api/v1/portfolio/evidences/{person['evidence']}/url", {}),
        "hours": (LOGS, {"user_id": person["id"]}),
    }
    answers = {}
    for route, (url, params) in reads.items():
        response = await client.get(url, params=params, headers=w[actor]["headers"])
        answers[route] = (response.status_code, response.json())
    return answers


def _statuses(answers: dict) -> dict:
    return {route: code for route, (code, _) in answers.items()}


REFUSED = {
    "user": 403, "attendance": 404, "xp": 404, "profile": 404,
    "portfolio": 403, "enrollment": 403, "evidence": 403, "hours": 403,
}
ALLOWED = dict.fromkeys(REFUSED, 200)


async def _statements(request) -> int:
    """How many queries the call `request()` costs. It must answer 200."""
    seen = []

    def count(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", count)
    try:
        response = await request()
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", count)
    assert response.status_code == 200, response.text
    return len(seen)


async def _queue(client, w: dict, actor: str, url: str, person_field: str, **params) -> set[str]:
    response = await client.get(url, params=params, headers=w[actor]["headers"])
    assert response.status_code == 200, response.text
    return {row[person_field]["id"] for row in response.json()}


def _ids(w: dict, *keys) -> set[str]:
    return {w[key]["id"] for key in keys}


# ----------------------------------------------------------------------------
# Reading one person
# ----------------------------------------------------------------------------
async def test_a_person_of_another_ministry_answers_like_a_stranger(client, w, r2):  # noqa: F811
    for actor in STAFF:
        stranger = await _answers(client, w, actor, "x1")
        assert _statuses(stranger) == REFUSED, actor
        assert await _answers(client, w, actor, "p1") == stranger, actor
        # Without a ministry they belong to the whole club, not to this ministry.
        assert await _answers(client, w, actor, "n1") == stranger, actor
        assert _statuses(await _answers(client, w, actor, "a1")) == ALLOWED, actor


async def test_staff_without_a_ministry_see_every_person(client, w, r2):  # noqa: F811
    for key in ("p1", "a1", "n1"):
        assert _statuses(await _answers(client, w, "director", key)) == ALLOWED, key


async def test_someone_attached_without_a_membership_is_the_whole_clubs(client, factory, w, r2):  # noqa: F811
    attached = await factory.user("attached", "STUDENT", w["club"]["id"])

    async def read(actor: str, person: dict) -> list[tuple]:
        out = []
        for url in (f"/api/v1/users/{person['id']}", f"/api/v1/portfolio/users/{person['id']}"):
            response = await client.get(url, headers=w[actor]["headers"])
            out.append((response.status_code, response.json()))
        return out

    stranger = await read("dir_a", w["x1"])
    assert [code for code, _ in stranger] == [403, 403]
    assert await read("dir_a", attached) == stranger
    assert [code for code, _ in await read("director", attached)] == [200, 200]


async def test_an_open_profile_is_read_as_a_member_would(client, factory):
    w = await world(factory, "open")
    opened = await client.patch(
        "/api/v1/users/me/profile", json={"profile_visibility": "club"}, headers=w["p1"]["headers"]
    )
    assert opened.status_code == 200, opened.text

    async def profile(actor: str) -> dict:
        response = await client.get(f"/api/v1/profiles/{w['p1']['id']}", headers=w[actor]["headers"])
        assert response.status_code == 200, (actor, response.text)
        return response.json()

    as_member = await profile("a2")
    assert "conduct" not in as_member
    assert await profile("dir_a") == as_member
    assert "conduct" in await profile("director")


async def test_a_guardian_on_the_staff_keeps_their_child(client, factory, r2):  # noqa: F811
    """The reach cuts what they read as staff, not what they read as a guardian."""
    w = await world(factory, "guardian")
    await _furnish(client, factory, w, "guardian", ("p1",))
    await execute("UPDATE users SET is_minor = true WHERE id = :u", u=uuid.UUID(w["p1"]["id"]))
    assert _statuses(await _answers(client, w, "dir_a", "p1")) == REFUSED
    await execute(
        "INSERT INTO guardianships (guardian_id, child_id, consent_status)"
        " VALUES (:g, :c, 'APPROVED')",
        g=uuid.UUID(w["dir_a"]["id"]), c=uuid.UUID(w["p1"]["id"]),
    )
    # The user record was never a guardian's to read.
    assert _statuses(await _answers(client, w, "dir_a", "p1")) == {**ALLOWED, "user": 403}


# ----------------------------------------------------------------------------
# Deciding about one person
# ----------------------------------------------------------------------------
async def test_verdicts_stop_at_the_ministry(client, factory):
    w = await world(factory, "verdicts")
    await _furnish(client, factory, w, "verdicts", ("a1", "p1"))
    for queue_status in ("SUBMITTED", "READY"):
        seen = await _queue(client, w, "dir_a", REVIEW_QUEUE, "member", status=queue_status)
        assert seen == _ids(w, "a1"), queue_status
        seen = await _queue(client, w, "director", REVIEW_QUEUE, "member", status=queue_status)
        assert seen == _ids(w, "a1", "p1"), queue_status

    for actor in STAFF:
        refused = await _review(client, w[actor], w["p1"]["enrollment"], 1)
        assert refused.status_code == 403, actor
        assert refused.json()["detail"] == "No tienes jurisdicción para dictaminar esta inscripción"
    refused = await client.post(
        f"{ENROLLMENTS}/{w['p1']['ready']}/certificate",
        json={"issued_date": utcnow().date().isoformat()}, headers=w["dir_a"]["headers"],
    )
    assert refused.status_code == 403
    assert refused.json()["detail"] == "No puedes certificar esta inscripción"

    assert (await _review(client, w["dir_a"], w["a1"]["enrollment"], 1)).status_code == 200
    assert (await _review(client, w["director"], w["p1"]["enrollment"], 1)).status_code == 200


async def test_hours_stop_at_the_ministry(client, factory):
    w = await world(factory, "hours")
    logs = {key: await _service_log(client, w[key]) for key in ("a1", "p1")}
    assert await _queue(client, w, "dir_a", HOURS_QUEUE, "user") == _ids(w, "a1")
    assert await _queue(client, w, "director", HOURS_QUEUE, "user") == _ids(w, "a1", "p1")

    async def decide(actor: str, key: str):
        return await client.post(
            f"{LOGS}/{logs[key]}/decision", json={"status": "APPROVED"}, headers=w[actor]["headers"]
        )

    async def record(actor: str, key: str):
        return await client.post(
            LOGS,
            json={"category": "SERVICE", "performed_on": utcnow().date().isoformat(),
                  "quantity": 1, "description": "Visita al hogar", "user_ids": [w[key]["id"]]},
            headers=w[actor]["headers"],
        )

    refused = await decide("dir_a", "p1")
    assert refused.status_code == 403
    assert refused.json()["detail"] == "No tienes jurisdicción para decidir estas horas"
    assert (await record("dir_a", "p1")).status_code == 403

    assert (await decide("dir_a", "a1")).status_code == 200
    assert (await record("dir_a", "a1")).status_code == 201
    assert (await decide("director", "p1")).status_code == 200


async def test_the_queue_page_is_not_emptied(client, factory):
    w = await world(factory, "page")
    # Of the same day, the oldest first: the three of pathfinders fill the first pages.
    for _ in range(3):
        await _service_log(client, w["p1"])
    mine = await _service_log(client, w["a1"])
    first = await client.get(HOURS_QUEUE, params={"limit": 1}, headers=w["director"]["headers"])
    assert [row["user"]["id"] for row in first.json()] == [w["p1"]["id"]]
    page = await client.get(HOURS_QUEUE, params={"limit": 1}, headers=w["dir_a"]["headers"])
    assert page.status_code == 200, page.text
    assert [row["id"] for row in page.json()] == [mine]


async def test_the_queues_cost_the_same_with_one_or_five_members(client, factory):
    w = await world(factory, "cost")
    people = [w["a1"], w["a2"]] + [
        await staff(factory, f"cost-m{index}", w["club"], "STUDENT", "adventurers")
        for index in range(3)
    ]
    honor = await _honor(factory, "cost-honor", (True,))
    program = await _program(factory, "cost-class", ministry="adventurers")
    base = f"/api/v1/clubs/{w['club']['id']}/classes/{program['id']}"
    for person in people:
        await _service_log(client, person)
        await execute(
            "UPDATE honor_enrollments SET status = 'READY', ready_at = now() WHERE id = :e",
            e=uuid.UUID((await _enroll(client, person, honor))["id"]),
        )
    enrolled = await client.post(f"{base}/enroll", json={}, headers=w["director"]["headers"])
    entries = [
        {"enrollment_id": row["enrollment_id"], "requirement_id": program["requirements"][0]}
        for row in enrolled.json()["enrolled"]
        if row["membership_id"] in {person["membership_id"] for person in people}
    ]
    assert len(entries) == 5
    # Signed already: signing again asks who may sign each card, and writes nothing.
    done = await client.post(
        f"{base}/sign", json={"entries": entries}, headers=w["director"]["headers"]
    )
    assert done.json()["signed"] == 5, done.text

    async def costs(actor: str, members: int) -> dict[str, int]:
        headers = w[actor]["headers"]

        async def hours():
            response = await client.get(HOURS_QUEUE, params={"limit": members}, headers=headers)
            assert len(response.json()) == members
            return response

        async def ready():
            response = await client.get(
                REVIEW_QUEUE, params={"status": "READY", "limit": members}, headers=headers
            )
            assert [row["can_issue"] for row in response.json()] == [True] * members
            return response

        async def sign():
            response = await client.post(
                f"{base}/sign", json={"entries": entries[:members]}, headers=headers
            )
            reasons = [cell["reason"] for cell in response.json()["skipped"]]
            assert reasons == ["already_complete"] * members
            return response

        return {
            "hours": await _statements(hours),
            "ready": await _statements(ready),
            "sign": await _statements(sign),
        }

    one = {actor: await costs(actor, 1) for actor in ("director", "dir_a")}
    five = {actor: await costs(actor, 5) for actor in ("director", "dir_a")}
    assert five == one


async def test_a_counselor_stops_at_the_ministry(client, factory):
    """A member of another ministry still placed in a unit the counselor leads."""
    w = await world(factory, "counselor")
    await into_unit(w["p1"], w["ua"])
    honor = await _honor(factory, "counselor-honor", (True,))
    async with SessionLocal() as db:
        club = await db.get(Organization, uuid.UUID(w["club"]["id"]))
        for key, allowed in (("a1", True), ("p1", False)):
            enrollment_id = (await _enroll(client, w[key], honor))["id"]
            enrollment = await db.get(HonorEnrollment, uuid.UUID(enrollment_id))
            member = await db.get(User, uuid.UUID(w[key]["id"]))
            membership = await db.get(ClubMembership, uuid.UUID(w[key]["membership_id"]))
            counselor = await db.get(User, uuid.UUID(w["cou_a"]["id"]))
            led = await rbac.led_unit_ids(db, counselor, club)
            signs = await rbac.can_bulk_sign(
                db, counselor, enrollment, member, membership.unit_id, led
            )
            assert signs is allowed, key
            for actor in ("cou_a", "sec_a", "dir_a"):
                person = await db.get(User, uuid.UUID(w[actor]["id"]))
                awards = await rbac.can_award_xp(db, person, club, membership, member)
                assert awards is allowed, (actor, key)
            director = await db.get(User, uuid.UUID(w["director"]["id"]))
            assert await rbac.can_award_xp(db, director, club, membership, member), key


# ----------------------------------------------------------------------------
# The classes of the club
# ----------------------------------------------------------------------------
async def test_classes_of_a_ministry(client, factory):
    w = await world(factory, "classes")
    mine = await _program(factory, "mine", ministry="adventurers")
    idle = await _program(factory, "idle", ministry="adventurers")
    other = await _program(factory, "other", ministry="pathfinders")
    base = f"/api/v1/clubs/{w['club']['id']}/classes"

    async def post(actor: str, program: dict, act: str, body: dict):
        return await client.post(
            f"{base}/{program['id']}/{act}", json=body, headers=w[actor]["headers"]
        )

    async def matrix(actor: str, **params):
        return await client.get(
            f"{base}/{mine['id']}/matrix", params=params, headers=w[actor]["headers"]
        )

    # Enrolling
    refused = await post("dir_a", other, "enroll", {})
    assert (refused.status_code, refused.json()["detail"]) == (409, "program_not_in_club_ministry")
    everybody = await post("dir_a", mine, "enroll", {})
    assert everybody.status_code == 200, everybody.text
    enrolled = {row["membership_id"]: row["enrollment_id"] for row in everybody.json()["enrolled"]}
    assert set(enrolled) == {w["a1"]["membership_id"], w["a2"]["membership_id"]}
    assert everybody.json()["skipped"] == []
    for body, detail in (
        ({"membership_ids": [w["p1"]["membership_id"]]}, "Membresía no encontrada en este club"),
        ({"unit_id": w["up"]}, "Unidad no encontrada en este club"),
        ({"unit_id": w["u0"]}, "Unidad no encontrada en este club"),
    ):
        missing = await post("dir_a", mine, "enroll", body)
        assert (missing.status_code, missing.json()["detail"]) == (404, detail), body

    # The direction of the club puts a pathfinder in this class, and an adventurer in the other.
    added = await post("director", mine, "enroll", {"membership_ids": [w["p1"]["membership_id"]]})
    theirs = added.json()["enrolled"][0]["enrollment_id"]
    crossed = await post("director", other, "enroll", {"membership_ids": [w["a1"]["membership_id"]]})
    assert len(crossed.json()["enrolled"]) == 1, crossed.text

    # The list
    listed = (await client.get(base, headers=w["dir_a"]["headers"])).json()
    assert {row["program"]["ministry"] for row in listed["classes"]} == {"adventurers"}
    assert {row["ministry"] for row in listed["available"]} == {"adventurers"}
    assert {row["program"]["id"]: row["enrolled"] for row in listed["classes"]} == {mine["id"]: 2}
    assert idle["id"] in {row["id"] for row in listed["available"]}
    whole = (await client.get(base, headers=w["director"]["headers"])).json()
    assert {row["program"]["id"]: row["enrolled"] for row in whole["classes"]} == {
        mine["id"]: 3, other["id"]: 1}

    # The matrix
    async def people(actor: str, **params) -> set[str]:
        response = await matrix(actor, **params)
        assert response.status_code == 200, response.text
        return {row["user"]["id"] for row in response.json()["members"]}

    assert await people("dir_a") == _ids(w, "a1", "a2")
    assert await people("dir_a", unit_id=w["ua"]) == _ids(w, "a1")
    assert await people("cou_a") == _ids(w, "a1")
    assert await people("director") == _ids(w, "a1", "a2", "p1")
    for unit_id in (w["up"], w["u0"]):
        missing = await matrix("dir_a", unit_id=unit_id)
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Unidad no encontrada en este club"

    # Signing and investing
    requirement = mine["requirements"][0]
    for actor in STAFF:
        signed = await post(actor, mine, "sign", {
            "entries": [{"enrollment_id": theirs, "requirement_id": requirement}]})
        assert signed.json() == {"signed": 0, "skipped": [
            {"enrollment_id": theirs, "requirement_id": requirement, "reason": "not_found"}]}, actor
    signed = await post("dir_a", mine, "sign", {"entries": [
        {"enrollment_id": enrolled[w["a1"]["membership_id"]], "requirement_id": requirement}]})
    assert signed.json() == {"signed": 1, "skipped": []}
    await execute(
        "UPDATE honor_enrollments SET status = 'READY', ready_at = now() WHERE id = :e",
        e=uuid.UUID(theirs),
    )
    invested = await post("dir_a", mine, "invest", {"enrollment_ids": [theirs]})
    assert invested.json() == {"invested": [], "skipped": [
        {"enrollment_id": theirs, "reason": "not_found"}]}
    row = await fetch_one(
        "SELECT status FROM honor_enrollments WHERE id = :e", e=uuid.UUID(theirs)
    )
    assert row["status"] == "READY"


async def test_a_unit_a_counselor_leads_out_of_their_ministry_is_not_found(client, factory):
    w = await world(factory, "led")
    program = await _program(factory, "led-class", ministry="adventurers")
    await execute(
        "UPDATE club_units SET counselor_id = :c WHERE id = :u",
        c=uuid.UUID(w["cou_a"]["id"]), u=uuid.UUID(w["up"]),
    )
    base = f"/api/v1/clubs/{w['club']['id']}/classes/{program['id']}"
    read = await client.get(
        f"{base}/matrix", params={"unit_id": w["up"]}, headers=w["cou_a"]["headers"]
    )
    enrolled = await client.post(
        f"{base}/enroll", json={"unit_id": w["up"]}, headers=w["cou_a"]["headers"]
    )
    for response in (read, enrolled):
        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "Unidad no encontrada en este club"


async def test_the_matrix_of_a_ministry_costs_only_the_lookup_of_its_reach(client, factory):
    w = await world(factory, "queries")
    program = await _program(factory, "queries-class", ministry="adventurers")
    base = f"/api/v1/clubs/{w['club']['id']}/classes/{program['id']}"
    enrolled = await client.post(f"{base}/enroll", json={}, headers=w["director"]["headers"])
    assert enrolled.status_code == 200, enrolled.text

    async def statements(actor: str) -> int:
        return await _statements(
            lambda: client.get(f"{base}/matrix", headers=w[actor]["headers"])
        )

    # Two more: the ministries of the club, asked only for staff who have one.
    assert (await statements("director"), await statements("dir_a")) == (6, 8)
