"""Meetings with a ministry (D9): where one is born, who sees it, whose list it is, and that
saving a list never removes the row of somebody the caller could not have sent."""
import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text

from app.db import SessionLocal
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute, mails  # noqa: F401 (mails: fixture)
from tests.reach_helpers import into_unit, staff, unit, world

factory = module_factory("ministrymeetings")

pytestmark = requires_db

CLUB_WIDE_ONLY = "club_wide_only"
MEETING_NOT_FOUND = "Reunión no encontrada en este club"
MEMBERSHIP_NOT_FOUND = "Membresía no encontrada en este club"
UNIT_NOT_FOUND = "Unidad no encontrada en este club"
DUPLICATE = "Ya existe una reunión con esa fecha, tipo y título"
OUTSIDE_UNIT = "Sólo puedes pasar lista de los miembros de tu unidad"


def _today() -> date:
    return datetime.now(timezone.utc).date()


async def _call(client, w: dict, actor: str, method: str, tail: str, body: dict | None = None):
    return await client.request(
        method, f"/api/v1/clubs/{w['club']['id']}{tail}", json=body, headers=w[actor]["headers"]
    )


async def _create(client, w: dict, actor: str, **body):
    return await _call(
        client, w, actor, "POST", "/meetings", {"held_on": _today().isoformat(), **body}
    )


async def _get(client, w: dict, actor: str, tail: str):
    response = await _call(client, w, actor, "GET", tail)
    assert response.status_code == 200, response.text
    return response.json()


async def _put_list(client, w: dict, actor: str, meeting_id: str, entries: dict[str, str]):
    body = {
        "entries": [
            {"membership_id": w[key]["membership_id"], "status": status}
            for key, status in entries.items()
        ]
    }
    return await _call(client, w, actor, "PUT", f"/meetings/{meeting_id}/attendance", body)


async def _put_sheet(client, w: dict, actor: str, meeting_id: str, entries: dict[str, str]):
    body = {
        "entries": [
            {"membership_id": w[key]["membership_id"], "status": status, "marks": []}
            for key, status in entries.items()
        ]
    }
    return await _call(client, w, actor, "PUT", f"/meetings/{meeting_id}/sheet", body)


async def _put_plan(client, w: dict, actor: str, meeting_id: str, unit_key: str, program_id: str):
    return await _call(
        client, w, actor, "PUT", f"/meetings/{meeting_id}/units/{w[unit_key]}/plan",
        {"program_id": program_id},
    )


async def _clear_plan(client, w: dict, actor: str, meeting_id: str, unit_key: str):
    return await _call(
        client, w, actor, "DELETE", f"/meetings/{meeting_id}/units/{w[unit_key]}/plan"
    )


def _ok(response, status: int = 200) -> dict:
    assert response.status_code == status, response.text
    return response.json()


def _refused(response, status: int, detail: str) -> None:
    assert (response.status_code, response.json()["detail"]) == (status, detail), response.text


def _slug(meeting: dict) -> str | None:
    return meeting["ministry"]["slug"] if meeting["ministry"] else None


async def _meetings(factory, client, label: str) -> dict:
    """`world`, plus `cou_0` (a counselor without ministry who leads `ub`, a second unit of
    adventurers, with `a2` in it) and today's meetings `ma`, `mp` and `m0`: of adventurers, of
    pathfinders and of the whole club."""
    w = await world(factory, label)
    w["cou_0"] = await staff(factory, f"{label}-cou0", w["club"], "COUNSELOR")
    w["ub"] = await unit(factory, f"{label}-ub", w["club"], "adventurers", w["cou_0"])
    await into_unit(w["a2"], w["ub"])
    for key, ministry in (("ma", "adventurers"), ("mp", "pathfinders"), ("m0", None)):
        w[key] = _ok(await _create(client, w, "director", ministry=ministry), 201)["id"]
    return w


async def _program(factory, label: str, ministry: str) -> str:
    program_id = uuid.uuid4()
    await execute(
        "INSERT INTO programs (id, ministry_id, kind, slug, name, status, issuer_level, sort_order)"
        " SELECT :id, id, 'CLASS', :slug, :name, 'PUBLISHED', 'CLUB', 1 FROM ministries"
        " WHERE slug = :ministry",
        id=program_id, slug=f"{factory.prefix}-{label}", name=factory.name(label),
        ministry=ministry,
    )
    return str(program_id)


