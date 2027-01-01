"""Migration 042: the new columns of a meeting, its plan items, the calendar links, the copy of
the old plans, and the time zone of the club in its profile."""

import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import AgendaFeed, ClubMeeting, ClubMeetingPlanItem
from tests.agenda_helpers import agenda_world, call
from tests.conftest import SessionLocal, fetch_all, fetch_one, module_factory, requires_db
from tests.reach_helpers import staff, unit
from tests.test_club_classes import _program

pytestmark = requires_db

factory = module_factory("agendaschema")

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "042_agenda.sql"

HELD_ON = date(2026, 3, 7)
ZONE = "America/Matamoros"
NOT_MANAGER = "No tienes permiso para gestionar los miembros de este club"

# The published API inserts just these columns.
INSERT_MEETING = (
    "INSERT INTO club_meetings (id, club_id, held_on, kind, title)"
    " VALUES (:id, :club, :held_on, 'REUNION', :title)"
)
INSERT_ITEM = (
    "INSERT INTO club_meeting_plan_items"
    " (meeting_id, unit_id, kind, program_id, requirement_id, honor_id, note)"
    " VALUES (:meeting, :unit, :kind, :program, :requirement, :honor, :note)"
)
INSERT_OLD_PLAN = (
    "INSERT INTO club_meeting_unit_plans"
    " (meeting_id, unit_id, program_id, requirement_id, note, updated_at, updated_by)"
    " VALUES (:meeting, :unit, :program, :requirement, :note, now() - interval '3 days', :by)"
)
INSERT_FEED = (
    "INSERT INTO agenda_feeds (user_id, secret_hash, secret_enc) VALUES (:user, :hash, 'x')"
)


def _statements(sql: str) -> list[str]:
    """The file split on `;`, so no statement (nor a string literal in one) may hold one."""
    body = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    return [statement.strip() for statement in body.split(";") if statement.strip()]


async def run(sql: str, **params) -> None:
    """One statement in its own transaction."""
    async with SessionLocal() as db:
        await db.execute(text(sql), params)
        await db.commit()


async def rejected(constraint: str, sql: str, **params) -> None:
    """The statement must fail, and because of that constraint, not of something else."""
    with pytest.raises(IntegrityError, match=f'"{constraint}"'):
        await run(sql, **params)


async def new_meeting(club: dict, title: str) -> uuid.UUID:
    meeting = uuid.uuid4()
    await run(INSERT_MEETING, id=meeting, club=uuid.UUID(club["id"]), held_on=HELD_ON, title=title)
    return meeting


def item(meeting: uuid.UUID, kind: str, **columns) -> dict:
    empty = dict.fromkeys(("unit", "program", "requirement", "honor", "note"))
    return {"meeting": meeting, "kind": kind, **empty, **columns}


async def test_the_copy_runs_twice_without_doubling(factory):
    club = await factory.org("copy", "club")
    author = uuid.UUID((await factory.user("copy-author", "CLUB_DIRECTOR", club["id"]))["id"])
    program = await _program(factory, "copy-class")
    program_id, requirement = uuid.UUID(program["id"]), uuid.UUID(program["requirements"][0])
    first, second = [uuid.UUID(await unit(factory, f"copy-{n}", club)) for n in (1, 2)]
    meeting = await new_meeting(club, "Nudos")
    for unit_id in (first, second):
        await run(INSERT_OLD_PLAN, meeting=meeting, unit=unit_id, program=program_id,
                  requirement=requirement, note="Traer cuerda", by=author)
    await run(INSERT_ITEM, **item(meeting, "CLASS", unit=second, program=program_id, note="A mano"))
    by_hand = await fetch_one(
        "SELECT * FROM club_meeting_plan_items WHERE meeting_id = :m", m=meeting
    )

    for _ in range(2):
        async with SessionLocal() as db:
            for statement in _statements(MIGRATION.read_text()):
                await db.execute(text(statement))
            await db.commit()

    rows = await fetch_all(
        "SELECT * FROM club_meeting_plan_items WHERE meeting_id = :m", m=meeting
    )
    items = {row["unit_id"]: row for row in rows}
    assert len(rows) == 2 and set(items) == {first, second}
    assert items[second] == by_hand
    copied = items[first]
    old = await fetch_one(
        "SELECT * FROM club_meeting_unit_plans WHERE meeting_id = :m AND unit_id = :u",
        m=meeting, u=first,
    )
    assert (copied["kind"], copied["position"], copied["honor_id"]) == ("CLASS", 0, None)
    for column in ("program_id", "requirement_id", "note", "updated_by", "updated_at"):
        assert copied[column] == old[column] is not None, column
    # The mark is written once: its instant is the one of the first copy.
    marks = await fetch_all("SELECT * FROM audit_log WHERE action = 'MIGRATION_042'")
    assert [(m["entity_type"], m["entity_id"]) for m in marks] == [("SCHEMA", "042_agenda")]


