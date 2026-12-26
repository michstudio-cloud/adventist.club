"""Migration 038: the ministry of a membership and the intent to join a club left at sign-up."""

import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import ClubMembership, SignupJoinIntent
from tests.conftest import SessionLocal, fetch_one, module_factory, requires_db

pytestmark = requires_db

factory = module_factory("mministry")

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "038_membership_ministry.sql"
POSTS = ("COUNSELOR", "INSTRUCTOR", "CLUB_SECRETARY", "OTHER")

INSERT_MEMBERSHIP = (
    "INSERT INTO club_memberships (id, user_id, club_id, role, status, source)"
    " VALUES (:id, :user, :club, 'STUDENT', 'ACTIVE', 'BACKFILL')"
)
INSERT_INTENT = (
    "INSERT INTO signup_join_intents (user_id, club_id, requested_post)"
    " VALUES (:user, :club, :post)"
)


def _statements(sql: str) -> list[str]:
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


async def new_person_and_club(factory, label: str) -> tuple[str, str]:
    club = await factory.org(label, "club")
    person = await factory.user(label)
    return person["id"], club["id"]


async def intents_of(user_id: str) -> int:
    row = await fetch_one(
        "SELECT count(*) AS total FROM signup_join_intents WHERE user_id = :user", user=user_id
    )
    return row["total"]


async def test_the_migration_is_idempotent():
    for _ in range(2):
        async with SessionLocal() as db:
            for statement in _statements(MIGRATION.read_text()):
                await db.execute(text(statement))
            await db.commit()


async def test_the_new_columns_are_nullable(factory):
    user, club = await new_person_and_club(factory, "nullable")
    membership_id = uuid.uuid4()
    await run(INSERT_MEMBERSHIP, id=membership_id, user=user, club=club)

    async with SessionLocal() as db:
        membership = await db.get(ClubMembership, membership_id)
    assert (membership.ministry_id, membership.requested_post) == (None, None)


async def test_the_post_is_a_closed_list(factory):
    user, club = await new_person_and_club(factory, "post")
    membership_id = uuid.uuid4()
    await run(INSERT_MEMBERSHIP, id=membership_id, user=user, club=club)
    update = "UPDATE club_memberships SET requested_post = :post WHERE id = :id"

    await rejected(
        "club_memberships_requested_post_ck", update, id=membership_id, post="CLUB_DIRECTOR"
    )
    await rejected(
        "signup_join_intents_requested_post_ck",
        INSERT_INTENT,
        user=user,
        club=club,
        post="CLUB_DIRECTOR",
    )

    await run(INSERT_INTENT, user=user, club=club, post=None)
    for post in POSTS:
        await run(update, id=membership_id, post=post)
        await run(
            "UPDATE signup_join_intents SET requested_post = :post WHERE user_id = :user",
            user=user,
            post=post,
        )


async def test_one_intent_per_person_and_it_leaves_with_them(factory):
    user, club = await new_person_and_club(factory, "leaves")
    await run(INSERT_INTENT, user=user, club=club, post=None)
    async with SessionLocal() as db:
        intent = await db.get(SignupJoinIntent, uuid.UUID(user))
    assert str(intent.club_id) == club
    assert intent.created_at is not None

    await rejected("signup_join_intents_pkey", INSERT_INTENT, user=user, club=club, post=None)

    await run("DELETE FROM users WHERE id = :user", user=user)
    assert await intents_of(user) == 0

    other = (await factory.user("stays"))["id"]
    await run(INSERT_INTENT, user=other, club=club, post=None)
    await run("DELETE FROM organizations WHERE id = :club", club=club)
    assert await intents_of(other) == 0