async def _rows(meeting_id: str) -> dict[str, str]:
    rows = await fetch_all(
        "SELECT membership_id, status FROM club_attendance WHERE meeting_id = :m",
        m=uuid.UUID(meeting_id),
    )
    return {str(row["membership_id"]): row["status"] for row in rows}


async def _logs(meeting_id: str, person: dict) -> list[str]:
    rows = await fetch_all(
        "SELECT status FROM activity_logs WHERE meeting_id = :m AND user_id = :u"
        " AND category = 'ATTENDANCE'",
        m=uuid.UUID(meeting_id), u=uuid.UUID(person["id"]),
    )
    return [row["status"] for row in rows]


async def _move(client, w: dict, person: str, ministry: str) -> None:
    _ok(await _call(
        client, w, "director", "PATCH", f"/members/{w[person]['membership_id']}/ministry",
        {"ministry": ministry},
    ))


def _members(w: dict, *keys: str) -> set[str]:
    return {w[key]["membership_id"] for key in keys}


def _attendees(detail: dict) -> set[str]:
    return {row["membership_id"] for row in detail["attendees"]}


# ----------------------------------------------------------------------------
# Birth and identity
# ----------------------------------------------------------------------------
async def test_a_meeting_is_born_in_the_creators_ministry(client, factory):
    w = await world(factory, "born")
    for actor in ("dir_a", "sec_a"):
        born = _ok(await _create(client, w, actor, title=f"Propia {actor}"), 201)
        assert _slug(born) == "adventurers"
        named = await _create(client, w, actor, title=f"Suya {actor}", ministry="adventurers")
        assert _slug(_ok(named, 201)) == "adventurers"
        _refused(
            await _create(client, w, actor, title="Ajena", ministry="pathfinders"),
            403, CLUB_WIDE_ONLY,
        )
    plain = _ok(await _create(client, w, "director", title="Del club"), 201)
    assert _slug(plain) is None
    row = await fetch_one(
        "SELECT metadata_json FROM audit_log WHERE action = 'MEETING_CREATE' AND entity_id = :id",
        id=plain["id"],
    )
    assert row["metadata_json"]["ministry"] is None
    _refused(
        await _create(client, w, "director", title="De nadie", ministry="unknown-one"),
        422, "ministry_not_in_club",
    )


async def test_two_ministries_meet_the_same_day(client, factory):
    w = await world(factory, "sameday")
    for ministry in ("adventurers", "pathfinders", None):
        _ok(await _create(client, w, "director", title="Sábado", ministry=ministry), 201)
    for actor, ministry in (("director", "adventurers"), ("dir_a", None), ("director", None)):
        _refused(
            await _create(client, w, actor, title="SÁBADO", ministry=ministry), 409, DUPLICATE
        )

    # Renaming asks the same question, inside the meeting's own ministry.
    other = _ok(await _create(client, w, "dir_a", title="Otra"), 201)
    renamed = await _call(
        client, w, "dir_a", "PATCH", f"/meetings/{other['id']}", {"title": "sábado"}
    )
    _refused(renamed, 409, DUPLICATE)


# ----------------------------------------------------------------------------
# Who sees which
# ----------------------------------------------------------------------------
async def test_each_ministry_sees_its_own_meetings(client, factory):
    w = await _meetings(factory, client, "sees")
    program = await _program(factory, "sees-class", "adventurers")
    before = {key: await _rows(w[key]) for key in ("mp", "m0")}
    for actor in ("dir_a", "sec_a"):
        listed = await _get(client, w, actor, "/meetings")
        assert {row["id"]: _slug(row) for row in listed} == {w["ma"]: "adventurers"}
        for key in ("mp", "m0"):
            path = f"/meetings/{w[key]}"
            for response in (
                await _call(client, w, actor, "GET", path),
                await _call(client, w, actor, "PATCH", path, {"title": "Otra"}),
                await _put_list(client, w, actor, w[key], {"a1": "PRESENT"}),
                await _put_sheet(client, w, actor, w[key], {"a1": "PRESENT"}),
                await _put_plan(client, w, actor, w[key], "ua", program),
                await _clear_plan(client, w, actor, w[key], "ua"),
            ):
                _refused(response, 404, MEETING_NOT_FOUND)
    # An instructor records nothing, and reads the same.
    assert [row["id"] for row in await _get(client, w, "ins_a", "/meetings")] == [w["ma"]]
    _refused(await _call(client, w, "ins_a", "GET", f"/meetings/{w['m0']}"), 404, MEETING_NOT_FOUND)
    assert {key: await _rows(w[key]) for key in ("mp", "m0")} == before

    listed = await _get(client, w, "director", "/meetings")
    assert {row["id"]: _slug(row) for row in listed} == {
        w["ma"]: "adventurers", w["mp"]: "pathfinders", w["m0"]: None
    }