async def test_the_first_copy_has_the_instant_of_the_mark(factory):
    """What the check queries after the deploy rely on."""
    club = await factory.org("first-copy", "club")
    author = uuid.UUID((await factory.user("first-author", "CLUB_DIRECTOR", club["id"]))["id"])
    program = await _program(factory, "first-class")
    units = [uuid.UUID(await unit(factory, f"first-{n}", club)) for n in (1, 2)]
    meeting = await new_meeting(club, "Primera copia")
    for unit_id in units:
        await run(INSERT_OLD_PLAN, meeting=meeting, unit=unit_id, program=uuid.UUID(program["id"]),
                  requirement=None, note=None, by=author)

    async with SessionLocal() as db:
        # As in a database without 042 yet; nothing of this stays.
        await db.execute(text("DELETE FROM audit_log WHERE action = 'MIGRATION_042'"))
        for statement in _statements(MIGRATION.read_text()):
            await db.execute(text(statement))
        marks = (await db.execute(
            text("SELECT created_at FROM audit_log WHERE action = 'MIGRATION_042'")
        )).scalars().all()
        copied = (await db.execute(
            text("SELECT created_at FROM club_meeting_plan_items WHERE meeting_id = :m"),
            {"m": meeting},
        )).scalars().all()
        await db.rollback()
    assert len(marks) == 1 and copied == marks * 2


async def test_old_rows_keep_working(factory):
    club = await factory.org("old-rows", "club")
    meeting_id = await new_meeting(club, "Como antes")

    async with SessionLocal() as db:
        meeting = await db.get(ClubMeeting, meeting_id)
    assert meeting.updated_at is not None
    for column in ("starts_at", "ends_at", "ends_on", "place", "bring", "cancelled_at",
                   "cancelled_by_id", "cancel_reason"):
        assert getattr(meeting, column) is None, column


async def test_the_rules_of_a_meeting(factory):
    club = await factory.org("rules", "club")
    meeting = await new_meeting(club, "Reglas")
    update = "UPDATE club_meetings SET {} WHERE id = :id"

    await rejected("club_meetings_hours_ck", update.format("ends_at = '18:00'"), id=meeting)
    for days in (-1, 0, 31):
        await rejected("club_meetings_ends_on_ck", update.format("ends_on = :day"),
                       id=meeting, day=HELD_ON + timedelta(days=days))
    await rejected(
        "club_meetings_cancel_ck", update.format("cancel_reason = 'Lluvia'"), id=meeting
    )
    await run(
        update.format("starts_at = '16:00', ends_at = '18:00', ends_on = :day,"
                      " cancelled_at = now(), cancel_reason = 'Lluvia'"),
        id=meeting, day=HELD_ON + timedelta(days=30),
    )


