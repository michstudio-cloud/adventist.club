"""A meeting prepared in advance, through the API: its programme, meetings up to 180 days ahead,
editing a meeting, and what each unit works on that day with its signed count.

The world is one club with its staff, three students in unit 1 (and one who left), one in
unit 2, two classes of the test's own, and another club with a unit of its own.
"""
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import event, text

from app.config import settings
from app.db import SessionLocal, engine
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db

CLUBS = "/api/v1/clubs"
TODAY = date.today()

pytestmark = requires_db
factory = module_factory("meetingplans")


# ----------------------------------------------------------------------------
# Helpers that write rows directly
# ----------------------------------------------------------------------------
async def _exec(sql: str, **params) -> None:
    async with SessionLocal() as db:
        await db.execute(text(sql), params)
        await db.commit()


async def _set(user: dict, **columns) -> None:
    assignments = ", ".join(f"{name} = :{name}" for name in columns)
    await _exec(f"UPDATE users SET {assignments} WHERE id = :id", id=uuid.UUID(user["id"]), **columns)


async def _membership(user: dict, club: dict, *, role="STUDENT", unit_id=None, status="ACTIVE") -> str:
    membership_id = uuid.uuid4()
    await _exec(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, unit_id,"
        " started_at) VALUES (:id, :user, :club, :role, :status, 'ADMIN', :unit,"
        " now() - interval '1 year')",
        id=membership_id, user=uuid.UUID(user["id"]), club=uuid.UUID(club["id"]), role=role,
        status=status, unit=uuid.UUID(unit_id) if unit_id else None,
    )
    user["membership_id"] = str(membership_id)
    return str(membership_id)


async def _unit(club: dict, name: str, counselor: dict | None = None) -> str:
    unit_id = uuid.uuid4()
    await _exec(
        "INSERT INTO club_units (id, club_id, name, counselor_id) VALUES (:id, :club, :name, :c)",
        id=unit_id, club=uuid.UUID(club["id"]), name=name,
        c=uuid.UUID(counselor["id"]) if counselor else None,
    )
    return str(unit_id)


async def _program(factory, label: str, *, status="PUBLISHED") -> dict:
    """A class with one section and two requirements, labelled 1.1 and 1.2."""
    program_id, section_id = uuid.uuid4(), uuid.uuid4()
    await _exec(
        "INSERT INTO programs (id, ministry_id, kind, slug, name, status, issuer_level, sort_order)"
        " SELECT :id, id, 'CLASS', :slug, :name, :status, 'CLUB', 1 FROM ministries"
        " WHERE slug = 'pathfinders'",
        id=program_id, slug=f"{factory.prefix}-{label}", name=factory.name(label), status=status,
    )
    await _exec(
        "INSERT INTO program_sections (id, program_id, position, slug, name)"
        " VALUES (:id, :program, 1, 'a', 'Section a')",
        id=section_id, program=program_id,
    )
    requirements = []
    for position in (1, 2):
        requirement_id = uuid.uuid4()
        await _exec(
            "INSERT INTO program_requirements (id, program_id, section_id, position, label, kind)"
            " VALUES (:id, :program, :section, :position, :label, 'FREE')",
            id=requirement_id, program=program_id, section=section_id, position=position,
            label=f"1.{position}",
        )
        await _exec(
            "INSERT INTO program_requirement_texts (requirement_id, locale, description)"
            " VALUES (:r, 'es', :d)",
            r=requirement_id, d=f"Requisito {position}",
        )
        requirements.append(str(requirement_id))
    return {"id": str(program_id), "name": factory.name(label), "requirements": requirements}