async def test_a_counselor_sees_the_meetings_of_their_units(client, factory):
    w = await _meetings(factory, client, "counselor")
    for actor in ("cou_a", "cou_0"):
        listed = await _get(client, w, actor, "/meetings")
        assert {row["id"] for row in listed} == {w["ma"], w["m0"]}
        _refused(
            await _call(client, w, actor, "GET", f"/meetings/{w['mp']}"), 404, MEETING_NOT_FOUND
        )

    # An instructor who leads a unit is bound to it like a counselor.
    w["ins_u"] = await staff(factory, "counselor-insu", w["club"], "INSTRUCTOR", "adventurers")
    await unit(factory, "counselor-uc", w["club"], "adventurers", w["ins_u"])
    listed = await _get(client, w, "ins_u", "/meetings")
    assert {row["id"] for row in listed} == {w["ma"], w["m0"]}

    # One ministry: theirs, and no other.
    assert _slug(_ok(await _create(client, w, "cou_0", title="De la unidad"), 201)) == "adventurers"
    _refused(
        await _create(client, w, "cou_0", title="Ajena", ministry="pathfinders"),
        403, CLUB_WIDE_ONLY,
    )

    w["both"] = await staff(factory, "counselor-both", w["club"], "COUNSELOR")
    await unit(factory, "counselor-ba", w["club"], "adventurers", w["both"])
    await unit(factory, "counselor-bp", w["club"], "pathfinders", w["both"])
    _refused(await _create(client, w, "both", title="Doble"), 422, "ministry_required")
    named = await _create(client, w, "both", title="Doble", ministry="adventurers")
    assert _slug(_ok(named, 201)) == "adventurers"
    _refused(
        await _create(client, w, "both", title="Doble", ministry="youth"), 403, CLUB_WIDE_ONLY
    )

    w["none"] = await staff(factory, "counselor-none", w["club"], "COUNSELOR")
    await unit(factory, "counselor-n0", w["club"], None, w["none"])
    assert _slug(_ok(await _create(client, w, "none", title="Sin ministerio"), 201)) is None
    _refused(
        await _create(client, w, "none", title="Con ministerio", ministry="adventurers"),
        403, CLUB_WIDE_ONLY,
    )


# ----------------------------------------------------------------------------
# The list
# ----------------------------------------------------------------------------
async def test_the_list_of_a_ministry_meeting_is_that_ministry(client, factory):
    w = await _meetings(factory, client, "list")
    left = await staff(factory, "list-left", w["club"], "STUDENT", "adventurers")
    await execute(
        "UPDATE club_memberships SET status = 'ENDED' WHERE id = :id",
        id=uuid.UUID(left["membership_id"]),
    )
    adventurers = _members(w, "dir_a", "sec_a", "ins_a", "cou_a", "a1", "a2")
    for actor in ("director", "dir_a"):
        detail = await _get(client, w, actor, f"/meetings/{w['ma']}")
        assert _slug(detail) == "adventurers"
        assert _attendees(detail) == adventurers
    everyone = adventurers | _members(w, "director", "p1", "n1", "cou_0")
    assert _attendees(await _get(client, w, "director", f"/meetings/{w['m0']}")) == everyone

    for actor in ("director", "dir_a"):
        _refused(
            await _put_list(client, w, actor, w["ma"], {"a1": "PRESENT", "p1": "PRESENT"}),
            404, MEMBERSHIP_NOT_FOUND,
        )
        assert await _rows(w["ma"]) == {}
    for actor in ("director", "dir_a"):
        saved = _ok(
            await _put_sheet(client, w, actor, w["ma"], {"p1": "PRESENT", "a1": "PRESENT"})
        )
        assert _slug(saved) == "adventurers"
        assert saved["rejected"] == [
            {"membership_id": w["p1"]["membership_id"], "reason": "not_found"}
        ]
        assert await _rows(w["ma"]) == {w["a1"]["membership_id"]: "PRESENT"}


