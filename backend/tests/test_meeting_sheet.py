"""The meeting sheet through the API: each club's settings for it.

The pure rules are in `test_meeting_sheet_rules.py`. The world is one club with its staff, two
students in different units, a minor with a guardian, and people of another club. A test that
changes the sheet settings of a club asks for `default_sheet`: the others count on the defaults.
"""
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text

from app.db import SessionLocal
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
