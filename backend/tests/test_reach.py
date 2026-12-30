"""How far a person reaches inside a club: the whole club, or one ministry (`app/reach.py`)."""
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app import reach as reach_rules
from app.db import SessionLocal
from app.models import ClubMembership, Ministry, Organization, User
from tests.conftest import fetch_all, module_factory, requires_db
from tests.join_helpers import club_with, execute, verified
from tests.reach_helpers import TWO, staff

factory = module_factory("reach")

pytestmark = requires_db

STAFF_ROLES = ("CLUB_DIRECTOR", "CLUB_SECRETARY", "INSTRUCTOR", "COUNSELOR")


async def _ministry_ids() -> dict[str, uuid.UUID]:
    rows = await fetch_all("SELECT slug, id FROM ministries")
    return {row["slug"]: row["id"] for row in rows}


async def _actor_and_club(db, actor: dict, club: dict) -> tuple[User, Organization]:
    return (
        await db.get(User, uuid.UUID(actor["id"])),
        await db.get(Organization, uuid.UUID(club["id"])),
    )


async def _reach(actor: dict, club: dict) -> reach_rules.Reach:
    async with SessionLocal() as db:
        return await reach_rules.reach_of(db, *await _actor_and_club(db, actor, club))


async def test_master_and_the_administration_reach_the_club(factory):
    association = await factory.org("adm-assoc", "association")
    elsewhere = await factory.org("adm-other", "association")
    club = await club_with(factory, "adm-club", TWO, association)
    master = await factory.user("adm-master", "MASTER_GC")
    above = await factory.user("adm-above", "ADMIN_ASSOCIATION", association["id"])
    beside = await factory.user("adm-beside", "ADMIN_ASSOCIATION", elsewhere["id"])

    for actor in (master, above):
        reach = await _reach(actor, club)
        assert reach.club_id == uuid.UUID(club["id"])
        assert (reach.scope, reach.club_wide) == ("club", True)
        assert reach.administration is True
        assert reach.names_directions is True

    reach = await _reach(beside, club)
    assert reach.club_wide is True
    assert reach.administration is False
    assert reach.names_directions is False


async def test_staff_without_a_ministry_reach_the_club(factory):
    club = await club_with(factory, "whole-club", TWO)

    for role in STAFF_ROLES:
        person = await staff(factory, f"whole-{role.lower()}", club, role)
        reach = await _reach(person, club)

        assert (reach.scope, reach.ministry_id) == ("club", None), role
        assert reach.membership.id == uuid.UUID(person["membership_id"]), role
        assert reach.administration is False, role
        assert reach.club_direction is (role == "CLUB_DIRECTOR"), role
        assert reach.names_directions is (role == "CLUB_DIRECTOR"), role


async def test_staff_with_a_ministry_reach_only_it(factory):
    club = await club_with(factory, "narrow-club", TWO)
    ids = await _ministry_ids()

    for role in STAFF_ROLES:
        person = await staff(factory, f"narrow-{role.lower()}", club, role, "adventurers")
        reach = await _reach(person, club)

        assert (reach.scope, reach.club_wide) == ("ministry", False), role
        assert reach.ministry_id == ids["adventurers"], role
        assert reach.covers(ids["adventurers"]), role
        assert not reach.covers(ids["pathfinders"]), role
        assert not reach.covers(None), role
        assert reach.club_direction is False, role
        assert reach.names_directions is False, role


async def test_a_one_ministry_club_is_whole_for_everyone(factory):
    club = await club_with(factory, "one-club", ["pathfinders"])
    director = await staff(factory, "one-own", club, "CLUB_DIRECTOR", "pathfinders")

    reach = await _reach(director, club)

    assert reach.club_wide is True
    assert reach.covers(None)
    assert reach.club_direction is False
    assert reach.names_directions is False


async def test_adding_a_second_ministry_narrows_at_once(factory):
    club = await club_with(factory, "grow-club", ["pathfinders"])
    director = await staff(factory, "grow-own", club, "CLUB_DIRECTOR", "pathfinders")
    ids = await _ministry_ids()
    row = {"c": uuid.UUID(club["id"]), "m": ids["adventurers"]}

    async with SessionLocal() as db:
        actor, node = await _actor_and_club(db, director, club)
        assert (await reach_rules.reach_of(db, actor, node)).scope == "club"

        await execute(
            "INSERT INTO organization_ministries (organization_id, ministry_id, created_at)"
            " VALUES (:c, :m, now())",
            **row,
        )
        assert (await reach_rules.reach_of(db, actor, node)).scope == "ministry"

        await execute(
            "DELETE FROM organization_ministries"
            " WHERE organization_id = :c AND ministry_id = :m",
            **row,
        )
        assert (await reach_rules.reach_of(db, actor, node)).scope == "club"