async def test_a_ministry_list_never_deletes_a_row_that_left(client, factory):
    w = await _meetings(factory, client, "left")
    a1, a2 = w["a1"]["membership_id"], w["a2"]["membership_id"]
    _ok(await _put_list(client, w, "dir_a", w["ma"], {"a1": "PRESENT"}))
    await _move(client, w, "a1", "pathfinders")

    # Neither the ministry's direction nor the club's: `a1` is no longer on this list.
    for actor in ("dir_a", "director"):
        detail = _ok(await _put_list(client, w, actor, w["ma"], {"a2": "PRESENT"}))
        assert a1 not in _attendees(detail)
        assert await _rows(w["ma"]) == {a1: "PRESENT", a2: "PRESENT"}
        assert await _logs(w["ma"], w["a1"]) == ["APPROVED"]

    # A phone that read the list before the move sends their row back: refused whatever the
    # status, also the stored one, and nothing is written.
    for status in ("PRESENT", "ABSENT"):
        _refused(
            await _put_list(client, w, "dir_a", w["ma"], {"a1": status, "a2": "LATE"}),
            404, MEMBERSHIP_NOT_FOUND,
        )
    # The sheet leaves out only that row.
    saved = _ok(await _put_sheet(client, w, "dir_a", w["ma"], {"a1": "ABSENT", "a2": "LATE"}))
    assert saved["rejected"] == [{"membership_id": a1, "reason": "not_found"}]
    assert await _rows(w["ma"]) == {a1: "PRESENT", a2: "LATE"}
    assert await _logs(w["ma"], w["a1"]) == ["APPROVED"]


async def test_a_save_never_tells_the_status_of_someone_out_of_reach(client, factory):
    w = await _meetings(factory, client, "tells")
    _ok(await _put_list(client, w, "director", w["m0"], {"p1": "PRESENT"}))
    answers = set()
    for person in ("p1", "x1"):  # of another ministry, and of another club
        for status in ("PRESENT", "LATE", "ABSENT", "JUSTIFIED"):
            response = await _put_list(client, w, "cou_a", w["m0"], {person: status})
            answers.add((response.status_code, response.text))
    assert len(answers) == 1
    _refused(response, 404, MEMBERSHIP_NOT_FOUND)
    assert await _rows(w["m0"]) == {w["p1"]["membership_id"]: "PRESENT"}
    assert await _logs(w["m0"], w["p1"]) == ["APPROVED"]


async def test_the_unit_of_the_day_of_another_ministry_is_not_named(client, factory):
    w = await _meetings(factory, client, "ofday")
    p1 = w["p1"]["membership_id"]

    async def shown(actor: str) -> str | None:
        detail = await _get(client, w, actor, f"/meetings/{w['m0']}")
        (row,) = [row for row in detail["attendees"] if row["membership_id"] == p1]
        return row["unit"]["id"] if row["unit"] else None

    _ok(await _put_list(client, w, "director", w["m0"], {"p1": "PRESENT"}))
    await _move(client, w, "p1", "adventurers")
    await into_unit(w["p1"], w["ua"])
    assert await shown("director") == w["up"]
    assert await shown("cou_a") is None

    # A unit without ministry is not of another one: the roster names it too.
    await execute(
        "UPDATE club_attendance SET unit_id = :u WHERE membership_id = :m",
        u=uuid.UUID(w["u0"]), m=uuid.UUID(p1),
    )
    assert await shown("cou_a") == w["u0"]


