"""The meeting sheet through the API: each club's settings for it, the «late» status, the
previous save and the save that merges member by member.

The pure rules are in `test_meeting_sheet_rules.py`. The world is one club with its staff, two
students in different units, a minor with a guardian, and people of another club. A test that
changes the sheet settings of a club asks for `default_sheet`: the others count on the defaults.
"""
import asyncio
import json
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import event, text

from app.config import settings
from app.db import SessionLocal, engine
from app.services import portfolio_links, xp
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


async def _use_the_sheet(client, world) -> None:
    """The club saves one sheet with points: from then on it covers its manual categories."""
    meeting = (await _meeting(client, world, held_on=TODAY)).json()
    await _saved(client, world, meeting["id"], "director", _entry(world, "secretary", "PRESENT"))


async def _get_settings(client, world, actor: str):
    return await client.get(_url(world, "/sheet-settings"), headers=world[actor]["headers"])


async def _put_settings(client, world, actor: str, body: dict):
    return await client.put(
        _url(world, "/sheet-settings"), json=body, headers=world[actor]["headers"]
    )


async def test_settings_default_and_reading_matrix(client, world):
    await _use_the_sheet(client, world)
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


async def test_the_old_app_can_resave_a_list_with_a_member_who_left(client, world):
    # The previous app reads the detail before each save and sends back all it returned.
    meeting = (await _meeting(client, world)).json()
    saved = await _attendance(
        client, world, meeting["id"], "director", {"student": "PRESENT", "mate": "LATE"}
    )
    assert saved.status_code == 200, saved.text
    stayed, gone = world["student"]["membership_id"], world["mate"]["membership_id"]
    before, stamps = await _rows(meeting["id"]), await _stamps(meeting["id"])
    status = "UPDATE club_memberships SET status = :status WHERE id = :id"
    await _exec(status, status="ENDED", id=uuid.UUID(gone))
    try:
        attendees = _attendees(await _detail(client, world, meeting["id"]))
        sent = {key: row["status"] for key, row in attendees.items() if row["status"]}
        assert sent == {stayed: "PRESENT", gone: "LATE"}

        async def resave(statuses: dict[str, str]):
            entries = [{"membership_id": key, "status": value} for key, value in statuses.items()]
            return await client.put(
                _url(world, f"/meetings/{meeting['id']}/attendance"), json={"entries": entries},
                headers=world["director"]["headers"],
            )

        again = await resave({**sent, stayed: "ABSENT"})
        assert again.status_code == 200, again.text
        rows = await _rows(meeting["id"])
        assert rows[stayed]["status"] == "ABSENT"
        assert rows[gone] == before[gone]
        assert (await _stamps(meeting["id"]))[gone] == stamps[gone]
        about = [row for row in await _audits(meeting["id"]) if row["membership_id"] == gone]
        assert len(about) == 1

        changed = await resave({stayed: "ABSENT", gone: "PRESENT"})
        assert changed.status_code == 400, changed.text
        assert changed.json()["detail"] == "Sólo se pasa lista de miembros activos del club"
        assert await _rows(meeting["id"]) == rows

        # Without a row there is nothing to leave as it is.
        other = (await _meeting(client, world)).json()
        fresh = await _attendance(client, world, other["id"], "director", {"mate": "LATE"})
        assert fresh.status_code == 400, fresh.text
    finally:
        await _exec(status, status="ACTIVE", id=uuid.UUID(gone))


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


async def test_editable_does_not_depend_on_the_date(client, world):
    # The web app keeps copies of the coming meetings to pass the roll without signal: only the
    # save refuses an early meeting, as a whole.
    own = world["director"]["membership_id"]
    seen = {}
    for days in (0, 1, 2):
        meeting = (await _meeting(client, world, held_on=TODAY + timedelta(days=days))).json()
        rows = _attendees(await _detail(client, world, meeting["id"]))
        seen[days] = {key: row["editable"] for key, row in rows.items()}
    assert seen[0].pop(own) is False
    assert seen[0] and all(seen[0].values())
    for days in (1, 2):
        assert seen[days].pop(own) is False, days
        assert seen[days] == seen[0], days

    entry = _entry(world, "student", "PRESENT")
    early = await _sheet(client, world, meeting["id"], "director", [entry])
    assert early.status_code == 422, early.text
    assert early.json()["detail"] == "No se pasa lista de una reunión futura"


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


# ----------------------------------------------------------------------------
# Saving the sheet (`PUT /meetings/{id}/sheet`)
# ----------------------------------------------------------------------------
# A week of its own per test: the weekly cap adds up a member's meetings. These are too old to
# give points (`xp.AWARD_MAX_DAYS_BACK`): a test that looks at them asks for `_scoring_week`.
_own_weeks = iter(range(20, 1_000))
# All there are inside the window, after the last week, where `_meeting` puts its own by default.
# When they run out, a new test can use a member of its own (`_newcomer`) on any recent date.
_scoring_weeks = iter(range(2, 13))