@pytest_asyncio.fixture(scope="module")
async def world(factory):
    association = await factory.org("assoc", "association")
    club = await factory.org("club", "club", association)
    other_club = await factory.org("club-b", "club", association)
    p = {
        "director": await factory.user("director", "CLUB_DIRECTOR", club["id"]),
        "secretary": await factory.user("secretary", "CLUB_SECRETARY", club["id"]),
        "counselor": await factory.user("counselor", "COUNSELOR", club["id"]),
        "instructor": await factory.user("instructor", "INSTRUCTOR", club["id"]),
        "s1": await factory.user("s1", "STUDENT", club["id"]),
        "s2": await factory.user("s2", "STUDENT", club["id"]),
        "s3": await factory.user("s3", "STUDENT", club["id"]),
        "gone": await factory.user("gone", "STUDENT", club["id"]),
        "mate": await factory.user("mate", "STUDENT", club["id"]),
        "director_b": await factory.user("director-b", "CLUB_DIRECTOR", other_club["id"]),
    }
    await _set(p["instructor"], verification_status="VERIFIED")
    u1 = await _unit(club, factory.name("Águilas"), p["counselor"])
    u2 = await _unit(club, factory.name("Halcones"))
    other_unit = await _unit(other_club, factory.name("Cóndores"))
    await _membership(p["director"], club, role="CLUB_DIRECTOR")
    await _membership(p["secretary"], club, role="CLUB_SECRETARY")
    await _membership(p["counselor"], club, role="COUNSELOR")
    await _membership(p["instructor"], club, role="INSTRUCTOR")
    for label in ("s1", "s2", "s3"):
        await _membership(p[label], club, unit_id=u1)
    await _membership(p["gone"], club, unit_id=u1, status="ENDED")
    await _membership(p["mate"], club, unit_id=u2)
    await _membership(p["director_b"], other_club, role="CLUB_DIRECTOR")
    return {
        **p, "club": club, "other_club": other_club, "u1": u1, "u2": u2, "other_unit": other_unit,
        "program": await _program(factory, "amigo"),
        "other_program": await _program(factory, "companero"),
        "draft": await _program(factory, "draft", status="DRAFT"),
    }


def _url(world, path: str = "") -> str:
    return f"{CLUBS}/{world['club']['id']}{path}"


_meeting_counter = iter(range(1, 10_000))


async def _create(client, world, actor="director", *, held_on=None, **body):
    body = {"held_on": (held_on or TODAY).isoformat(),
            "title": f"Reunión {next(_meeting_counter)}", **body}
    return await client.post(_url(world, "/meetings"), json=body, headers=world[actor]["headers"])


async def _meeting(client, world, **body) -> dict:
    created = await _create(client, world, **body)
    assert created.status_code == 201, created.text
    return created.json()


async def _detail(client, world, meeting_id: str, actor: str = "director") -> dict:
    read = await client.get(
        _url(world, f"/meetings/{meeting_id}"), headers=world[actor]["headers"]
    )
    assert read.status_code == 200, (actor, read.text)
    return read.json()


async def _patch(client, world, meeting_id: str, body: dict, actor: str = "director"):
    return await client.patch(
        _url(world, f"/meetings/{meeting_id}"), json=body, headers=world[actor]["headers"]
    )


def _plan_url(world, meeting_id: str, unit: str) -> str:
    return _url(world, f"/meetings/{meeting_id}/units/{world.get(unit, unit)}/plan")


async def _set_plan(client, world, meeting_id: str, unit: str = "u1", actor: str = "director",
                    *, program: str = "program", requirement: str | None = None, **extra):
    body = {"program_id": world[program]["id"], "requirement_id": requirement, **extra}
    return await client.put(
        _plan_url(world, meeting_id, unit), json=body, headers=world[actor]["headers"]
    )


async def _clear_plan(client, world, meeting_id: str, unit: str = "u1", actor: str = "director"):
    return await client.delete(
        _plan_url(world, meeting_id, unit), headers=world[actor]["headers"]
    )


async def _audit(action: str, meeting_id: str) -> list:
    return await fetch_all(
        "SELECT metadata_json FROM audit_log WHERE action = :a AND entity_id = :m"
        " ORDER BY created_at",
        a=action, m=meeting_id,
    )


@pytest.fixture
def enforce_verification(monkeypatch):
    """Call it to turn leader verification on for the rest of the test: nobody in this world has
    a letter, so only whoever manages members keeps reading minors."""
    def turn_on() -> None:
        monkeypatch.setattr(settings, "LEADER_VERIFICATION_ENFORCED_FROM", TODAY - timedelta(days=1))

    return turn_on