async def test_a_club_wide_list_keeps_the_rows_of_others(client, factory):
    w = await _meetings(factory, client, "others")
    a1, a2, p1 = (w[key]["membership_id"] for key in ("a1", "a2", "p1"))
    everyone = {"a1": "PRESENT", "a2": "PRESENT", "p1": "PRESENT"}
    _ok(await _put_list(client, w, "director", w["m0"], everyone))

    detail = _ok(await _put_list(client, w, "cou_a", w["m0"], {"a1": "LATE"}))
    assert _attendees(detail) == {a1}
    assert await _rows(w["m0"]) == {a1: "LATE", a2: "PRESENT", p1: "PRESENT"}
    # An empty list only takes away their own.
    _ok(await _put_list(client, w, "cou_a", w["m0"], {}))
    assert await _rows(w["m0"]) == {a2: "PRESENT", p1: "PRESENT"}
    for key in ("a2", "p1"):
        assert await _logs(w["m0"], w[key]) == ["APPROVED"]

    _refused(await _put_list(client, w, "cou_a", w["m0"], {"a2": "ABSENT"}), 403, OUTSIDE_UNIT)
    _refused(
        await _put_list(client, w, "cou_a", w["m0"], {"p1": "ABSENT"}), 404, MEMBERSHIP_NOT_FOUND
    )
    saved = _ok(await _put_sheet(client, w, "cou_a", w["m0"], {"a2": "ABSENT", "p1": "ABSENT"}))
    assert saved["rejected"] == [
        {"membership_id": a2, "reason": "outside_unit"},
        {"membership_id": p1, "reason": "not_found"},
    ]
    assert await _rows(w["m0"]) == {a2: "PRESENT", p1: "PRESENT"}


async def test_a_unit_without_ministry_shows_only_the_people_within_reach(client, factory):
    """A counselor of adventurers may lead a unit of the whole club: its pathfinders are neither
    on their list nor theirs to write."""
    w = await _meetings(factory, client, "mixed")
    await execute(
        "UPDATE club_units SET counselor_id = :c WHERE id = :u",
        c=uuid.UUID(w["cou_a"]["id"]), u=uuid.UUID(w["u0"]),
    )
    for key in ("a1", "p1"):
        await into_unit(w[key], w["u0"])
    a1, p1 = w["a1"]["membership_id"], w["p1"]["membership_id"]
    _ok(await _put_list(client, w, "director", w["m0"], {"a1": "PRESENT", "p1": "PRESENT"}))

    assert _attendees(await _get(client, w, "cou_a", f"/meetings/{w['m0']}")) == {a1}
    _ok(await _put_list(client, w, "cou_a", w["m0"], {}))
    assert await _rows(w["m0"]) == {p1: "PRESENT"}


# ----------------------------------------------------------------------------
# Changing the ministry of a meeting
# ----------------------------------------------------------------------------
async def test_the_ministry_of_a_meeting_changes_only_while_empty(client, factory):
    w = await _meetings(factory, client, "change")

    async def patch(actor: str, meeting_id: str, **body):
        return await _call(client, w, actor, "PATCH", f"/meetings/{meeting_id}", body)

    meeting = _ok(await _create(client, w, "director", title="Vacía"), 201)["id"]
    assert _slug(_ok(await patch("director", meeting, ministry="pathfinders"))) == "pathfinders"
    assert _slug(_ok(await patch("director", meeting, ministry=None))) is None
    assert _slug(_ok(await patch("director", meeting, ministry="adventurers"))) == "adventurers"
    audit = await fetch_all(
        "SELECT metadata_json AS m FROM audit_log WHERE entity_id = :id"
        " AND action = 'MEETING_UPDATE' ORDER BY created_at",
        id=meeting,
    )
    assert [(row["m"]["fields"], row["m"]["ministry_from"], row["m"]["ministry_to"])
            for row in audit] == [
        (["ministry"], None, "pathfinders"),
        (["ministry"], "pathfinders", None),
        (["ministry"], None, "adventurers"),
    ]
    _refused(await patch("director", meeting, ministry="unknown-one"), 422, "ministry_not_in_club")

    # The other two of the day have the same kind and no title.
    _refused(await patch("director", w["ma"], ministry="pathfinders"), 409, DUPLICATE)
    _refused(await patch("director", w["ma"], ministry=None), 409, DUPLICATE)

    for body in ({"ministry": "pathfinders"}, {"ministry": None}, {"ministry": "adventurers"}):
        _refused(await patch("dir_a", w["ma"], **body), 403, CLUB_WIDE_ONLY)
        # A counselor without a ministry reaches the whole club, and still leads only a unit.
        _refused(await patch("cou_0", w["ma"], **body), 403, CLUB_WIDE_ONLY)
    assert _ok(await patch("dir_a", w["ma"], notes="Traer Biblia"))["notes"] == "Traer Biblia"

    _ok(await _put_list(client, w, "director", meeting, {"a1": "ABSENT"}))
    for ministry in ("pathfinders", None):
        _refused(await patch("director", meeting, ministry=ministry), 409, "meeting_has_attendance")
    # A form that sends the ministry it already has changes nothing of it.
    saved = _ok(await patch("director", meeting, ministry="adventurers", title="Con lista"))
    assert (_slug(saved), saved["title"]) == ("adventurers", "Con lista")