def _own_week() -> date:
    return TODAY - timedelta(weeks=next(_own_weeks))


def _scoring_week() -> date:
    return TODAY - timedelta(weeks=next(_scoring_weeks))


def _entry(world, label: str, status: str, *marks: str, **extra) -> dict:
    """`extra`: `base`, only when the client sends one."""
    return {"membership_id": world[label]["membership_id"], "status": status,
            "marks": list(marks), **extra}


async def _saved(client, world, meeting_id: str, actor: str, *entries: dict) -> dict:
    """A save in which every entry is accepted."""
    saved = await _sheet(client, world, meeting_id, actor, list(entries))
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["conflicts"], body["rejected"]) == ([], [])
    return body


async def _stamps(meeting_id: str) -> dict[str, tuple]:
    """Who recorded each row and when, by membership id."""
    rows = await fetch_all(
        "SELECT membership_id, recorded_by_id, recorded_at FROM club_attendance"
        " WHERE meeting_id = :m", m=uuid.UUID(meeting_id),
    )
    return {str(row["membership_id"]): (str(row["recorded_by_id"]), row["recorded_at"])
            for row in rows}


async def _audits(meeting_id: str) -> list[dict]:
    rows = await fetch_all(
        "SELECT metadata_json FROM audit_log WHERE action = 'ATTENDANCE_RECORD'"
        " AND entity_id = :id ORDER BY created_at", id=meeting_id,
    )
    return [row["metadata_json"] for row in rows]


async def _logs(meeting_id: str) -> int:
    row = await fetch_one(
        "SELECT count(*) AS n FROM activity_logs WHERE meeting_id = :m", m=uuid.UUID(meeting_id)
    )
    return row["n"]


def _scores(row: dict) -> tuple:
    return row["marks"], row["points"], row["conduct_points"]


async def _name(user: dict) -> str:
    row = await fetch_one("SELECT name FROM users WHERE id = :id", id=uuid.UUID(user["id"]))
    return row["name"]


