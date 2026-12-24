"""Migration 036: the meeting sheet columns and tables, and the rules the database enforces."""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import ClubMeeting
from tests.conftest import SessionLocal, fetch_one, module_factory, requires_db

pytestmark = requires_db

factory = module_factory("sheetschema")


async def run(sql: str, **params) -> None:
    """One statement in its own transaction."""
    async with SessionLocal() as db:
        await db.execute(text(sql), params)
        await db.commit()


async def rejected(constraint: str, sql: str, **params) -> None:
    """The statement must fail, and because of that constraint, not of something else."""
    with pytest.raises(IntegrityError, match=f'"{constraint}"'):
        await run(sql, **params)


@pytest_asyncio.fixture(scope="module")
async def world(factory):
    """A club with one unit, one member of it and one meeting."""
    club = (await factory.org("club", "club"))["id"]
    user = await factory.user("member", "STUDENT", club)
    unit, membership, meeting = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await run(
        "INSERT INTO club_units (id, club_id, name) VALUES (:id, :club, 'Unit 1')",
        id=unit,
        club=club,
    )
    await run(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, unit_id)"
        " VALUES (:id, :user, :club, 'STUDENT', 'ACTIVE', 'ADMIN', :unit)",
        id=membership,
        user=user["id"],
        club=club,
        unit=unit,
    )
    await run(
        "INSERT INTO club_meetings (id, club_id, held_on, kind)"
        " VALUES (:id, :club, CURRENT_DATE, 'REUNION')",
        id=meeting,
        club=club,
    )
    return {"club": club, "unit": unit, "membership": membership, "meeting": meeting}


ATTEND = (
    "INSERT INTO club_attendance (meeting_id, membership_id, status)"
    " VALUES (:meeting, :membership, :status)"
)


@pytest_asyncio.fixture
async def clean_attendance(world):
    yield
    await run("DELETE FROM club_attendance WHERE meeting_id = :m", m=world["meeting"])


def entry(world, status: str = "PRESENT") -> dict:
    return {"meeting": world["meeting"], "membership": world["membership"], "status": status}


async def test_attendance_accepts_late_and_refuses_unknown(world, clean_attendance):
    await rejected("club_attendance_status_check", ATTEND, **entry(world, "MAYBE"))
    await run(ATTEND, **entry(world, "LATE"))


async def test_new_columns_and_defaults(world, clean_attendance):
    await run(ATTEND, **entry(world))
    row = await fetch_one(
        "SELECT marks, points, conduct_points, unit_id FROM club_attendance"
        " WHERE meeting_id = :m",
        m=world["meeting"],
    )
    assert dict(row) == {"marks": [], "points": 0, "conduct_points": 0, "unit_id": None}
    meeting = await fetch_one(
        "SELECT sheet, programme FROM club_meetings WHERE id = :m", m=world["meeting"]
    )
    assert dict(meeting) == {"sheet": None, "programme": []}


async def test_sheet_cleared_through_the_orm_is_sql_null(world):
    """None means "not frozen yet", and SQL asks for it with `sheet IS NULL`."""

    async def save(sheet: dict | None) -> bool:
        async with SessionLocal() as db:
            meeting = await db.get(ClubMeeting, world["meeting"])
            meeting.sheet = sheet
            await db.commit()
        row = await fetch_one(
            "SELECT sheet IS NULL AS empty FROM club_meetings WHERE id = :m", m=world["meeting"]
        )
        return row["empty"]

    assert await save({"v": 1}) is False
    assert await save(None) is True


async def test_points_are_bounded(world, clean_attendance):
    await run(ATTEND, **entry(world))
    update = "UPDATE club_attendance SET {} WHERE meeting_id = :m"
    meeting = world["meeting"]
    await rejected("club_attendance_points_check", update.format("points = 21"), m=meeting)
    await rejected(
        "club_attendance_conduct_points_check",
        update.format("points = 2, conduct_points = 3"),
        m=meeting,
    )
    await run(update.format("points = 20, conduct_points = 20"), m=meeting)


async def test_new_tables_exist(world):
    row = await fetch_one(
        "SELECT to_regclass('public.club_sheet_settings')::text AS settings,"
        " to_regclass('public.club_meeting_unit_plans')::text AS plans"
    )
    assert (row["settings"], row["plans"]) == ("club_sheet_settings", "club_meeting_unit_plans")

    program = uuid.uuid4()
    slug = f"sheetschema-{program.hex}"
    await run(
        "INSERT INTO programs (id, ministry_id, kind, slug, name)"
        " SELECT :id, id, 'CLASS', :slug, :slug FROM ministries LIMIT 1",
        id=program,
        slug=slug,
    )
    plan = (
        "INSERT INTO club_meeting_unit_plans (meeting_id, unit_id, program_id)"
        " VALUES (:meeting, :unit, :program)"
    )
    params = {"meeting": world["meeting"], "unit": world["unit"], "program": program}
    try:
        await run(plan, **params)
        await rejected("club_meeting_unit_plans_pkey", plan, **params)
    finally:
        # The plan holds the program without cascade: both go before the factory cleanup.
        await run("DELETE FROM club_meeting_unit_plans WHERE program_id = :p", p=program)
        await run("DELETE FROM programs WHERE id = :p", p=program)