async def test_the_ministry_never_changes_under_a_list_being_saved(client, factory):
    w = await _meetings(factory, client, "race")
    member = uuid.UUID(w["a1"]["membership_id"])
    meeting = _ok(await _create(client, w, "director", title="Carrera"), 201)["id"]
    path = f"/meetings/{meeting}"

    # A list being saved holds the meeting; the change waits, and then sees its row.
    async with SessionLocal() as other:
        ids = {"m": uuid.UUID(meeting), "member": member}
        await other.execute(text("SELECT 1 FROM club_meetings WHERE id = :m FOR UPDATE"), ids)
        await other.execute(
            text("INSERT INTO club_attendance (meeting_id, membership_id, status)"
                 " VALUES (:m, :member, 'PRESENT')"), ids,
        )
        change = asyncio.create_task(
            _call(client, w, "director", "PATCH", path, {"ministry": "pathfinders"})
        )
        await asyncio.sleep(0.5)
        assert not change.done()
        await other.commit()
    _refused(await change, 409, "meeting_has_attendance")

    # The other way round: the list waits, and is the one of the new ministry.
    await execute("DELETE FROM club_attendance WHERE meeting_id = :m", m=uuid.UUID(meeting))
    async with SessionLocal() as other:
        await other.execute(
            text("UPDATE club_meetings SET ministry_id ="
                 " (SELECT id FROM ministries WHERE slug = 'pathfinders') WHERE id = :m"),
            {"m": uuid.UUID(meeting)},
        )
        save = asyncio.create_task(_put_list(client, w, "director", meeting, {"a1": "PRESENT"}))
        await asyncio.sleep(0.5)
        assert not save.done()
        await other.commit()
    _refused(await save, 404, MEMBERSHIP_NOT_FOUND)
    assert await _rows(meeting) == {}


async def _while_it_changes(meeting_id: str, ministry: str, call):
    """The answer to `call`, sent while somebody else is halfway through moving the meeting to
    `ministry`: it has to wait for them."""
    async with SessionLocal() as other:
        await other.execute(
            text("UPDATE club_meetings SET ministry_id ="
                 " (SELECT id FROM ministries WHERE slug = :ministry) WHERE id = :m"),
            {"m": uuid.UUID(meeting_id), "ministry": ministry},
        )
        waiting = asyncio.create_task(call)
        await asyncio.sleep(0.5)
        assert not waiting.done()
        await other.commit()
    return await waiting


async def test_a_meeting_that_leaves_while_a_save_waits_is_not_found(client, factory):
    w = await _meetings(factory, client, "leaves")
    program = await _program(factory, "leaves-a", "adventurers")
    meeting = _ok(await _create(client, w, "dir_a", title="Se va", notes="Privado"), 201)["id"]
    path = f"/meetings/{meeting}"
    for call in (
        lambda: _put_list(client, w, "dir_a", meeting, {}),
        lambda: _put_list(client, w, "dir_a", meeting, {"a1": "PRESENT"}),
        lambda: _put_sheet(client, w, "dir_a", meeting, {}),
        lambda: _put_sheet(client, w, "dir_a", meeting, {"a1": "PRESENT"}),
        lambda: _put_plan(client, w, "dir_a", meeting, "ua", program),
        lambda: _call(client, w, "dir_a", "PATCH", path, {"title": "Tomada"}),
    ):
        _refused(await _while_it_changes(meeting, "pathfinders", call()), 404, MEETING_NOT_FOUND)
        after = await _get(client, w, "director", path)
        assert (after["title"], after["plans"], after["sheet"]["frozen"]) == ("Se va", [], False)
        assert await _rows(meeting) == {}
        back = await _call(client, w, "director", "PATCH", path, {"ministry": "adventurers"})
        assert _slug(_ok(back)) == "adventurers"

    # Whoever still sees it plans by its new ministry.
    planned = _put_plan(client, w, "director", meeting, "ua", program)
    _refused(
        await _while_it_changes(meeting, "pathfinders", planned), 409, "unit_ministry_mismatch"
    )


