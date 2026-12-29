"""Migration 040: the ministry on units, meetings and invitations, and the rules that go with it."""

import uuid
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import ClubInvitation, ClubMeeting, ClubUnit
from tests.conftest import SessionLocal, fetch_one, module_factory, requires_db
from tests.reach_helpers import TWO, staff

pytestmark = requires_db

factory = module_factory("reachschema")

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "040_ministry_reach.sql"

HELD_ON = date(2026, 3, 7)

INSERT_INVITATION = (
    "INSERT INTO club_invitations (id, club_id, role, token_hash, expires_at, ministry_id, post)"
    " VALUES (:id, :club, :role, :token, now() + interval '1 day', :ministry, :post)"
)
INSERT_UNIT = (
    "INSERT INTO club_units (club_id, name, ministry_id) VALUES (:club, :name, :ministry)"
)
INSERT_MEETING = (
    "INSERT INTO club_meetings (club_id, held_on, kind, title, ministry_id)"
    " VALUES (:club, :held_on, 'REUNION', :title, :ministry)"
)
INSERT_OFFICER = (
    "INSERT INTO club_officers (club_id, membership_id, title)"
    " VALUES (:club, :membership, :title)"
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


async def new_club(factory, label: str) -> str:
    return (await factory.org(label, "club"))["id"]


async def two_ministries() -> list[uuid.UUID]:
    rows = [await fetch_one("SELECT id FROM ministries WHERE slug = :slug", slug=s) for s in TWO]
    return [row["id"] for row in rows]


def invitation(
    club: str, role: str, ministry: uuid.UUID | None = None, post: str | None = None
) -> dict:
    return {
        "id": uuid.uuid4(),
        "club": club,
        "role": role,
        "token": uuid.uuid4().hex + uuid.uuid4().hex,
        "ministry": ministry,
        "post": post,
    }


async def test_the_migration_is_idempotent():
    for _ in range(2):
        async with SessionLocal() as db:
            for statement in _statements(MIGRATION.read_text()):
                await db.execute(text(statement))
            await db.commit()


async def test_existing_rows_have_no_ministry(factory):
    club = await new_club(factory, "old-rows")
    invitation_id, unit_id, meeting_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await run(
        "INSERT INTO club_invitations (id, club_id, role, token_hash, expires_at)"
        " VALUES (:id, :club, 'STUDENT', :token, now() + interval '1 day')",
        id=invitation_id,
        club=club,
        token=uuid.uuid4().hex + uuid.uuid4().hex,
    )
    await run(
        "INSERT INTO club_units (id, club_id, name) VALUES (:id, :club, 'Halcones')",
        id=unit_id,
        club=club,
    )
    await run(
        "INSERT INTO club_meetings (id, club_id, held_on, kind)"
        " VALUES (:id, :club, :held_on, 'REUNION')",
        id=meeting_id,
        club=club,
        held_on=HELD_ON,
    )

    async with SessionLocal() as db:
        stored = await db.get(ClubInvitation, invitation_id)
        unit = await db.get(ClubUnit, unit_id)
        meeting = await db.get(ClubMeeting, meeting_id)
    assert (stored.ministry_id, stored.post) == (None, None)
    assert unit.ministry_id is None
    assert meeting.ministry_id is None


async def test_an_invitation_may_be_for_a_director(factory):
    club = await new_club(factory, "director-invitation")

    await run(INSERT_INVITATION, **invitation(club, "CLUB_DIRECTOR"))
    await rejected(
        "club_invitations_role_check", INSERT_INVITATION, **invitation(club, "MASTER_GC")
    )


async def test_a_post_is_only_for_a_director_without_ministry(factory):
    club = await new_club(factory, "post")
    ministry = (await two_ministries())[0]

    await rejected(
        "club_invitations_post_ck",
        INSERT_INVITATION,
        **invitation(club, "CLUB_DIRECTOR", post="OTRO"),
    )
    for wrong in (
        invitation(club, "STUDENT", post="DIRECTOR_JA"),
        invitation(club, "CLUB_DIRECTOR", ministry=ministry, post="DIRECTOR_JA"),
    ):
        await rejected("club_invitations_post_role_ck", INSERT_INVITATION, **wrong)
    await run(INSERT_INVITATION, **invitation(club, "CLUB_DIRECTOR", post="DIRECTOR_JA"))


async def test_unit_names_are_unique_per_ministry(factory):
    club = await new_club(factory, "unit-names")
    first, second = await two_ministries()

    for ministry in (first, second, None):
        await run(INSERT_UNIT, club=club, name="Halcones", ministry=ministry)
    for ministry in (first, None):
        await rejected(
            "club_units_active_name_key",
            INSERT_UNIT,
            club=club,
            name="HALCONES",
            ministry=ministry,
        )
    # An archived unit frees its name.
    await run("UPDATE club_units SET status = 'archived' WHERE club_id = :club", club=club)
    for ministry in (first, None):
        await run(INSERT_UNIT, club=club, name="Halcones", ministry=ministry)


async def test_meetings_are_unique_per_ministry(factory):
    club = await new_club(factory, "meetings")
    first, second = await two_ministries()

    for ministry in (first, second, None):
        await run(INSERT_MEETING, club=club, held_on=HELD_ON, title="Sábado", ministry=ministry)
    for ministry in (first, None):
        await rejected(
            "ux_club_meetings_identity",
            INSERT_MEETING,
            club=club,
            held_on=HELD_ON,
            title="SÁBADO",
            ministry=ministry,
        )


async def test_director_ja_is_a_title(factory):
    club = await factory.org("titles", "club")
    member = await staff(factory, "titles-director", club, "CLUB_DIRECTOR")
    officer = {"club": club["id"], "membership": member["membership_id"]}

    await run(INSERT_OFFICER, **officer, title="DIRECTOR_JA")
    await rejected("club_officers_title_check", INSERT_OFFICER, **officer, title="JEFE")