# ----------------------------------------------------------------------------
# The programme
# ----------------------------------------------------------------------------
async def test_a_meeting_is_created_with_its_programme(client, world):
    lines = [{"time": "16:00", "title": "  Apertura   y formación "},
             {"time": None, "title": "Clases"}]
    meeting = await _meeting(client, world, programme=lines)
    expected = [{"time": "16:00", "title": "Apertura y formación"},
                {"time": None, "title": "Clases"}]
    assert meeting["programme"] == expected
    listed = await client.get(_url(world, "/meetings"), headers=world["director"]["headers"])
    assert [m["programme"] for m in listed.json() if m["id"] == meeting["id"]] == [expected]
    assert (await _detail(client, world, meeting["id"]))["programme"] == expected

    assert (await _meeting(client, world))["programme"] == []
    twenty = [{"title": f"Line {index}"} for index in range(20)]
    assert len((await _meeting(client, world, programme=twenty))["programme"]) == 20

    for bad in (
        [{"time": "25:00", "title": "Late"}],
        [{"time": "9:00", "title": "Short hour"}],
        [{"title": "   "}],
        [{"title": "x" * 81}],
        [{"title": 7}],
        [{"title": "Clases", "room": "1"}],
        [*twenty, {"title": "One more"}],
    ):
        refused = await _create(client, world, programme=bad)
        assert refused.status_code == 422, (bad, refused.text)


async def test_meetings_up_to_180_days_ahead(client, world):
    created = await _create(client, world, held_on=TODAY + timedelta(days=180))
    assert created.status_code == 201, created.text
    refused = await _create(client, world, held_on=TODAY + timedelta(days=181))
    assert (refused.status_code, refused.json()["detail"]) == (422, "meeting_too_far")


# ----------------------------------------------------------------------------
# Editing a meeting
# ----------------------------------------------------------------------------
async def test_patching_a_meeting(client, world):
    meeting = await _meeting(client, world, notes="Before")
    lines = [{"time": "17:30", "title": "Marchas"}]
    patched = await _patch(
        client, world, meeting["id"],
        {"title": " Investidura ", "notes": "Traer pañoleta", "programme": lines},
    )
    assert patched.status_code == 200, patched.text
    assert (patched.json()["title"], patched.json()["notes"], patched.json()["programme"]) == (
        "Investidura", "Traer pañoleta", lines)

    # Any subset: what does not come stays.
    by_secretary = await _patch(client, world, meeting["id"], {"notes": None}, "secretary")
    assert by_secretary.status_code == 200, by_secretary.text
    assert (by_secretary.json()["title"], by_secretary.json()["notes"]) == ("Investidura", None)
    assert by_secretary.json()["programme"] == lines
    detail = await _detail(client, world, meeting["id"])
    assert (detail["title"], detail["programme"]) == ("Investidura", lines)

    for actor in ("counselor", "instructor", "director_b"):
        refused = await _patch(client, world, meeting["id"], {"title": "No"}, actor)
        assert refused.status_code == 403, (actor, refused.text)
    empty = await _patch(client, world, meeting["id"], {})
    assert (empty.status_code, empty.json()["detail"]) == (400, "No hay nada que actualizar")
    for bad in ({"held_on": TODAY.isoformat()}, {"programme": None},
                {"programme": [{"time": "24:00", "title": "x"}]}, {"title": "x" * 121}):
        assert (await _patch(client, world, meeting["id"], bad)).status_code == 422, bad
    missing = await _patch(client, world, str(uuid.uuid4()), {"title": "Nobody"})
    assert missing.status_code == 404

    # A line sent without time is stored like the ones of `POST`, with a null one.
    untimed = await _patch(client, world, meeting["id"], {"programme": [{"title": "Cierre"}]})
    assert untimed.status_code == 200, untimed.text
    stored = await fetch_one(
        "SELECT programme FROM club_meetings WHERE id = :m", m=uuid.UUID(meeting["id"]))
    assert stored["programme"] == [{"time": None, "title": "Cierre"}]

    # Same day and kind: the title of another meeting is taken, whatever its case.
    other = await _meeting(client, world)
    clash = await _patch(client, world, other["id"], {"title": "INVESTIDURA"})
    assert clash.status_code == 409, clash.text
    # Keeping its own title is not a clash.
    same = await _patch(client, world, meeting["id"], {"title": "investidura"})
    assert same.status_code == 200, same.text

    trail = await _audit("MEETING_UPDATE", meeting["id"])
    assert len(trail) == 4
    assert trail[0]["metadata_json"]["fields"] == ["notes", "programme", "title"]


