"""The meeting sheet through the API: each club's settings for it, the «late» status and
the previous save.

The pure rules are in `test_meeting_sheet_rules.py`. The world is one club with its staff, two
students in different units, a minor with a guardian, and people of another club. A test that
changes the sheet settings of a club asks for `default_sheet`: the others count on the defaults.
"""
import json
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import event, text

from app.config import settings
from app.db import SessionLocal, engine
from app.services.meeting_sheet import LEGACY_SHEET, default_settings, freeze
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db

CLUBS = "/api/v1/clubs"
TODAY = date.today()

pytestmark = requires_db
factory = module_factory("meetingsheet")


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


async def _membership(user: dict, club: dict, *, role="STUDENT", unit_id=None, status="ACTIVE",
                      consent_by: dict | None = None) -> str:
    membership_id = uuid.uuid4()
    await _exec(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, unit_id,"
        " started_at, consent_by_id, consent_at) VALUES (:id, :user, :club, :role, :status,"
        " 'ADMIN', :unit, now() - interval '1 year', :cby, :cat)",
        id=membership_id, user=uuid.UUID(user["id"]), club=uuid.UUID(club["id"]), role=role,
        status=status, unit=uuid.UUID(unit_id) if unit_id else None,
        cby=uuid.UUID(consent_by["id"]) if consent_by else None,
        cat=TODAY if consent_by else None,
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


@pytest_asyncio.fixture(scope="module")
async def world(factory):
    association = await factory.org("assoc", "association")
    club = await factory.org("club", "club", association)
    other_club = await factory.org("club-b", "club", association)
    adventurer_club = await factory.org("club-adv", "club", association)
    await _exec(
        "UPDATE organizations SET ministry_id ="
        " (SELECT id FROM ministries WHERE slug = 'adventurers') WHERE id = :id",
        id=uuid.UUID(adventurer_club["id"]),
    )
    p = {
        "director": await factory.user("director", "CLUB_DIRECTOR", club["id"]),
        "secretary": await factory.user("secretary", "CLUB_SECRETARY", club["id"]),
        "counselor": await factory.user("counselor", "COUNSELOR", club["id"]),
        "instructor": await factory.user("instructor", "INSTRUCTOR", club["id"]),
        "student": await factory.user("student", "STUDENT", club["id"]),
        "mate": await factory.user("mate", "STUDENT", club["id"]),
        "minor": await factory.user("minor", "STUDENT", club["id"], is_minor=True),
        "guardian": await factory.user("guardian", "PARENT_GUARDIAN"),
        "director_b": await factory.user("director-b", "CLUB_DIRECTOR", other_club["id"]),
        "outsider": await factory.user("outsider", "STUDENT", other_club["id"]),
        "director_adv": await factory.user("director-adv", "CLUB_DIRECTOR", adventurer_club["id"]),
        "admin": await factory.user("admin", "ADMIN_ASSOCIATION", association["id"]),
        "master": await factory.user("master", "MASTER_GC"),
        "stranger": await factory.user("stranger", "STUDENT"),
    }
    await _set(p["student"], birth_date=date(1990, 5, 17), verification_status="VERIFIED")
    await _set(p["minor"], birth_date=date(2014, 5, 4))
    await _set(p["secretary"], verification_status="VERIFIED")
    await _set(p["instructor"], verification_status="VERIFIED")
    await _exec(
        "INSERT INTO guardianships (id, guardian_id, child_id, relationship, consent_status)"
        " VALUES (gen_random_uuid(), :g, :c, 'PARENT', 'APPROVED')",
        g=uuid.UUID(p["guardian"]["id"]), c=uuid.UUID(p["minor"]["id"]),
    )
    u1 = await _unit(club, factory.name("Águilas"), p["counselor"])
    u2 = await _unit(club, factory.name("Halcones"))
    await _membership(p["director"], club, role="CLUB_DIRECTOR")
    await _membership(p["secretary"], club, role="CLUB_SECRETARY")
    await _membership(p["counselor"], club, role="COUNSELOR")
    await _membership(p["instructor"], club, role="INSTRUCTOR")
    await _membership(p["student"], club, unit_id=u1)
    await _membership(p["minor"], club, unit_id=u1, consent_by=p["guardian"])
    await _membership(p["mate"], club, unit_id=u2)
    await _membership(p["director_b"], other_club, role="CLUB_DIRECTOR")
    await _membership(p["outsider"], other_club)
    await _membership(p["director_adv"], adventurer_club, role="CLUB_DIRECTOR")
    return {**p, "club": club, "other_club": other_club, "adventurer_club": adventurer_club,
            "association": association, "u1": u1, "u2": u2}


@pytest_asyncio.fixture
async def default_sheet(world):
    """Puts the club back on the default sheet settings after the test."""
    yield
    await _exec(
        "DELETE FROM club_sheet_settings WHERE club_id = :id", id=uuid.UUID(world["club"]["id"])
    )


def _url(world, path: str = "") -> str:
    return f"{CLUBS}/{world['club']['id']}{path}"


_meeting_counter = iter(range(1, 10_000))


async def _meeting(client, world, actor="director", *, held_on=None, kind="REUNION", title=None):
    body = {"held_on": (held_on or TODAY - timedelta(days=7)).isoformat(), "kind": kind,
            "title": title or f"Reunión {next(_meeting_counter)}"}
    return await client.post(_url(world, "/meetings"), json=body, headers=world[actor]["headers"])


async def _attendance(client, world, meeting_id: str, actor: str, entries: dict[str, str]):
    body = {"entries": [
        {"membership_id": world[label]["membership_id"], "status": status}
        for label, status in entries.items()
    ]}
    return await client.put(
        _url(world, f"/meetings/{meeting_id}/attendance"), json=body, headers=world[actor]["headers"]
    )


async def _sheet(client, world, meeting_id: str, actor: str, entries: list[dict]):
    """The new save: `entries` already carry their `membership_id`."""
    return await client.put(
        _url(world, f"/meetings/{meeting_id}/sheet"), json={"entries": entries},
        headers=world[actor]["headers"],
    )


# ----------------------------------------------------------------------------
# Sheet settings
# ----------------------------------------------------------------------------
DEFAULT_MARKS = [
    {"key": "uniforme", "label": "Uniforme", "points": 2, "requires_attendance": True,
     "enabled": True, "reserved": True},
    {"key": "biblia", "label": "Biblia", "points": 2, "requires_attendance": True,
     "enabled": True, "reserved": True},
    {"key": "cuota", "label": "Cuota", "points": 0, "requires_attendance": False,
     "enabled": True, "reserved": True},
]
DEFAULT_SHEET = {
    "points_enabled": True, "punctuality_points": 2, "marks": DEFAULT_MARKS,
    "attendance_points": 5, "max_marks": 6, "max_mark_points": 10, "max_meeting_points": 20,
    "weekly_cap": 50, "covered_categories": ["puntualidad", "uniforme"], "is_default": True,
}


def _body(*extra: dict, punctuality: int = 2, **overrides: dict) -> dict:
    """A `PUT` body: the reserved marks (changed by `overrides`, per key) plus `extra`."""
    marks = [
        {"key": mark["key"], "label": mark["label"], "points": mark["points"], "enabled": True,
         **overrides.get(mark["key"], {})}
        for mark in DEFAULT_MARKS
    ]
    return {"points_enabled": True, "punctuality_points": punctuality, "marks": [*marks, *extra]}


def _custom(label: str, points: int = 1, **extra) -> dict:
    return {"label": label, "points": points, "enabled": True, **extra}


async def _get_settings(client, world, actor: str):
    return await client.get(_url(world, "/sheet-settings"), headers=world[actor]["headers"])


async def _put_settings(client, world, actor: str, body: dict):
    return await client.put(
        _url(world, "/sheet-settings"), json=body, headers=world[actor]["headers"]
    )


async def test_settings_default_and_reading_matrix(client, world):
    for actor in ("director", "secretary", "counselor", "instructor"):
        read = await _get_settings(client, world, actor)
        assert read.status_code == 200, (actor, read.text)
        assert read.json() == DEFAULT_SHEET, actor
    for actor in ("student", "director_b", "stranger"):
        denied = await _get_settings(client, world, actor)
        assert denied.status_code == 403, (actor, denied.text)


async def test_an_adventurer_club_starts_with_points_off(client, world):
    read = await client.get(
        f"{CLUBS}/{world['adventurer_club']['id']}/sheet-settings",
        headers=world["director_adv"]["headers"],
    )
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["points_enabled"] is False and body["covered_categories"] == []
    assert body["is_default"] is True


async def test_settings_writing_matrix(client, world, default_sheet):
    for actor in ("counselor", "instructor", "admin", "master", "student", "director_b"):
        denied = await _put_settings(client, world, actor, _body())
        assert denied.status_code == 403, (actor, denied.text)
        assert denied.json()["detail"] == "No tienes permiso para pasar lista en este club"
    assert (await _get_settings(client, world, "director")).json()["is_default"] is True

    for actor in ("director", "secretary"):
        saved = await _put_settings(client, world, actor, _body())
        assert saved.status_code == 200, (actor, saved.text)


async def test_settings_update_round_trip_and_audit(client, world, default_sheet):
    body = _body(_custom("  Cuaderno "), punctuality=3, biblia={"enabled": False})
    saved = await _put_settings(client, world, "director", body)
    assert saved.status_code == 200, saved.text
    out = saved.json()
    assert out["punctuality_points"] == 3 and out["is_default"] is False
    assert [mark["enabled"] for mark in out["marks"]] == [True, False, True, True]
    notebook = out["marks"][-1]
    assert notebook["key"].startswith("m-") and len(notebook["key"]) == 10
    assert notebook["label"] == "Cuaderno" and notebook["reserved"] is False
    assert notebook["requires_attendance"] is True
    assert (await _get_settings(client, world, "secretary")).json() == out

    audit = await fetch_one(
        "SELECT user_id, metadata_json FROM audit_log WHERE action = 'CLUB_SHEET_UPDATE'"
        " AND entity_type = 'CLUB' AND entity_id = :id ORDER BY created_at DESC LIMIT 1",
        id=world["club"]["id"],
    )
    assert str(audit["user_id"]) == world["director"]["id"]
    assert audit["metadata_json"]["before"]["punctuality_points"] == 2
    assert audit["metadata_json"]["after"]["marks"][-1]["key"] == notebook["key"]

    removed = await _put_settings(client, world, "secretary", _body())
    assert removed.status_code == 200, removed.text
    assert removed.json()["marks"] == DEFAULT_MARKS
    assert removed.json()["is_default"] is False
    rows = await fetch_all(
        "SELECT updated_by FROM club_sheet_settings WHERE club_id = :id",
        id=uuid.UUID(world["club"]["id"]),
    )
    assert [str(row["updated_by"]) for row in rows] == [world["secretary"]["id"]]


@pytest.mark.parametrize(
    "body, code",
    [
        (_body(_custom("Uno", 10), _custom("Dos", 10), punctuality=10), "sheet_points_over_limit"),
        (_body(*[_custom(f"M{i}", 0) for i in range(4)]), "sheet_too_many_marks"),
        ({**_body(), "marks": _body()["marks"][:2]}, "sheet_reserved_mark_missing"),
        (_body(_custom("Otra", key="m-deadbeef")), "sheet_unknown_mark"),
        (_body(_custom("biblia ")), "sheet_duplicate_label"),
    ],
)
async def test_settings_refuses_over_the_limit(client, world, default_sheet, body, code):
    refused = await _put_settings(client, world, "director", body)
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == code
    assert (await _get_settings(client, world, "director")).json()["is_default"] is True


async def test_settings_body_is_validated(client, world, default_sheet):
    for body in (
        _body(_custom("x" * 25)),
        _body(_custom("   ")),
        _body(_custom("Once", 11)),
        _body(punctuality=11),
        _body(_custom("Dos veces", key="cuota")),
        {**_body(), "weekly_cap": 500},
    ):
        refused = await _put_settings(client, world, "director", body)
        assert refused.status_code == 422, (body, refused.text)


# ----------------------------------------------------------------------------
# «Tarde» and the previous save (`PUT …/attendance`)
# ----------------------------------------------------------------------------
@pytest.fixture
def enforced(monkeypatch):
    """Turns leader verification on for one test (as in `test_leader_verification.py`)."""
    monkeypatch.setattr(
        settings, "LEADER_VERIFICATION_ENFORCED_FROM", date.today() - timedelta(days=1)
    )


async def _rows(meeting_id: str) -> dict[str, dict]:
    """The meeting's sheet rows, by membership id."""
    rows = await fetch_all(
        "SELECT membership_id, status, marks, points, conduct_points, unit_id"
        " FROM club_attendance WHERE meeting_id = :m", m=uuid.UUID(meeting_id),
    )
    return {str(row["membership_id"]): row for row in rows}


async def test_late_counts_as_attended(client, world):
    # A date of its own: the summary below counts this meeting only.
    held_on = TODAY - timedelta(days=60)
    meeting = (await _meeting(client, world, held_on=held_on)).json()
    logs = (
        "SELECT category, status FROM activity_logs WHERE meeting_id = :m AND user_id = :u"
    )
    ids = {"m": uuid.UUID(meeting["id"]), "u": uuid.UUID(world["student"]["id"])}

    late = await _attendance(client, world, meeting["id"], "director", {"student": "LATE"})
    assert late.status_code == 200, late.text
    assert late.json()["counts"]["late"] == 1 and late.json()["counts"]["present"] == 0
    assert [dict(row) for row in await fetch_all(logs, **ids)] == [
        {"category": "ATTENDANCE", "status": "APPROVED"}
    ]

    summary = await client.get(
        _url(world, "/attendance/summary"),
        params={"from": held_on.isoformat(), "to": held_on.isoformat()},
        headers=world["director"]["headers"],
    )
    assert summary.status_code == 200, summary.text
    (member,) = [
        row for row in summary.json()["members"]
        if row["membership_id"] == world["student"]["membership_id"]
    ]
    assert (member["meetings"], member["present"], member["pct"]) == (1, 1, 100.0)

    absent = await _attendance(client, world, meeting["id"], "director", {"student": "ABSENT"})
    assert absent.status_code == 200, absent.text
    assert await fetch_all(logs, **ids) == []


async def test_the_old_save_never_deletes_what_the_caller_cannot_send(client, world, enforced):
    # A member who has left the club since the list was saved.
    meeting = (await _meeting(client, world)).json()
    saved = await _attendance(
        client, world, meeting["id"], "director", {"student": "PRESENT", "mate": "LATE"}
    )
    assert saved.status_code == 200, saved.text
    gone = uuid.UUID(world["mate"]["membership_id"])
    await _exec("UPDATE club_memberships SET status = 'ENDED' WHERE id = :id", id=gone)
    try:
        again = await _attendance(
            client, world, meeting["id"], "director", {"student": "PRESENT"}
        )
        assert again.status_code == 200, again.text
        assert (await _rows(meeting["id"]))[str(gone)]["status"] == "LATE"
    finally:
        await _exec("UPDATE club_memberships SET status = 'ACTIVE' WHERE id = :id", id=gone)

    # A minor the counselor, without a church letter, is not shown.
    meeting = (await _meeting(client, world)).json()
    saved = await _attendance(
        client, world, meeting["id"], "director", {"student": "PRESENT", "minor": "PRESENT"}
    )
    assert saved.status_code == 200, saved.text
    again = await _attendance(client, world, meeting["id"], "counselor", {"student": "ABSENT"})
    assert again.status_code == 200, again.text
    rows = await _rows(meeting["id"])
    assert rows[world["minor"]["membership_id"]]["status"] == "PRESENT"
    assert rows[world["student"]["membership_id"]]["status"] == "ABSENT"


async def test_tomorrow_is_not_the_future(client, world):
    for days, expected in ((1, 200), (2, 422)):
        meeting = (await _meeting(client, world, held_on=TODAY + timedelta(days=days))).json()
        saved = await _attendance(client, world, meeting["id"], "director", {"student": "PRESENT"})
        assert saved.status_code == expected, (days, saved.text)
    assert saved.json()["detail"] == "No se pasa lista de una reunión futura"


async def test_the_old_save_stamps_the_unit(client, world):
    meeting = (await _meeting(client, world)).json()
    saved = await _attendance(
        client, world, meeting["id"], "director", {"student": "PRESENT", "mate": "ABSENT"}
    )
    assert saved.status_code == 200, saved.text
    rows = await _rows(meeting["id"])
    for label, unit in (("student", "u1"), ("mate", "u2")):
        row = rows[world[label]["membership_id"]]
        assert str(row["unit_id"]) == world[unit], label
        assert (row["marks"], row["points"], row["conduct_points"]) == ([], 0, 0), label
    frozen = await fetch_one(
        "SELECT sheet IS NULL AS unfrozen FROM club_meetings WHERE id = :id",
        id=uuid.UUID(meeting["id"]),
    )
    assert frozen["unfrozen"] is True


async def test_the_old_save_recomputes_a_row_that_had_marks(client, world):
    meeting = (await _meeting(client, world)).json()
    meeting_id = uuid.UUID(meeting["id"])
    await _exec(
        "UPDATE club_meetings SET sheet = CAST(:sheet AS jsonb) WHERE id = :id",
        sheet=json.dumps(freeze(default_settings(False))), id=meeting_id,
    )
    # One row with marks, and one that earned punctuality alone.
    for label, marks, points in (("student", ["uniforme", "cuota"], 4), ("mate", [], 2)):
        await _exec(
            "INSERT INTO club_attendance (meeting_id, membership_id, status, marks, points,"
            " conduct_points) VALUES (:m, :member, 'PRESENT', CAST(:marks AS jsonb), :p, :p)",
            m=meeting_id, member=uuid.UUID(world[label]["membership_id"]),
            marks=json.dumps(marks), p=points,
        )

    saved = await _attendance(
        client, world, meeting["id"], "director", {"student": "ABSENT", "mate": "ABSENT"}
    )
    assert saved.status_code == 200, saved.text
    rows = await _rows(meeting["id"])
    for label, marks in (("student", ["cuota"]), ("mate", [])):
        row = rows[world[label]["membership_id"]]
        assert (row["marks"], row["points"], row["conduct_points"]) == (marks, 0, 0), label

    audit = await fetch_one(
        "SELECT metadata_json FROM audit_log WHERE action = 'ATTENDANCE_RECORD'"
        " AND entity_id = :id AND metadata_json->>'membership_id' = :member",
        id=meeting["id"], member=world["student"]["membership_id"],
    )
    assert audit["metadata_json"]["marks_from"] == ["uniforme", "cuota"]
    assert audit["metadata_json"]["marks_to"] == ["cuota"]


# ----------------------------------------------------------------------------
# The meeting's detail (`GET /meetings/{id}`)
# ----------------------------------------------------------------------------
# The default sheet as a meeting shows it: enabled marks only, without `enabled`/`reserved`.
MEETING_MARKS = [
    {name: mark[name] for name in ("key", "label", "points", "requires_attendance")}
    for mark in DEFAULT_MARKS
]


async def _freeze(meeting_id: str, sheet: dict) -> None:
    await _exec(
        "UPDATE club_meetings SET sheet = CAST(:sheet AS jsonb) WHERE id = :id",
        sheet=json.dumps(sheet), id=uuid.UUID(meeting_id),
    )


async def _row(meeting_id: str, membership_id: str, *, status="PRESENT", marks=(), points=0,
               unit_id: str | None = None, by: dict | None = None) -> None:
    """A sheet row written directly, as the new save will leave it."""
    await _exec(
        "INSERT INTO club_attendance (meeting_id, membership_id, status, marks, points,"
        " unit_id, recorded_by_id) VALUES (:m, :member, :status, CAST(:marks AS jsonb), :points,"
        " :unit, :by)",
        m=uuid.UUID(meeting_id), member=uuid.UUID(membership_id), status=status,
        marks=json.dumps(list(marks)), points=points,
        unit=uuid.UUID(unit_id) if unit_id else None,
        by=uuid.UUID(by["id"]) if by else None,
    )


async def _detail(client, world, meeting_id: str, actor: str = "director") -> dict:
    read = await client.get(
        _url(world, f"/meetings/{meeting_id}"), headers=world[actor]["headers"]
    )
    assert read.status_code == 200, (actor, read.text)
    return read.json()


def _attendees(detail: dict) -> dict[str, dict]:
    return {row["membership_id"]: row for row in detail["attendees"]}


async def test_detail_carries_the_sheet(client, world, default_sheet):
    meeting = (await _meeting(client, world)).json()
    assert meeting["programme"] == []
    detail = await _detail(client, world, meeting["id"])
    assert detail["sheet"] == {
        "points_enabled": True, "punctuality_points": 2, "attendance_points": 5,
        "marks": MEETING_MARKS, "frozen": False, "legacy": False,
    }
    assert detail["programme"] == [] and detail["plans"] == [] and detail["unit_points"] == []

    await _freeze(meeting["id"], LEGACY_SHEET)
    sheet = (await _detail(client, world, meeting["id"]))["sheet"]
    assert (sheet["frozen"], sheet["legacy"], sheet["marks"]) == (True, True, [])

    await _freeze(meeting["id"], freeze({**default_settings(False), "punctuality_points": 3}))
    saved = await _put_settings(client, world, "director", _body(punctuality=2))
    assert saved.status_code == 200, saved.text
    sheet = (await _detail(client, world, meeting["id"]))["sheet"]
    assert sheet["punctuality_points"] == 3
    assert (sheet["frozen"], sheet["legacy"]) == (True, False)


async def test_detail_rows_carry_marks_points_and_who(client, world):
    meeting = (await _meeting(client, world)).json()
    await _row(
        meeting["id"], world["student"]["membership_id"], marks=["uniforme", "biblia"], points=6,
        unit_id=world["u1"], by=world["secretary"],
    )
    rows = _attendees(await _detail(client, world, meeting["id"]))

    scored = rows[world["student"]["membership_id"]]
    assert (scored["status"], scored["marks"], scored["points"]) == (
        "PRESENT", ["uniforme", "biblia"], 6
    )
    secretary = await fetch_one(
        "SELECT name FROM users WHERE id = :id", id=uuid.UUID(world["secretary"]["id"])
    )
    assert scored["recorded_by_name"] == secretary["name"]
    assert scored["recorded_at"] is not None

    blank = rows[world["mate"]["membership_id"]]
    assert (blank["status"], blank["marks"], blank["points"]) == (None, [], 0)
    assert blank["recorded_by_name"] is None and blank["recorded_at"] is None
    assert blank["unit"]["id"] == world["u2"]


async def test_a_past_meeting_keeps_the_unit_of_the_day(client, world):
    meeting = (await _meeting(client, world)).json()
    member = world["student"]["membership_id"]
    await _row(meeting["id"], member, points=6, unit_id=world["u1"])
    move = "UPDATE club_memberships SET unit_id = :unit WHERE id = :id"
    await _exec(move, unit=uuid.UUID(world["u2"]), id=uuid.UUID(member))
    try:
        detail = await _detail(client, world, meeting["id"])
        assert _attendees(detail)[member]["unit"]["id"] == world["u1"]
        (unit,) = detail["unit_points"]
        assert (unit["unit_id"], unit["points"]) == (world["u1"], 11)
        assert unit["name"] == _attendees(detail)[member]["unit"]["name"]
    finally:
        await _exec(move, unit=uuid.UUID(world["u1"]), id=uuid.UUID(member))

    # Every row counts, whoever reads; rows without a unit are grouped under null.
    await _row(meeting["id"], world["mate"]["membership_id"], status="LATE", points=2,
               unit_id=world["u2"])
    await _row(meeting["id"], world["secretary"]["membership_id"], status="ABSENT")
    detail = await _detail(client, world, meeting["id"], "counselor")
    assert {row["unit_id"]: row["points"] for row in detail["unit_points"]} == {
        world["u1"]: 11, world["u2"]: 7, None: 0
    }
    last = detail["unit_points"][-1]
    assert (last["unit_id"], last["name"]) == (None, None)


async def test_unit_points_hidden_without_points(client, world):
    meeting = (await _meeting(client, world)).json()
    await _freeze(meeting["id"], freeze({**default_settings(False), "points_enabled": False}))
    await _row(meeting["id"], world["student"]["membership_id"], unit_id=world["u1"])
    detail = await _detail(client, world, meeting["id"])
    assert detail["sheet"]["points_enabled"] is False
    assert detail["unit_points"] == []


async def test_inactive_rows_are_read_only_and_only_for_managers(client, world):
    meeting = (await _meeting(client, world)).json()
    member = world["student"]["membership_id"]
    await _row(meeting["id"], member, unit_id=world["u1"])
    status = "UPDATE club_memberships SET status = :status WHERE id = :id"
    await _exec(status, status="ENDED", id=uuid.UUID(member))
    try:
        for actor in ("director", "secretary"):
            row = _attendees(await _detail(client, world, meeting["id"], actor))[member]
            assert (row["status"], row["editable"]) == ("PRESENT", False), actor
        for actor in ("counselor", "instructor"):
            assert member not in _attendees(await _detail(client, world, meeting["id"], actor))
        # Without a row, someone who left is on nobody's list.
        other = (await _meeting(client, world)).json()
        assert member not in _attendees(await _detail(client, world, other["id"]))
    finally:
        await _exec(status, status="ACTIVE", id=uuid.UUID(member))


async def test_editable_follows_the_saving_rules(client, world):
    meeting = (await _meeting(client, world)).json()

    async def editable(actor: str) -> dict[str, bool]:
        detail = await _detail(client, world, meeting["id"], actor)
        return {key: row["editable"] for key, row in _attendees(detail).items()}

    director = await editable("director")
    own = world["director"]["membership_id"]
    assert director.pop(own) is False
    assert director and all(director.values())

    counselor = await editable("counselor")
    assert counselor[world["student"]["membership_id"]] is True
    assert counselor[world["minor"]["membership_id"]] is True
    assert all(counselor.values())

    for actor in ("instructor", "admin"):
        seen = await editable(actor)
        assert seen and not any(seen.values()), actor


async def test_nothing_is_editable_in_a_future_meeting(client, world):
    for days, expected in ((2, False), (1, True)):
        meeting = (await _meeting(client, world, held_on=TODAY + timedelta(days=days))).json()
        rows = _attendees(await _detail(client, world, meeting["id"]))
        assert rows.pop(world["director"]["membership_id"])["editable"] is False
        assert rows and {row["editable"] for row in rows.values()} == {expected}, days


async def test_detail_adds_no_query_per_row(client, factory):
    # A club of its own: thirty more members must not show up in the other tests.
    club = await factory.org("club-np", "club", await factory.org("assoc-np", "association"))
    director = await factory.user("np-director", "CLUB_DIRECTOR", club["id"])
    await _membership(director, club, role="CLUB_DIRECTOR")
    local = {"club": club, "director": director}
    meeting = (await _meeting(client, local)).json()

    async def add(first: int, last: int) -> None:
        for index in range(first, last):
            member = await factory.user(f"np-{index}", "STUDENT", club["id"])
            unit = await _unit(club, factory.name(f"np-unit-{index}"))
            await _membership(member, club, unit_id=unit)
            await _row(meeting["id"], member["membership_id"], points=2, unit_id=unit, by=member)

    async def statements() -> int:
        seen = []

        def count(conn, cursor, statement, parameters, context, executemany):
            seen.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", count)
        try:
            await _detail(client, local, meeting["id"])
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", count)
        return len(seen)

    await add(0, 3)
    few = await statements()
    await add(3, 30)
    detail = await _detail(client, local, meeting["id"])
    assert len(detail["unit_points"]) == 30 and len(detail["attendees"]) == 31
    assert await statements() == few