async def test_saving_writes_only_who_is_sent(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    await _saved(client, world, meeting["id"], "director",
                 _entry(world, "student", "PRESENT"), _entry(world, "mate", "LATE", "biblia"))
    before, stamps = await _rows(meeting["id"]), await _stamps(meeting["id"])

    await _saved(client, world, meeting["id"], "secretary", _entry(world, "student", "ABSENT"))
    after = await _rows(meeting["id"])
    mate = world["mate"]["membership_id"]
    assert after[mate] == before[mate]
    assert (await _stamps(meeting["id"]))[mate] == stamps[mate]
    assert after[world["student"]["membership_id"]]["status"] == "ABSENT"


async def test_first_save_freezes_the_settings(client, world, default_sheet):
    held_on = _scoring_week()
    meeting = (await _meeting(client, world, held_on=held_on)).json()
    member = world["student"]["membership_id"]
    first = await _saved(client, world, meeting["id"], "director",
                         _entry(world, "student", "PRESENT", base=None))
    assert first["sheet"]["frozen"] is True
    assert _attendees(first)[member]["points"] == 2
    stored = await fetch_one(
        "SELECT sheet FROM club_meetings WHERE id = :id", id=uuid.UUID(meeting["id"])
    )
    assert stored["sheet"] == freeze(default_settings(False))

    changed = await _put_settings(client, world, "director", _body(punctuality=5))
    assert changed.status_code == 200, changed.text
    again = await _saved(client, world, meeting["id"], "director",
                         _entry(world, "student", "PRESENT"))
    assert again["sheet"]["punctuality_points"] == 2
    assert _attendees(again)[member]["points"] == 2
    # Not even when the row is written again.
    for status, points in (("LATE", 0), ("PRESENT", 2)):
        again = await _saved(client, world, meeting["id"], "director",
                             _entry(world, "student", status))
        assert _attendees(again)[member]["points"] == points

    other = (await _meeting(client, world, held_on=held_on)).json()
    fresh = await _saved(client, world, other["id"], "director",
                         _entry(world, "student", "PRESENT"))
    assert _attendees(fresh)[member]["points"] == 5


async def test_points_come_from_the_frozen_sheet(client, world):
    meeting = (await _meeting(client, world, held_on=_scoring_week())).json()
    await _saved(
        client, world, meeting["id"], "director",
        _entry(world, "student", "PRESENT", "biblia", "uniforme"),
        _entry(world, "mate", "LATE", "uniforme"),
        _entry(world, "minor", "ABSENT", "uniforme", "cuota"),
    )
    rows = await _rows(meeting["id"])
    for label, unit, expected in (
        ("student", "u1", (["uniforme", "biblia"], 6, 4)),
        ("mate", "u2", (["uniforme"], 2, 2)),
        ("minor", "u1", (["cuota"], 0, 0)),
    ):
        row = rows[world[label]["membership_id"]]
        assert _scores(row) == expected, label
        assert str(row["unit_id"]) == world[unit], label


async def test_saving_twice_changes_nothing(client, world):
    meeting = (await _meeting(client, world, held_on=_scoring_week())).json()
    entries = [
        _entry(world, "student", "PRESENT", "uniforme", "biblia", base=None),
        # The uniform is dropped: asking for it again is still the same row.
        _entry(world, "mate", "ABSENT", "uniforme", "cuota", base=None),
    ]
    await _saved(client, world, meeting["id"], "director", *entries)
    rows, stamps = await _rows(meeting["id"]), await _stamps(meeting["id"])
    audits, logs = await _audits(meeting["id"]), await _logs(meeting["id"])
    assert (len(rows), len(audits), logs) == (2, 2, 1)

    for actor in ("director", "secretary"):
        await _saved(client, world, meeting["id"], actor, *entries)
        assert await _rows(meeting["id"]) == rows
        assert await _stamps(meeting["id"]) == stamps
        assert await _audits(meeting["id"]) == audits
        assert await _logs(meeting["id"]) == logs


async def test_a_stale_base_is_a_conflict_not_an_overwrite(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    member = world["student"]["membership_id"]
    await _saved(client, world, meeting["id"], "director", _entry(world, "student", "LATE"))
    stamps = await _stamps(meeting["id"])

    stale = await _sheet(client, world, meeting["id"], "counselor",
                         [_entry(world, "student", "PRESENT", base=None)])
    assert stale.status_code == 200, stale.text
    (conflict,) = stale.json()["conflicts"]
    assert stale.json()["rejected"] == []
    assert conflict["membership_id"] == member
    assert conflict["current"] == {"status": "LATE", "marks": []}
    assert conflict["recorded_by_name"] == await _name(world["director"])
    assert conflict["recorded_at"] is not None
    assert (await _rows(meeting["id"]))[member]["status"] == "LATE"
    assert await _stamps(meeting["id"]) == stamps

    await _saved(client, world, meeting["id"], "counselor",
                 _entry(world, "student", "PRESENT", base=conflict["current"]))
    assert (await _rows(meeting["id"]))[member]["status"] == "PRESENT"


async def test_a_row_that_is_gone_is_a_conflict_without_current(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    base = {"status": "PRESENT", "marks": []}
    saved = await _sheet(client, world, meeting["id"], "director",
                         [_entry(world, "student", "LATE", base=base)])
    assert saved.status_code == 200, saved.text
    assert saved.json()["conflicts"] == [{
        "membership_id": world["student"]["membership_id"], "current": None,
        "recorded_by_name": None, "recorded_at": None,
    }]
    assert await _rows(meeting["id"]) == {}


async def test_two_saves_at_once_do_not_overwrite_each_other(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    # Frozen beforehand: the first save writes the meeting, which would serialize them anyway.
    await _saved(client, world, meeting["id"], "director", _entry(world, "mate", "PRESENT"))
    member = world["student"]["membership_id"]
    ids = {"m": uuid.UUID(meeting["id"]), "member": uuid.UUID(member)}
    # Another save, halfway: it holds the meeting and its row is not committed yet.
    async with SessionLocal() as other:
        await other.execute(text("SELECT 1 FROM club_meetings WHERE id = :m FOR UPDATE"), ids)
        await other.execute(
            text("INSERT INTO club_attendance (meeting_id, membership_id, status)"
                 " VALUES (:m, :member, 'LATE')"), ids,
        )
        second = asyncio.create_task(_sheet(
            client, world, meeting["id"], "counselor",
            [_entry(world, "student", "PRESENT", base=None)],
        ))
        await asyncio.sleep(0.5)
        assert not second.done()
        await other.commit()
    saved = await second
    assert saved.status_code == 200, saved.text
    (conflict,) = saved.json()["conflicts"]
    assert conflict["current"] == {"status": "LATE", "marks": []}
    assert (await _rows(meeting["id"]))[member]["status"] == "LATE"


async def test_an_entry_without_base_applies(client, world):
    meeting = (await _meeting(client, world, held_on=_scoring_week())).json()
    await _saved(client, world, meeting["id"], "director", _entry(world, "student", "LATE"))
    await _saved(client, world, meeting["id"], "counselor",
                 _entry(world, "student", "PRESENT", "uniforme"))
    row = (await _rows(meeting["id"]))[world["student"]["membership_id"]]
    assert (row["status"], *_scores(row)) == ("PRESENT", ["uniforme"], 4, 4)


async def test_bad_entries_are_refused_one_by_one(client, world, factory):
    gone = await factory.user("gone", "STUDENT", world["club"]["id"])
    await _membership(gone, world["club"], unit_id=world["u1"], status="ENDED")
    people = {**world, "gone": gone}
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    saved = await _sheet(client, world, meeting["id"], "counselor", [
        _entry(people, "student", "PRESENT", "uniforme"),
        _entry(people, "mate", "PRESENT"),
        _entry(people, "counselor", "PRESENT"),
        _entry(people, "gone", "PRESENT"),
        _entry(people, "outsider", "PRESENT"),
        _entry(people, "minor", "PRESENT", "inventada"),
    ])
    assert saved.status_code == 200, saved.text
    assert saved.json()["conflicts"] == []
    assert saved.json()["rejected"] == [
        {"membership_id": people[label]["membership_id"], "reason": reason}
        for label, reason in (
            ("mate", "outside_unit"), ("counselor", "own_entry"), ("gone", "not_active"),
            ("outsider", "not_found"), ("minor", "unknown_mark"),
        )
    ]
    assert set(await _rows(meeting["id"])) == {world["student"]["membership_id"]}


async def test_a_minor_without_letter_is_refused_alone(client, world, enforced):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    saved = await _sheet(client, world, meeting["id"], "counselor", [
        _entry(world, "minor", "PRESENT"), _entry(world, "student", "PRESENT"),
    ])
    assert saved.status_code == 200, saved.text
    assert saved.json()["rejected"] == [
        {"membership_id": world["minor"]["membership_id"], "reason": "minor_without_letter"}
    ]
    assert set(await _rows(meeting["id"])) == {world["student"]["membership_id"]}


async def test_whole_request_failures(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    entry = _entry(world, "student", "PRESENT")

    denied = await _sheet(client, world, meeting["id"], "instructor", [entry])
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"] == "No tienes permiso para pasar lista en este club"

    other = await client.post(
        f"{CLUBS}/{world['other_club']['id']}/meetings",
        json={"held_on": TODAY.isoformat()}, headers=world["director_b"]["headers"],
    )
    assert other.status_code == 201, other.text
    missing = await _sheet(client, world, other.json()["id"], "director", [entry])
    assert missing.status_code == 404, missing.text

    future = (await _meeting(client, world, held_on=TODAY + timedelta(days=2))).json()
    early = await _sheet(client, world, future["id"], "director", [entry])
    assert early.status_code == 422, early.text
    assert early.json()["detail"] == "No se pasa lista de una reunión futura"

    for entries in (
        [entry, _entry(world, "student", "LATE")],
        [_entry(world, "student", "PRESENT", "uniforme", "uniforme")],
        [_entry(world, "student", "PRESENT", *(f"m{i}" for i in range(7)))],
        [_entry(world, "student", "PRESENT", "m" * 41)],
        [_entry(world, "student", "PRESENT", base={"status": "LATE", "marks": ["m" * 41]})],
        [_entry(world, "student", "SLEEPING")],
        [{**entry, "points": 20}],
    ):
        invalid = await _sheet(client, world, meeting["id"], "director", entries)
        assert invalid.status_code == 422, (entries, invalid.text)

    for untouched in (meeting["id"], future["id"], other.json()["id"]):
        assert await _rows(untouched) == {}
        row = await fetch_one(
            "SELECT sheet IS NULL AS unfrozen FROM club_meetings WHERE id = :id",
            id=uuid.UUID(untouched),
        )
        assert row["unfrozen"] is True


async def test_freezing_recomputes_rows_saved_by_the_old_endpoint(client, world):
    meeting = (await _meeting(client, world, held_on=_scoring_week())).json()
    old = await _attendance(
        client, world, meeting["id"], "secretary", {"student": "PRESENT", "mate": "PRESENT"}
    )
    assert old.status_code == 200, old.text
    assert {row["points"] for row in (await _rows(meeting["id"])).values()} == {0}
    mate = world["mate"]["membership_id"]
    stamp = (await _stamps(meeting["id"]))[mate]

    await _saved(client, world, meeting["id"], "director",
                 _entry(world, "student", "PRESENT", "uniforme"))
    rows = await _rows(meeting["id"])
    assert _scores(rows[world["student"]["membership_id"]]) == (["uniforme"], 4, 4)
    assert _scores(rows[mate]) == ([], 2, 2)
    assert (await _stamps(meeting["id"]))[mate] == stamp
    assert stamp[0] == world["secretary"]["id"]
    about_mate = [row for row in await _audits(meeting["id"]) if row["membership_id"] == mate]
    assert len(about_mate) == 1

    # Those points moved for people who were not sent: the freeze itself leaves one row.
    query = ("SELECT entity_type, user_id, metadata_json FROM audit_log"
             " WHERE action = 'MEETING_SHEET_FREEZE' AND entity_id = :id")
    (freezing,) = await fetch_all(query, id=meeting["id"])
    assert freezing["entity_type"] == "CLUB_MEETING"
    assert str(freezing["user_id"]) == world["director"]["id"]
    assert freezing["metadata_json"] == {
        "club_id": world["club"]["id"], "held_on": meeting["held_on"], "points_enabled": True,
        "punctuality_points": 2, "marks": ["uniforme", "biblia", "cuota"], "rescored": 2,
    }
    await _saved(client, world, meeting["id"], "director", _entry(world, "student", "LATE"))
    assert len(await fetch_all(query, id=meeting["id"])) == 1


async def _twenty_per_meeting(client, world) -> None:
    body = _body(punctuality=10, uniforme={"points": 10}, biblia={"enabled": False})
    changed = await _put_settings(client, world, "director", body)
    assert changed.status_code == 200, changed.text


async def test_the_weekly_cap_holds_across_meetings(client, world, default_sheet):
    await _twenty_per_meeting(client, world)
    held_on, member = _scoring_week(), world["student"]["membership_id"]
    meetings, seen = [], []
    for _ in range(3):
        meeting = (await _meeting(client, world, held_on=held_on)).json()
        await _saved(client, world, meeting["id"], "director",
                     _entry(world, "student", "PRESENT", "uniforme"))
        row = (await _rows(meeting["id"]))[member]
        assert row["conduct_points"] <= row["points"]
        assert await _logs(meeting["id"]) == 1
        meetings.append(meeting["id"])
        seen.append(row["points"])
    assert seen == [20, 20, 10]

    # Its own points are not counted against a row that is written again.
    for status in ("LATE", "PRESENT"):
        await _saved(client, world, meetings[0], "director",
                     _entry(world, "student", status, "uniforme"))
    assert (await _rows(meetings[0]))[member]["points"] == 20


async def test_the_week_goes_from_monday_to_sunday(client, world, default_sheet):
    await _twenty_per_meeting(client, world)
    # The middle one of three: the weeks on both sides are this test's too.
    _, monday, _ = _scoring_week(), _scoring_week(), _scoring_week()
    monday -= timedelta(days=monday.weekday())
    points = []
    # Sunday before, then Monday, Wednesday and Sunday of one week, then the next Monday.
    for days in (-1, 0, 2, 6, 7):
        meeting = (await _meeting(client, world, held_on=monday + timedelta(days=days))).json()
        await _saved(client, world, meeting["id"], "director",
                     _entry(world, "mate", "PRESENT", "uniforme"))
        points.append((await _rows(meeting["id"]))[world["mate"]["membership_id"]]["points"])
    assert points == [20, 20, 20, 10, 20]


async def test_the_weekly_cap_holds_with_saves_at_once(client, world, default_sheet):
    await _twenty_per_meeting(client, world)
    held_on = _scoring_week()
    meetings = [(await _meeting(client, world, held_on=held_on)).json()["id"] for _ in range(4)]
    saves = await asyncio.gather(*(
        _sheet(client, world, meeting_id, "director",
               [_entry(world, "student", "PRESENT", "uniforme")])
        for meeting_id in meetings
    ))
    assert [saved.status_code for saved in saves] == [200] * 4
    points = [
        (await _rows(meeting_id))[world["student"]["membership_id"]]["points"]
        for meeting_id in meetings
    ]
    assert sorted(points) == [0, 10, 20, 20]


async def test_a_legacy_meeting_gives_no_sheet_points(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    await _freeze(meeting["id"], LEGACY_SHEET)
    saved = await _sheet(client, world, meeting["id"], "director", [
        _entry(world, "student", "PRESENT"), _entry(world, "mate", "PRESENT", "uniforme"),
    ])
    assert saved.status_code == 200, saved.text
    assert saved.json()["sheet"]["legacy"] is True
    assert saved.json()["rejected"] == [
        {"membership_id": world["mate"]["membership_id"], "reason": "unknown_mark"}
    ]
    rows = await _rows(meeting["id"])
    assert set(rows) == {world["student"]["membership_id"]}
    assert _scores(rows[world["student"]["membership_id"]]) == ([], 0, 0)


async def test_an_old_meeting_gives_no_sheet_points(client, factory, world):
    member = await _newcomer(factory, world, "old-meeting")
    member_id = member["membership_id"]
    entry = _entry({"m": member}, "m", "PRESENT", "uniforme")

    async def before_and_after(days_back: int) -> tuple[dict, dict]:
        held_on = TODAY - timedelta(days=days_back)
        meeting = (await _meeting(client, world, held_on=held_on)).json()
        before = await _detail(client, world, meeting["id"])
        assert before["sheet"]["frozen"] is False
        after = await _saved(client, world, meeting["id"], "director", entry)
        # The preview is what the save stores.
        assert after["sheet"] == {**before["sheet"], "frozen": True}
        return after, (await _rows(meeting["id"]))[member_id]

    detail, row = await before_and_after(91)
    assert detail["sheet"]["points_enabled"] is False
    assert detail["sheet"]["marks"] == MEETING_MARKS and detail["sheet"]["legacy"] is False
    assert detail["unit_points"] == []
    assert _attendees(detail)[member_id]["points"] == 0
    assert _scores(row) == (["uniforme"], 0, 0)

    # The last day of the window of the manual awards still gives points.
    detail, row = await before_and_after(90)
    assert detail["sheet"]["points_enabled"] is True
    assert [unit["points"] for unit in detail["unit_points"]] == [9]
    assert _scores(row) == (["uniforme"], 4, 4)


async def test_audit_carries_the_marks(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    await _saved(client, world, meeting["id"], "director",
                 _entry(world, "student", "PRESENT", "uniforme", "cuota"))
    await _saved(client, world, meeting["id"], "director",
                 _entry(world, "student", "ABSENT", "uniforme", "cuota"))
    keys = ("from", "to", "marks_from", "marks_to")
    assert [tuple(row[key] for key in keys) for row in await _audits(meeting["id"])] == [
        (None, "PRESENT", [], ["uniforme", "cuota"]),
        ("PRESENT", "ABSENT", ["uniforme", "cuota"], ["cuota"]),
    ]


async def test_saving_keeps_the_logs_in_step(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    await _saved(client, world, meeting["id"], "director",
                 _entry(world, "student", "PRESENT"), _entry(world, "mate", "LATE"))
    assert await _logs(meeting["id"]) == 2
    await _saved(client, world, meeting["id"], "director",
                 _entry(world, "student", "JUSTIFIED"), _entry(world, "mate", "JUSTIFIED"))
    assert await _logs(meeting["id"]) == 0


async def test_a_marks_only_change_does_not_touch_a_rejected_log(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    await _saved(client, world, meeting["id"], "director", _entry(world, "student", "PRESENT"))
    await _exec(
        "UPDATE activity_logs SET status = 'REJECTED', decided_by_id = :by,"
        " decision_note = 'No vino' WHERE meeting_id = :m",
        by=uuid.UUID(world["director"]["id"]), m=uuid.UUID(meeting["id"]),
    )
    query = "SELECT * FROM activity_logs WHERE meeting_id = :m"
    rejected = await fetch_all(query, m=uuid.UUID(meeting["id"]))
    assert [row["status"] for row in rejected] == ["REJECTED"]

    # Neither the marks nor going between the two ways of attending.
    for status in ("PRESENT", "LATE", "PRESENT"):
        saved = await _saved(client, world, meeting["id"], "counselor",
                             _entry(world, "student", status, "biblia"))
        row = _attendees(saved)[world["student"]["membership_id"]]
        assert (row["status"], row["marks"]) == (status, ["biblia"])
        assert await fetch_all(query, m=uuid.UUID(meeting["id"])) == rejected


async def test_requirements_are_synced_only_when_attendance_flips(
    client, world, monkeypatch
):
    synced = []
    sync = portfolio_links.sync

    async def spy(db, actor, *, user_id, request=None):
        synced.append(str(user_id))
        return await sync(db, actor, user_id=user_id, request=request)

    monkeypatch.setattr(portfolio_links, "sync", spy)
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    student = world["student"]["id"]
    for status, marks, expected in (
        ("PRESENT", [], [student]),
        ("PRESENT", ["biblia"], []),  # other marks
        ("LATE", ["biblia"], []),  # the other way of attending
        ("ABSENT", [], [student]),
        ("JUSTIFIED", [], []),
    ):
        synced.clear()
        await _saved(client, world, meeting["id"], "director",
                     _entry(world, "student", status, *marks))
        assert synced == expected, (status, marks)

    # The previous save, also when it takes a row off the list.
    for entries, expected in (
        ({"student": "LATE"}, [student]), ({"student": "PRESENT"}, []),
        ({"mate": "ABSENT"}, [student]),
    ):
        synced.clear()
        saved = await _attendance(client, world, meeting["id"], "director", entries)
        assert saved.status_code == 200, saved.text
        assert synced == expected, entries


async def test_an_empty_save_does_not_freeze(client, world):
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    old = await _attendance(client, world, meeting["id"], "director", {"student": "PRESENT"})
    assert old.status_code == 200, old.text
    empty = await _saved(client, world, meeting["id"], "director")
    assert empty["sheet"]["frozen"] is False
    row = (await _rows(meeting["id"]))[world["student"]["membership_id"]]
    assert _scores(row) == ([], 0, 0)

    denied = await _sheet(client, world, meeting["id"], "instructor", [])
    assert denied.status_code == 403, denied.text
    future = (await _meeting(client, world, held_on=TODAY + timedelta(days=2))).json()
    early = await _sheet(client, world, future["id"], "director", [])
    assert early.status_code == 422, early.text


async def _full_week(client, world, held_on: date, membership_id: str) -> None:
    """Three other meetings of that week that already give the member the 50 points."""
    for points in (20, 20, 10):
        other = (await _meeting(client, world, held_on=held_on)).json()
        await _row(other["id"], membership_id, points=points)


async def test_freezing_respects_the_weekly_cap(client, world):
    held_on, member = _scoring_week(), world["mate"]["membership_id"]
    await _full_week(client, world, held_on, member)
    meeting = (await _meeting(client, world, held_on=held_on)).json()
    old = await _attendance(
        client, world, meeting["id"], "director", {"mate": "PRESENT", "minor": "PRESENT"}
    )
    assert old.status_code == 200, old.text
    await _saved(client, world, meeting["id"], "director", _entry(world, "student", "PRESENT"))
    rows = await _rows(meeting["id"])
    assert _scores(rows[member]) == ([], 0, 0)
    # The freeze did score the rest.
    assert _scores(rows[world["minor"]["membership_id"]]) == ([], 2, 2)


async def test_the_weekly_cap_is_of_the_person_not_the_membership(client, world, factory):
    back = await factory.user("back", "STUDENT", world["club"]["id"])
    held_on = TODAY
    left = await _membership(back, world["club"], unit_id=world["u1"], status="ENDED")
    await _full_week(client, world, held_on, left)
    await _membership(back, world["club"], unit_id=world["u1"])
    meeting = (await _meeting(client, world, held_on=held_on)).json()
    await _saved(client, world, meeting["id"], "director",
                 _entry({"back": back}, "back", "PRESENT", "uniforme"))
    row = (await _rows(meeting["id"]))[back["membership_id"]]
    assert _scores(row) == (["uniforme"], 0, 0)


# The previous save on a meeting whose sheet is frozen scores as the new one does.
async def test_the_old_save_respects_the_weekly_cap(client, world):
    held_on, member = _own_week(), world["student"]["membership_id"]
    await _full_week(client, world, held_on, member)
    meeting = (await _meeting(client, world, held_on=held_on)).json()
    await _freeze(meeting["id"], freeze(default_settings(False)))
    await _row(meeting["id"], member, marks=["uniforme", "biblia"], points=0)

    saved = await _attendance(client, world, meeting["id"], "director", {"student": "LATE"})
    assert saved.status_code == 200, saved.text
    row = (await _rows(meeting["id"]))[member]
    assert (row["status"], *_scores(row)) == ("LATE", ["uniforme", "biblia"], 0, 0)


async def test_the_old_save_on_a_frozen_sheet_gives_punctuality(client, world):
    member = world["student"]["membership_id"]
    meeting = (await _meeting(client, world, held_on=_own_week())).json()
    await _freeze(meeting["id"], freeze(default_settings(False)))
    await _row(meeting["id"], member, status="ABSENT")
    saved = await _attendance(client, world, meeting["id"], "director", {"student": "PRESENT"})
    assert saved.status_code == 200, saved.text
    assert _scores((await _rows(meeting["id"]))[member]) == ([], 2, 2)


# ----------------------------------------------------------------------------
# Where the points land: personal level, conduct bar, club score, manual awards
# ----------------------------------------------------------------------------
async def _newcomer(factory, world, label: str) -> dict:
    """A member of the world club nobody else has saved: their points are this test's alone."""
    member = await factory.user(label, "STUDENT", world["club"]["id"])
    await _membership(member, world["club"], unit_id=world["u1"])
    return member


async def _full_row(client, world, member: dict, held_on: date) -> str:
    """One meeting with `member` PRESENT + uniforme + biblia, saved through the API."""
    meeting = (await _meeting(client, world, held_on=held_on)).json()
    await _saved(client, world, meeting["id"], "director",
                 _entry({"m": member}, "m", "PRESENT", "uniforme", "biblia"))
    return meeting["id"]


async def _my_xp(client, member: dict) -> dict:
    read = await client.get("/api/v1/profiles/me/xp", headers=member["headers"])
    assert read.status_code == 200, read.text
    return read.json()


async def test_sheet_points_reach_the_personal_level(client, factory, world):
    member = await _newcomer(factory, world, "xp-level")
    before = await _my_xp(client, member)  # primes the cache
    assert before["by_source"]["attendance"] == 0

    meeting_id = await _full_row(client, world, member, TODAY)
    after = await _my_xp(client, member)
    assert after["by_source"]["attendance"] == 11
    assert after["xp"]["total"] == 11

    await _saved(client, world, meeting_id, "director",
                 _entry({"m": member}, "m", "PRESENT", "uniforme", "biblia"))
    assert (await _my_xp(client, member))["by_source"]["attendance"] == 11
    # The profile computes the same total on its own when nothing is cached.
    xp.invalidate(uuid.UUID(member["id"]))
    profile = await client.get("/api/v1/profiles/me", headers=member["headers"])
    assert profile.json()["xp"]["total"] == 11

    await _saved(client, world, meeting_id, "director",
                 _entry({"m": member}, "m", "PRESENT", "uniforme"))
    assert (await _my_xp(client, member))["by_source"]["attendance"] == 9


async def test_sheet_conduct_feeds_the_bar(client, factory, world):
    member = await _newcomer(factory, world, "xp-conduct")
    assert (await _my_xp(client, member))["conduct"]["score"] == 70

    async def bars() -> tuple[int, int, int]:
        mine = (await _my_xp(client, member))["conduct"]["score"]
        profile = await client.get("/api/v1/profiles/me", headers=member["headers"])
        roster = await client.get(_url(world, "/xp"), headers=world["director"]["headers"])
        assert roster.status_code == 200, roster.text
        listed = {row["user_id"]: row["conduct"] for row in roster.json()["members"]}
        return mine, profile.json()["conduct"]["score"], listed[member["id"]]

    await _full_row(client, world, member, TODAY)
    assert await bars() == (74, 74, 74)

    await _full_row(client, world, member, TODAY - timedelta(weeks=10))
    assert await bars() == (74, 74, 74)
    # Outside the bar's window, but it still counts for the level.
    assert (await _my_xp(client, member))["by_source"]["attendance"] == 22


async def test_the_club_score_adds_sheet_points(client, factory, world):
    member = await _newcomer(factory, world, "xp-score")

    async def score() -> tuple[int, dict, dict]:
        read = await client.get(
            _url(world, f"/score?season={TODAY.year}"), headers=world["director"]["headers"]
        )
        assert read.status_code == 200, read.text
        body = read.json()
        return (
            body["by_source"]["attendance"],
            {row["unit_id"]: row["total"] for row in body["units"]},
            {row["month"]: row["total"] for row in body["months"]},
        )

    attendance, units, months = await score()
    await _full_row(client, world, member, TODAY)
    now_attendance, now_units, now_months = await score()
    month = f"{TODAY.year:04d}-{TODAY.month:02d}"
    assert now_attendance - attendance == 11
    assert now_units[world["u1"]] - units.get(world["u1"], 0) == 11
    assert now_months[month] - months.get(month, 0) == 11

    # By the unit the person is in TODAY, like the other sources.
    await _exec(
        "UPDATE club_memberships SET unit_id = :u WHERE id = :id",
        u=uuid.UUID(world["u2"]), id=uuid.UUID(member["membership_id"]),
    )
    _, moved, _ = await score()
    assert now_units[world["u1"]] - moved.get(world["u1"], 0) == 11
    assert moved[world["u2"]] - now_units.get(world["u2"], 0) == 11


async def _award(client, world, member: dict, category: str, points: int = 2):
    """-> (status code, error detail) of a manual award given by the director."""
    response = await client.post(
        _url(world, f"/members/{member['membership_id']}/xp"),
        json={"category": category, "points": points}, headers=world["director"]["headers"],
    )
    detail = response.json().get("detail") if response.status_code != 201 else None
    return response.status_code, detail


async def test_manual_awards_are_not_refused_before_the_club_uses_the_sheet(client, factory):
    # A club of its own: in the world's one other tests have already saved sheets.
    club = await factory.org("club-new", "club", await factory.org("assoc-new", "association"))
    director = await factory.user("new-director", "CLUB_DIRECTOR", club["id"])
    member = await factory.user("new-member", "STUDENT", club["id"])
    await _membership(director, club, role="CLUB_DIRECTOR")
    await _membership(member, club)
    local = {"club": club, "director": director, "member": member}

    async def covered() -> list[str]:
        read = await _get_settings(client, local, "director")
        assert read.status_code == 200, read.text
        return read.json()["covered_categories"]

    assert await covered() == []
    assert await _award(client, local, member, "puntualidad") == (201, None)

    # Neither a meeting from before the sheet nor one without points is using it.
    for sheet in (LEGACY_SHEET, freeze({**default_settings(False), "points_enabled": False})):
        await _freeze((await _meeting(client, local)).json()["id"], sheet)
    # Nor is a list of the previous app, which freezes nothing.
    meeting = (await _meeting(client, local)).json()
    old = await _attendance(client, local, meeting["id"], "director", {"member": "PRESENT"})
    assert old.status_code == 200, old.text
    assert await covered() == []
    assert await _award(client, local, member, "puntualidad") == (201, None)
    assert await _award(client, local, member, "uniforme") == (201, None)

    await _saved(client, local, meeting["id"], "director", _entry(local, "member", "PRESENT"))
    assert await covered() == ["puntualidad", "uniforme"]
    for category in ("puntualidad", "uniforme"):
        assert await _award(client, local, member, category) == (409, "category_on_sheet")
    assert await _award(client, local, member, "puntualidad", -2) == (201, None)
    changed = await _put_settings(client, local, "director", _body(punctuality=0))
    assert changed.status_code == 200, changed.text
    assert changed.json()["covered_categories"] == ["uniforme"]


async def test_manual_awards_covered_by_the_sheet_are_refused(
    client, factory, world, default_sheet
):
    await _use_the_sheet(client, world)
    member = await _newcomer(factory, world, "xp-manual")

    async def award(category: str, points: int = 2) -> tuple[int, str | None]:
        return await _award(client, world, member, category, points)

    async def configure(body: dict) -> None:
        changed = await _put_settings(client, world, "director", body)
        assert changed.status_code == 200, changed.text

    refused, accepted = (409, "category_on_sheet"), (201, None)
    assert await award("puntualidad") == refused
    assert await award("puntualidad", -2) == accepted
    assert await award("uniforme") == refused
    assert await award("uniforme", -2) == accepted
    assert await award("conducta") == accepted

    await configure(_body(uniforme={"enabled": False}))
    assert await award("uniforme") == accepted
    assert await award("puntualidad") == refused

    await configure(_body(punctuality=0))
    assert await award("puntualidad") == accepted
    assert await award("uniforme") == refused

    await configure({**_body(), "points_enabled": False})
    assert await award("puntualidad") == accepted
    assert await award("uniforme") == accepted