# ----------------------------------------------------------------------------
# The plan of each unit
# ----------------------------------------------------------------------------
async def test_plan_matrix(client, world):
    meeting = await _meeting(client, world, held_on=TODAY + timedelta(days=30))
    for actor in ("director", "secretary", "counselor"):
        saved = await _set_plan(client, world, meeting["id"], "u1", actor)
        assert saved.status_code == 200, (actor, saved.text)
    for unit, actor in (("u2", "counselor"), ("u1", "instructor"), ("u1", "director_b")):
        assert (await _set_plan(client, world, meeting["id"], unit, actor)).status_code == 403
        assert (await _clear_plan(client, world, meeting["id"], unit, actor)).status_code == 403
    for unit in ("other_unit", str(uuid.uuid4())):
        assert (await _set_plan(client, world, meeting["id"], unit)).status_code == 404, unit
        assert (await _clear_plan(client, world, meeting["id"], unit)).status_code == 404, unit
    # A meeting of this club is nothing to another club.
    foreign = await client.put(
        f"{CLUBS}/{world['other_club']['id']}/meetings/{meeting['id']}/units/"
        f"{world['other_unit']}/plan",
        json={"program_id": world["program"]["id"]},
        headers=world["director_b"]["headers"],
    )
    assert foreign.status_code == 404, foreign.text


async def test_plan_validation(client, world):
    meeting = await _meeting(client, world)
    requirement = world["program"]["requirements"][0]
    for program_id in (str(uuid.uuid4()), world["draft"]["id"]):
        unknown = await client.put(
            _plan_url(world, meeting["id"], "u1"), json={"program_id": program_id},
            headers=world["director"]["headers"],
        )
        assert unknown.status_code == 404, unknown.text
    for wrong in (world["other_program"]["requirements"][0], str(uuid.uuid4())):
        refused = await _set_plan(client, world, meeting["id"], requirement=wrong)
        assert (refused.status_code, refused.json()["detail"]) == (422, "requirement_not_in_program")
    assert (await _set_plan(client, world, meeting["id"], note="x" * 121)).status_code == 422
    assert (await _detail(client, world, meeting["id"]))["plans"] == []

    saved = await _set_plan(
        client, world, meeting["id"], requirement=requirement, note="  Traer   la Biblia ")
    assert saved.status_code == 200, saved.text
    assert saved.json()["note"] == "Traer la Biblia"
    # A second PUT replaces the plan, it does not add another.
    again = await _set_plan(client, world, meeting["id"], program="other_program", note="  ")
    assert again.status_code == 200, again.text
    (plan,) = (await _detail(client, world, meeting["id"]))["plans"]
    assert plan == again.json()
    assert (plan["program_id"], plan["requirement_id"], plan["note"]) == (
        world["other_program"]["id"], None, None)

    trail = await _audit("MEETING_PLAN_SET", meeting["id"])
    assert [row["metadata_json"]["unit_id"] for row in trail] == [world["u1"]] * 2


async def test_plan_in_the_detail_with_its_count(client, world):
    program, requirement = world["program"], world["program"]["requirements"][1]
    enrolled = await client.post(
        _url(world, f"/classes/{program['id']}/enroll"), json={"unit_id": world["u1"]},
        headers=world["director"]["headers"],
    )
    assert enrolled.status_code == 200, enrolled.text
    # s1 has it signed; s2 does not; s3 had it signed but withdrew from the class.
    for label in ("s1", "s3"):
        await _exec(
            "UPDATE requirement_progress SET status = 'COMPLETE'"
            " WHERE program_requirement_id = :r AND enrollment_id IN"
            " (SELECT id FROM honor_enrollments WHERE user_id = :u)",
            r=uuid.UUID(requirement), u=uuid.UUID(world[label]["id"]),
        )
    await _exec(
        "UPDATE honor_enrollments SET status = 'WITHDRAWN' WHERE user_id = :u",
        u=uuid.UUID(world["s3"]["id"]),
    )

    meeting = await _meeting(client, world)
    saved = await _set_plan(client, world, meeting["id"], requirement=requirement)
    assert saved.status_code == 200, saved.text
    expected = {
        "unit_id": world["u1"], "program_id": program["id"], "program_name": program["name"],
        "requirement_id": requirement, "requirement_label": "1.2", "note": None,
        "signed": 1, "members": 3,
    }
    assert saved.json() == expected
    for actor in ("director", "instructor"):
        assert (await _detail(client, world, meeting["id"], actor))["plans"] == [expected]
    # The sheet save answers with the detail, plans included.
    sheet = await client.put(
        _url(world, f"/meetings/{meeting['id']}/sheet"), json={"entries": []},
        headers=world["director"]["headers"],
    )
    assert sheet.status_code == 200, sheet.text
    assert sheet.json()["plans"] == [expected]

    without = await _set_plan(client, world, meeting["id"])
    assert (without.json()["signed"], without.json()["members"]) == (0, 3)
    assert without.json()["requirement_label"] is None