async def test_the_shape_of_an_item(factory):
    club = await factory.org("shape", "club")
    meeting = await new_meeting(club, "Plan")
    program_row = await _program(factory, "shape-class")
    program = uuid.UUID(program_row["id"])
    requirement = uuid.UUID(program_row["requirements"][0])
    honor = uuid.uuid4()
    await run(
        "INSERT INTO honors (id, name, slug, active, status)"
        " VALUES (:id, :name, :name, true, 'PUBLISHED')",
        id=honor, name=factory.name("shape-honor"),
    )

    for good in (
        item(meeting, "CLASS", program=program, requirement=requirement),
        item(meeting, "HONOR", honor=honor),
        item(meeting, "NOTE", note="Traer cuerda"),
    ):
        await run(INSERT_ITEM, **good)
    for wrong in (
        item(meeting, "CLASS", note="Sin clase"),
        item(meeting, "CLASS", program=program, honor=honor),
        item(meeting, "HONOR"),
        item(meeting, "HONOR", honor=honor, program=program),
        item(meeting, "HONOR", honor=honor, requirement=requirement),
        item(meeting, "NOTE"),
        item(meeting, "NOTE", note="Con clase", program=program),
    ):
        await rejected("club_meeting_plan_items_shape_ck", INSERT_ITEM, **wrong)
    await rejected(
        "club_meeting_plan_items_kind_ck", INSERT_ITEM, **item(meeting, "OTRO", note="Nada")
    )

    async with SessionLocal() as db:
        stored = (await db.execute(
            ClubMeetingPlanItem.__table__.select()
            .where(ClubMeetingPlanItem.meeting_id == meeting)
        )).all()
    assert {(row.kind, row.position, row.unit_id) for row in stored} == {
        ("CLASS", 0, None), ("HONOR", 0, None), ("NOTE", 0, None)
    }
    await run("DELETE FROM club_meetings WHERE id = :id", id=meeting)
    assert await fetch_all(
        "SELECT id FROM club_meeting_plan_items WHERE meeting_id = :m", m=meeting
    ) == []


async def test_one_feed_per_person(factory):
    one, two = [uuid.UUID((await factory.user(f"feed-{n}"))["id"]) for n in (1, 2)]
    secret_hash = uuid.uuid4().hex * 2
    await run(INSERT_FEED, user=one, hash=secret_hash)

    await rejected("agenda_feeds_pkey", INSERT_FEED, user=one, hash=uuid.uuid4().hex * 2)
    await rejected("agenda_feeds_secret_hash_key", INSERT_FEED, user=two, hash=secret_hash)

    async with SessionLocal() as db:
        feed = await db.get(AgendaFeed, one)
    assert (feed.secret_hash, feed.secret_enc) == (secret_hash, "x")
    assert feed.created_at is not None
    await run("DELETE FROM users WHERE id = :id", id=one)
    assert await fetch_all("SELECT 1 FROM agenda_feeds WHERE user_id = :u", u=one) == []


async def test_the_direction_of_the_club_sets_the_time_zone(client, factory):
    w = await agenda_world(factory, "zone", zone=None)
    w["secretary"] = await staff(factory, "zone-secretary", w["club"], "CLUB_SECRETARY")
    club_id = uuid.UUID(w["club"]["id"])

    async def patch(actor, body):
        return await call(client, w, actor, "PATCH", "/profile", body)

    async def shown(actor="a1"):
        response = await call(client, w, actor, "GET", "/profile")
        assert response.status_code == 200, response.text
        return response.json()["time_zone"]

    assert await shown() is None
    for actor, status, detail in (
        ("sec_a", 403, "club_wide_only"),
        ("dir_a", 403, "club_wide_only"),
        ("secretary", 403, "club_direction_only"),
        ("ins_a", 403, NOT_MANAGER),
        ("cou_a", 403, NOT_MANAGER),
        ("a1", 403, NOT_MANAGER),
    ):
        response = await patch(actor, {"time_zone": ZONE})
        assert (response.status_code, response.json()["detail"]) == (status, detail), actor
    for wrong in ("Mars/Olympus", None):
        assert (await patch("director", {"time_zone": wrong})).status_code == 422, wrong
    assert await shown() is None

    for actor, zone in (("director", ZONE), ("admin", "America/Mexico_City")):
        response = await patch(actor, {"time_zone": zone})
        assert response.status_code == 200, response.text
        assert response.json()["profile"]["time_zone"] == zone
        assert await shown() == zone

    # The secretary of the whole club still edits the rest, and the zone stays.
    response = await patch("secretary", {"meeting_day": "Sábado"})
    assert response.status_code == 200, response.text
    assert response.json()["profile"]["time_zone"] == "America/Mexico_City"
    row = await fetch_one(
        "SELECT time_zone, metadata_json FROM organizations WHERE id = :id", id=club_id
    )
    assert row["time_zone"] == "America/Mexico_City"
    assert row["metadata_json"]["profile"] == {"meeting_day": "Sábado"}
