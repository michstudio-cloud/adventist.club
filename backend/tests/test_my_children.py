"""`GET /users/guardianships/my-children`, what the family view reads (two spaces, C5).

A link that is only declared shows nothing of the minor; an approved one describes the
child's membership (ACTIVE, else waiting for the club, else waiting for the guardian).
"""

import uuid
from datetime import date

import pytest
import pytest_asyncio

from app.schemas.user import ChildGuardianship
from tests.conftest import fetch_all, module_factory, requires_db
from tests.join_helpers import club_with, execute

GUARDIANSHIPS = "/api/v1/users/guardianships"

pytestmark = requires_db
factory = module_factory("mychildren")


@pytest_asyncio.fixture(scope="module")
async def world(factory):
    association = await factory.org("assoc", "association")
    club = await club_with(factory, "club", ["pathfinders"], association)
    other_club = await club_with(factory, "other-club", [], association)
    counselor = await factory.user("counselor", "COUNSELOR", club["id"])
    unit_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_units (id, club_id, name, counselor_id) VALUES (:id, :club, :name, :c)",
        id=unit_id,
        club=uuid.UUID(club["id"]),
        name=factory.name("unidad"),
        c=uuid.UUID(counselor["id"]),
    )
    rows = await fetch_all("SELECT id FROM ministries WHERE slug = 'pathfinders'")
    return {
        "club": club,
        "other_club": other_club,
        "counselor": counselor,
        "unit_id": unit_id,
        "ministry_id": rows[0]["id"],
    }


async def _adult(factory, label: str) -> dict:
    adult = await factory.user(label)
    await execute(
        "UPDATE users SET verification_status = 'VERIFIED' WHERE id = :id",
        id=uuid.UUID(adult["id"]),
    )
    return adult


async def _child(factory, label: str) -> dict:
    child = await factory.user(label, is_minor=True)
    await execute(
        "UPDATE users SET birth_date = :born, guardian_allows_avatar = true WHERE id = :id",
        born=date(2014, 5, 4),
        id=uuid.UUID(child["id"]),
    )
    return child


async def _membership(
    child: dict, club: dict, status: str, *, unit_id=None, ministry_id=None
) -> str:
    membership_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, unit_id,"
        " ministry_id, consent_at, started_at) VALUES (:id, :user, :club, 'STUDENT', :status,"
        " 'REQUEST', :unit, :ministry,"
        " CASE WHEN :consented THEN now() END, CASE WHEN :started THEN now() END)",
        id=membership_id,
        user=uuid.UUID(child["id"]),
        club=uuid.UUID(club["id"]),
        status=status,
        unit=unit_id,
        ministry=ministry_id,
        consented=status != "PENDING_CONSENT",
        started=status == "ACTIVE",
    )
    return str(membership_id)


async def _approved_link(guardian: dict, child: dict) -> None:
    # Only the e-mailed consent approves a link (SEC-01); the row is what it leaves behind.
    await execute(
        "INSERT INTO guardianships (id, guardian_id, child_id, relationship, consent_status,"
        " consent_granted_at) VALUES (:id, :g, :c, 'PARENT', 'APPROVED', now())",
        id=uuid.uuid4(),
        g=uuid.UUID(guardian["id"]),
        c=uuid.UUID(child["id"]),
    )


async def _only_row(client, guardian: dict) -> dict:
    response = await client.get(f"{GUARDIANSHIPS}/my-children", headers=guardian["headers"])
    assert response.status_code == 200, response.text
    rows = response.json()
    assert len(rows) == 1
    return rows[0]


@pytest.mark.parametrize("consent", ["PENDING", "REJECTED"])
async def test_an_unapproved_link_shows_nothing_of_the_child(client, factory, world, consent):
    label = consent.lower()
    adult = await _adult(factory, f"declarer-{label}")
    child = await _child(factory, f"declared-{label}")
    await _membership(
        child, world["club"], "ACTIVE",
        unit_id=world["unit_id"], ministry_id=world["ministry_id"],
    )
    await _membership(child, world["other_club"], "PENDING_CONSENT")
    created = await client.post(
        GUARDIANSHIPS, json={"child_id": child["id"]}, headers=adult["headers"]
    )
    assert created.status_code == 201, created.text
    link = created.json()
    if consent == "REJECTED":
        rejected = await client.post(
            f"{GUARDIANSHIPS}/{link['id']}/reject", headers=adult["headers"]
        )
        assert rejected.status_code == 200, rejected.text
        link = rejected.json()

    row = await _only_row(client, adult)
    assert {key: row[key] for key in link} == link
    assert row["consent_status"] == consent
    for key in (
        "child_name", "handle", "child_age", "club", "membership_status", "membership_id",
        "unit", "counselor", "ministry",
    ):
        assert row[key] is None, key
    assert row["guardian_allows_avatar"] is False
    assert row["pending_consents"] == []