async def test_plans_add_no_query_per_unit(client, world):
    meeting = await _meeting(client, world)
    requirement = world["program"]["requirements"][0]

    async def statements() -> int:
        seen = []

        def count(conn, cursor, statement, parameters, context, executemany):
            seen.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", count)
        try:
            await _detail(client, world, meeting["id"])
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", count)
        return len(seen)

    await _set_plan(client, world, meeting["id"], "u1", requirement=requirement)
    one = await statements()
    await _set_plan(client, world, meeting["id"], "u2", requirement=requirement)
    assert len((await _detail(client, world, meeting["id"]))["plans"]) == 2
    assert await statements() == one


async def test_clearing_a_plan_is_idempotent(client, world):
    meeting = await _meeting(client, world)
    assert (await _set_plan(client, world, meeting["id"])).status_code == 200
    for _ in range(2):
        assert (await _clear_plan(client, world, meeting["id"], actor="counselor")).status_code == 204
    assert (await _detail(client, world, meeting["id"]))["plans"] == []
    assert len(await _audit("MEETING_PLAN_CLEAR", meeting["id"])) == 1


async def test_a_counselor_only_reads_the_plans_of_their_units(client, world):
    meeting = await _meeting(client, world)
    for unit in ("u1", "u2"):
        assert (await _set_plan(client, world, meeting["id"], unit)).status_code == 200

    async def planned(actor: str) -> set[str]:
        plans = (await _detail(client, world, meeting["id"], actor))["plans"]
        return {plan["unit_id"] for plan in plans}

    assert await planned("counselor") == {world["u1"]}
    for actor in ("director", "instructor"):
        assert await planned(actor) == {world["u1"], world["u2"]}, actor


async def test_plan_counts_leave_out_hidden_minors(client, world, enforce_verification):
    program, requirement = world["other_program"], world["other_program"]["requirements"][0]
    enrolled = await client.post(
        _url(world, f"/classes/{program['id']}/enroll"), json={"unit_id": world["u1"]},
        headers=world["director"]["headers"],
    )
    assert enrolled.status_code == 200, enrolled.text
    await _exec(
        "UPDATE requirement_progress SET status = 'COMPLETE'"
        " WHERE program_requirement_id = :r AND enrollment_id IN"
        " (SELECT id FROM honor_enrollments WHERE user_id = :u)",
        r=uuid.UUID(requirement), u=uuid.UUID(world["s1"]["id"]),
    )
    meeting = await _meeting(client, world)
    saved = await _set_plan(
        client, world, meeting["id"], program="other_program", requirement=requirement)
    assert saved.status_code == 200, saved.text

    async def counts(actor: str) -> tuple[int, int]:
        (plan,) = (await _detail(client, world, meeting["id"], actor))["plans"]
        return plan["signed"], plan["members"]

    await _set(world["s1"], is_minor=True)
    try:
        assert await counts("counselor") == (1, 3)  # not enforced yet: nothing is hidden
        enforce_verification()
        assert await counts("director") == (1, 3)
        assert await counts("counselor") == (0, 2)
        own = await _set_plan(
            client, world, meeting["id"], actor="counselor", program="other_program",
            requirement=requirement)
        assert own.status_code == 200, own.text
        assert (own.json()["signed"], own.json()["members"]) == (0, 2)
    finally:
        await _set(world["s1"], is_minor=False)


async def test_the_plan_of_an_archived_unit_can_be_removed(client, world, factory):
    unit = await _unit(world["club"], factory.name("Cóndores viejos"))
    meeting = await _meeting(client, world)

    async def plan_then_archive() -> None:
        await _exec("UPDATE club_units SET status = 'active' WHERE id = :u", u=uuid.UUID(unit))
        assert (await _set_plan(client, world, meeting["id"], unit)).status_code == 200
        await _exec("UPDATE club_units SET status = 'archived' WHERE id = :u", u=uuid.UUID(unit))

    for actor in ("director", "secretary"):
        await plan_then_archive()
        assert (await _set_plan(client, world, meeting["id"], unit)).status_code == 404
        assert (await _clear_plan(client, world, meeting["id"], unit, "counselor")).status_code == 404
        removed = await _clear_plan(client, world, meeting["id"], unit, actor)
        assert removed.status_code == 204, (actor, removed.text)
        assert (await _detail(client, world, meeting["id"]))["plans"] == []