async def test_a_ministry_the_club_dropped_reaches_nobody(factory):
    club = await club_with(factory, "drop-club", TWO)
    secretary = await staff(factory, "drop-sec", club, "CLUB_SECRETARY", "master-guides")
    ids = await _ministry_ids()

    reach = await _reach(secretary, club)

    assert reach.scope == "ministry"
    assert not reach.covers(ids["pathfinders"])
    assert not reach.covers(ids["adventurers"])


async def test_only_the_active_membership_of_this_club_counts(factory):
    club_a = await club_with(factory, "act-a", TWO)
    club_b = await club_with(factory, "act-b", TWO)
    elsewhere = await staff(factory, "act-elsewhere", club_a, "INSTRUCTOR", "adventurers")

    reach = await _reach(elsewhere, club_b)
    assert (reach.scope, reach.membership) == ("club", None)

    pending = await verified(
        factory, "act-pending", "INSTRUCTOR", organization_id=uuid.UUID(club_b["id"])
    )
    await execute(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, ministry_id)"
        " VALUES (gen_random_uuid(), :u, :c, 'INSTRUCTOR', 'PENDING_APPROVAL', 'ADMIN', :m)",
        u=uuid.UUID(pending["id"]),
        c=uuid.UUID(club_b["id"]),
        m=(await _ministry_ids())["adventurers"],
    )
    reach = await _reach(pending, club_b)
    assert (reach.scope, reach.membership) == ("club", None)

    attached = await factory.user("act-attached", "CLUB_DIRECTOR", club_b["id"])
    reach = await _reach(attached, club_b)
    assert (reach.scope, reach.membership) == ("club", None)
    assert reach.club_direction is False


async def test_covers_member(factory):
    club = await club_with(factory, "cov-club", TWO)
    director = await staff(factory, "cov-dir", club, "CLUB_DIRECTOR", "adventurers")
    own = await staff(factory, "cov-own", club, "STUDENT", "adventurers")
    other = await staff(factory, "cov-other", club, "STUDENT", "pathfinders")
    loose = await staff(factory, "cov-loose", club, "STUDENT")
    nobody = await factory.user("cov-nobody")
    # Attached to the club by an administrator, without a membership row.
    attached = await factory.user("cov-attached", "STUDENT", club["id"])
    association = await factory.org("cov-assoc", "association")
    above = await factory.user("cov-above", "ADMIN_ASSOCIATION", association["id"])

    async with SessionLocal() as db:
        actor = await db.get(User, uuid.UUID(director["id"]))

        async def covers(member: dict, by: User = actor) -> bool:
            return await reach_rules.covers_member(
                db, by, await db.get(User, uuid.UUID(member["id"]))
            )

        assert await covers(own) is True
        assert await covers(other) is False
        assert await covers(loose) is False
        assert await covers(director) is True
        assert await covers(nobody) is True
        assert await covers(attached) is False
        assert await covers(above) is True  # their organization is not a club
        whole = await db.get(User, uuid.UUID(club["director"]["id"]))
        assert await covers(attached, whole) is True


async def test_a_reach_handed_in_answers_like_the_queries(factory):
    """`covers_member` with the caller's own reach, alone or with a page loaded into it."""
    club = await club_with(factory, "hand-club", TWO)
    neighbour = await club_with(factory, "hand-neighbour", TWO)
    narrow = await staff(factory, "hand-dir", club, "CLUB_DIRECTOR", "adventurers")
    people = [
        await staff(factory, "hand-own", club, "STUDENT", "adventurers"),
        await staff(factory, "hand-other", club, "STUDENT", "pathfinders"),
        await staff(factory, "hand-loose", club, "STUDENT"),
        await factory.user("hand-attached", "STUDENT", club["id"]),
        await staff(factory, "hand-away", neighbour, "STUDENT", "pathfinders"),
        await factory.user("hand-nobody"),
    ]
    async with SessionLocal() as db:
        members = [await db.get(User, uuid.UUID(person["id"])) for person in people]
        for actor, expected in (
            (narrow, [True, False, False, False, True, True]),
            (club["director"], [True] * 6),
        ):
            user, node = await _actor_and_club(db, actor, club)
            reach = await reach_rules.reach_of(db, user, node)
            page = await reach_rules.with_people(db, reach, members)
            for handed in (None, reach, page):
                answers = [
                    await reach_rules.covers_member(db, user, member, handed) for member in members
                ]
                assert answers == expected, handed

        # A reach over the whole of ANOTHER club opens nothing here.
        user, node = await _actor_and_club(db, neighbour["director"], neighbour)
        foreign = await reach_rules.reach_of(db, user, node)
        assert foreign.club_wide
        user, _ = await _actor_and_club(db, narrow, club)
        assert await reach_rules.covers_member(db, user, members[1], foreign) is False