async def test_the_ministry_of_a_meeting_does_not_change_under_plans_that_do_not_fit(
    client, factory
):
    w = await _meetings(factory, client, "misfit")
    adventurers = await _program(factory, "misfit-a", "adventurers")
    pathfinders = await _program(factory, "misfit-p", "pathfinders")
    meeting = _ok(await _create(client, w, "director", title="Con planes"), 201)["id"]

    async def change(ministry: str | None):
        return await _call(
            client, w, "director", "PATCH", f"/meetings/{meeting}", {"ministry": ministry}
        )

    async def planned() -> set[str]:
        detail = await _get(client, w, "director", f"/meetings/{meeting}")
        return {plan["unit_id"] for plan in detail["plans"]}

    _ok(await _put_plan(client, w, "director", meeting, "ub", adventurers))
    for unit_key, program, code in (
        ("ua", pathfinders, "program_not_in_club_ministry"),
        ("up", adventurers, "unit_ministry_mismatch"),
    ):
        _ok(await _put_plan(client, w, "director", meeting, unit_key, program))
        _refused(await change("adventurers"), 409, code)
        assert await planned() == {w["ub"], w[unit_key]}
        assert _slug(_ok(await change(None))) is None
        assert (await _clear_plan(client, w, "director", meeting, unit_key)).status_code == 204

    assert _slug(_ok(await change("adventurers"))) == "adventurers"
    assert _slug(_ok(await change(None))) is None
    assert await planned() == {w["ub"]}


# ----------------------------------------------------------------------------
# Figures
# ----------------------------------------------------------------------------
async def test_figures_count_every_meeting(client, factory):
    w = await _meetings(factory, client, "figures")
    for key in ("ma", "m0"):
        _ok(await _put_list(client, w, "director", w[key], {"a1": "PRESENT"}))
    # `cou_0` sees `ma` and `m0`, like any counselor of a unit of adventurers.
    for actor, meetings in (("dir_a", 1), ("director", 3), ("cou_a", 2), ("ins_a", 1)):
        summary = await _get(client, w, actor, "/attendance/summary")
        assert summary["meetings"] == meetings, actor
        (row,) = [r for r in summary["members"] if r["user_id"] == w["a1"]["id"]]
        assert (row["meetings"], row["pct"]) == (2, 100.0)


async def test_the_detail_of_a_club_wide_meeting_follows_the_reach(client, factory):
    w = await _meetings(factory, client, "detail")
    adventurers = await _program(factory, "detail-a", "adventurers")
    pathfinders = await _program(factory, "detail-p", "pathfinders")
    everyone = {"a1": "PRESENT", "a2": "PRESENT", "p1": "PRESENT", "n1": "PRESENT"}
    saved = _ok(await _put_sheet(client, w, "director", w["m0"], everyone))
    assert saved["rejected"] == []
    for unit_key, program in (("ua", adventurers), ("ub", adventurers), ("up", pathfinders)):
        _ok(await _put_plan(client, w, "director", w["m0"], unit_key, program))

    whole = await _get(client, w, "director", f"/meetings/{w['m0']}")
    assert {row["unit_id"] for row in whole["unit_points"]} == {w["ua"], w["ub"], w["up"], None}
    assert {row["unit_id"] for row in whole["plans"]} == {w["ua"], w["ub"], w["up"]}

    seen = await _get(client, w, "cou_a", f"/meetings/{w['m0']}")
    assert _attendees(seen) == _members(w, "a1")
    # The other units of the ministry, as today; none of another, nor who has no unit nor it.
    assert {row["unit_id"] for row in seen["unit_points"]} == {w["ua"], w["ub"]}
    assert [(row["unit_id"], row["members"]) for row in seen["plans"]] == [(w["ua"], 1)]
    # The card counts the whole meeting, for whoever sees it.
    assert seen["counts"] == whole["counts"] == {
        "present": 4, "late": 0, "absent": 0, "justified": 0
    }