async def test_an_approved_child_shows_unit_counselor_and_ministry(client, factory, world):
    adult, child = await _adult(factory, "parent-unit"), await _child(factory, "in-unit")
    membership_id = await _membership(
        child, world["club"], "ACTIVE",
        unit_id=world["unit_id"], ministry_id=world["ministry_id"],
    )
    await _approved_link(adult, child)

    row = await _only_row(client, adult)
    assert row["child_name"] == factory.name("in-unit")
    assert row["child_age"] is not None and row["handle"]
    assert row["guardian_allows_avatar"] is True
    assert row["club"]["id"] == world["club"]["id"]
    assert row["membership_status"] == "ACTIVE"
    assert row["membership_id"] == membership_id
    assert row["unit"] == {"id": str(world["unit_id"]), "name": factory.name("unidad")}
    assert row["counselor"] == {
        "id": world["counselor"]["id"], "name": factory.name("counselor"),
    }
    assert row["ministry"]["id"] == str(world["ministry_id"])
    assert row["ministry"]["slug"] == "pathfinders"


async def test_a_child_waiting_for_the_club_is_listed_with_its_club(client, factory, world):
    adult, child = await _adult(factory, "parent-club"), await _child(factory, "waiting-club")
    await _membership(child, world["club"], "PENDING_APPROVAL")
    await _approved_link(adult, child)

    row = await _only_row(client, adult)
    assert row["club"]["id"] == world["club"]["id"]
    assert row["membership_status"] == "PENDING_APPROVAL"
    assert row["membership_id"] is None
    assert row["pending_consents"] == []


async def test_a_child_waiting_for_me_is_listed_with_its_club(client, factory, world):
    adult, child = await _adult(factory, "parent-me"), await _child(factory, "waiting-me")
    membership_id = await _membership(child, world["club"], "PENDING_CONSENT")
    await _approved_link(adult, child)

    row = await _only_row(client, adult)
    assert row["club"]["id"] == world["club"]["id"]
    assert row["membership_status"] == "PENDING_CONSENT"
    assert row["membership_id"] is None
    assert row["pending_consents"] == [membership_id]


async def test_the_active_membership_wins(client, factory, world):
    adult, child = await _adult(factory, "parent-two"), await _child(factory, "two-clubs")
    # The pending one is older: the order is by status, not by date.
    await _membership(child, world["other_club"], "PENDING_APPROVAL")
    membership_id = await _membership(child, world["club"], "ACTIVE")
    await _approved_link(adult, child)

    row = await _only_row(client, adult)
    assert row["club"]["id"] == world["club"]["id"]
    assert row["membership_status"] == "ACTIVE"
    assert row["membership_id"] == membership_id
    assert row["unit"] is None and row["counselor"] is None and row["ministry"] is None


async def test_the_club_queue_goes_before_my_consent(client, factory, world):
    adult, child = await _adult(factory, "parent-queue"), await _child(factory, "both-pending")
    consent_id = await _membership(child, world["other_club"], "PENDING_CONSENT")
    await _membership(child, world["club"], "PENDING_APPROVAL")
    await _approved_link(adult, child)

    row = await _only_row(client, adult)
    assert row["club"]["id"] == world["club"]["id"]
    assert row["membership_status"] == "PENDING_APPROVAL"
    assert row["pending_consents"] == [consent_id]


async def test_a_grown_child_shows_nothing(client, factory, world):
    adult, child = await _adult(factory, "parent-grown"), await _child(factory, "grown")
    # Without the stored minor flag: `app.people.is_minor` counts it whatever the birth date says.
    await execute(
        "UPDATE users SET birth_date = :born, is_minor = false WHERE id = :id",
        born=date(2000, 5, 4),
        id=uuid.UUID(child["id"]),
    )
    await _membership(
        child, world["club"], "ACTIVE",
        unit_id=world["unit_id"], ministry_id=world["ministry_id"],
    )
    await _membership(child, world["other_club"], "PENDING_APPROVAL")
    await _approved_link(adult, child)

    row = await _only_row(client, adult)
    assert set(row) == set(ChildGuardianship.model_fields)
    assert row["consent_status"] == "APPROVED"
    assert row["id"] and row["guardian_id"] == adult["id"] and row["child_id"] == child["id"]
    for key in (
        "child_name", "handle", "child_age", "club", "membership_status", "membership_id",
        "unit", "counselor", "ministry",
    ):
        assert row[key] is None, key
    assert row["guardian_allows_avatar"] is False
    assert row["pending_consents"] == []


async def test_a_child_without_a_birth_date_is_still_a_minor(client, factory, world):
    adult = await _adult(factory, "parent-undated")
    # No birth date and no minor flag: having a guardian is what makes them a minor.
    child = await factory.user("undated")
    membership_id = await _membership(child, world["club"], "ACTIVE")
    await _approved_link(adult, child)

    row = await _only_row(client, adult)
    assert row["child_name"] == factory.name("undated")
    assert row["child_age"] is None
    assert row["club"]["id"] == world["club"]["id"]
    assert row["membership_id"] == membership_id


async def test_the_keys_are_closed(client, factory, world):
    adult, child = await _adult(factory, "parent-keys"), await _child(factory, "keys")
    await _approved_link(adult, child)

    row = await _only_row(client, adult)
    assert set(row) == set(ChildGuardianship.model_fields)
    assert {"unit", "counselor", "ministry"} <= set(row)
    assert row["club"] is None and row["membership_status"] is None