async def test_where_and_where_person(factory):
    club = await club_with(factory, "sql-club", TWO)
    neighbour = await club_with(factory, "sql-neighbour", TWO)
    narrow = await staff(factory, "sql-dir", club, "CLUB_DIRECTOR", "adventurers")
    own = await staff(factory, "sql-own", club, "STUDENT", "adventurers")
    other = await staff(factory, "sql-other", club, "STUDENT", "pathfinders")
    loose = await staff(factory, "sql-loose", club, "STUDENT")
    away = await staff(factory, "sql-away", neighbour, "STUDENT", "adventurers")

    here = [club["director"], narrow, own, other, loose]
    people = [uuid.UUID(person["id"]) for person in [*here, away]]
    in_club = ClubMembership.club_id == uuid.UUID(club["id"])

    async with SessionLocal() as db:

        async def seen_by(actor: dict) -> tuple[set, set, set]:
            reach = await reach_rules.reach_of(db, *await _actor_and_club(db, actor, club))
            memberships = await db.scalars(
                select(ClubMembership.user_id).where(
                    in_club, reach.where(ClubMembership.ministry_id)
                )
            )
            users = await db.scalars(
                select(User.id).where(User.id.in_(people), reach.where_person(User.id))
            )
            # The column of a membership query itself must work too.
            by_member = await db.scalars(
                select(ClubMembership.user_id).where(
                    in_club, reach.where_person(ClubMembership.user_id)
                )
            )
            return set(memberships), set(users), set(by_member)

        expected = {uuid.UUID(person["id"]) for person in (narrow, own)}
        assert await seen_by(narrow) == (expected, expected, expected)

        rows = {uuid.UUID(person["id"]) for person in here}
        assert await seen_by(club["director"]) == (rows, set(people), rows)


async def test_require_club_wide(factory):
    club = await club_with(factory, "req-club", TWO)
    narrow = await staff(factory, "req-dir", club, "CLUB_DIRECTOR", "adventurers")

    async with SessionLocal() as db:
        with pytest.raises(HTTPException) as refused:
            await reach_rules.require_club_wide(db, *await _actor_and_club(db, narrow, club))
        assert (refused.value.status_code, refused.value.detail) == (403, "club_wide_only")

        reach = await reach_rules.require_club_wide(
            db, *await _actor_and_club(db, club["director"], club)
        )
        assert isinstance(reach, reach_rules.Reach)
        assert reach.club_wide is True


async def test_what_a_new_row_is_born_with(factory):
    club = await club_with(factory, "born-club", TWO)
    narrow = await staff(factory, "born-dir", club, "CLUB_DIRECTOR", "adventurers")

    async with SessionLocal() as db:
        actor, node = await _actor_and_club(db, narrow, club)
        reach = await reach_rules.reach_of(db, actor, node)
        own = await db.get(Ministry, reach.ministry_id)

        for slug in (None, "adventurers"):
            born = await reach_rules.born_with(db, reach, node, slug)
            assert (born.id, born.slug, born.name) == (str(own.id), "adventurers", own.name)
        for slug in ("pathfinders", "no-such-ministry"):
            with pytest.raises(HTTPException) as refused:
                await reach_rules.born_with(db, reach, node, slug)
            assert (refused.value.status_code, refused.value.detail) == (403, "club_wide_only")

        whole = await reach_rules.reach_of(db, *await _actor_and_club(db, club["director"], club))
        assert await reach_rules.born_with(db, whole, node, None) is None
        assert (await reach_rules.born_with(db, whole, node, "pathfinders")).slug == "pathfinders"
        for slug in ("master-guides", "no-such-ministry"):
            with pytest.raises(HTTPException) as refused:
                await reach_rules.born_with(db, whole, node, slug)
            assert (refused.value.status_code, refused.value.detail) == (
                422,
                "ministry_not_in_club",
            )