# ----------------------------------------------------------------------------
# Plans
# ----------------------------------------------------------------------------
async def test_a_plan_follows_the_meetings_ministry(client, factory):
    w = await _meetings(factory, client, "plan")
    adventurers = await _program(factory, "plan-a", "adventurers")
    pathfinders = await _program(factory, "plan-p", "pathfinders")
    for actor in ("director", "dir_a", "cou_a"):
        _refused(
            await _put_plan(client, w, actor, w["ma"], "ua", pathfinders),
            409, "program_not_in_club_ministry",
        )
        _ok(await _put_plan(client, w, actor, w["ma"], "ua", adventurers))
    for program in (adventurers, pathfinders):
        _refused(
            await _put_plan(client, w, "director", w["ma"], "up", program),
            409, "unit_ministry_mismatch",
        )
    _ok(await _put_plan(client, w, "director", w["ma"], "u0", adventurers))

    # A unit out of reach is one of another club, archived or not: also to clear its plan.
    for unit_key in ("up", "u0"):
        _refused(
            await _put_plan(client, w, "dir_a", w["ma"], unit_key, adventurers),
            404, UNIT_NOT_FOUND,
        )
        _refused(await _clear_plan(client, w, "dir_a", w["ma"], unit_key), 404, UNIT_NOT_FOUND)
    detail = await _get(client, w, "dir_a", f"/meetings/{w['ma']}")
    assert [plan["unit_id"] for plan in detail["plans"]] == [w["ua"]]
    await execute(
        "UPDATE club_units SET status = 'archived' WHERE id = :id", id=uuid.UUID(w["u0"])
    )
    _refused(await _clear_plan(client, w, "dir_a", w["ma"], "u0"), 404, UNIT_NOT_FOUND)
    assert (await _clear_plan(client, w, "director", w["ma"], "u0")).status_code == 204
    assert (await _clear_plan(client, w, "dir_a", w["ma"], "ua")).status_code == 204


# ----------------------------------------------------------------------------
# Nothing changes without ministries
# ----------------------------------------------------------------------------
async def test_a_club_without_ministries_meets_as_before(client, factory):
    club = await club_with(factory, "plain", [])
    membership = await fetch_one(
        "SELECT id FROM club_memberships WHERE user_id = :u",
        u=uuid.UUID(club["director"]["id"]),
    )
    w = {"club": club, "director": {**club["director"], "membership_id": str(membership["id"])}}
    w["sec"] = await staff(factory, "plain-sec", club, "CLUB_SECRETARY")
    w["ins"] = await staff(factory, "plain-ins", club, "INSTRUCTOR")
    w["cou"] = await staff(factory, "plain-cou", club, "COUNSELOR")
    w["idle"] = await staff(factory, "plain-idle", club, "COUNSELOR")
    w["m"] = await staff(factory, "plain-m", club, "STUDENT")
    await into_unit(w["m"], await unit(factory, "plain-u", club, None, w["cou"]))

    ids = set()
    for days, actor in enumerate(("director", "sec", "cou")):
        held_on = (_today() - timedelta(days=days)).isoformat()
        born = _ok(await _create(client, w, actor, held_on=held_on), 201)
        assert born["ministry"] is None
        ids.add(born["id"])
        for saved in (
            await _put_list(client, w, actor, born["id"], {"m": "PRESENT"}),
            await _put_sheet(client, w, actor, born["id"], {"m": "LATE"}),
        ):
            assert _ok(saved)["ministry"] is None
        assert await _rows(born["id"]) == {w["m"]["membership_id"]: "LATE"}
    for actor in ("director", "sec", "ins", "cou", "idle"):
        listed = await _get(client, w, actor, "/meetings")
        assert {row["id"] for row in listed} == ids, actor
        assert all(row["ministry"] is None for row in listed)
        assert (await _get(client, w, actor, "/attendance/summary"))["meetings"] == 3
