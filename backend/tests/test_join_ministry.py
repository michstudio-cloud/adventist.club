"""Asking to join with a ministry and, for adults, the post one comes to serve in (C4, C5)."""

import uuid
from datetime import date

import pytest

from app.db import SessionLocal
from app.models import Organization, User
from app.services import join_rules
from app.services import memberships as membership_service
from tests.conftest import fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute, mails, verified  # noqa: F401

pytestmark = requires_db
factory = module_factory("joinmin")

CLUBS = "/api/v1/clubs"
MEMBERSHIPS = "/api/v1/memberships"
REQUESTS = f"{MEMBERSHIPS}/requests"

MINOR_BIRTH_DATE = date(2014, 5, 4)
TWO = ["pathfinders", "adventurers"]


async def _request(client, club, person, **payload):
    return await client.post(
        REQUESTS, json={"club_id": club["id"], **payload}, headers=person["headers"]
    )


async def _queue(client, club) -> dict:
    response = await client.get(
        f"{CLUBS}/{club['id']}/requests", headers=club["director"]["headers"]
    )
    assert response.status_code == 200, response.text
    return {row["user_id"]: row for row in response.json()}


async def test_the_request_carries_ministry_and_post(client, factory, mails):
    club = await club_with(factory, "carries", TWO)
    person = await verified(factory, "carries-asker")

    created = await _request(client, club, person, ministry="adventurers", post="COUNSELOR")
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["ministry"]["slug"] == "adventurers"
    assert set(body["ministry"]) == {"id", "slug", "name"}
    assert body["requested_post"] == "COUNSELOR"
    # The post is a hint: asking never grants a club role.
    assert body["role"] == "STUDENT"

    row = (await _queue(client, club))[person["id"]]
    assert row["ministry"] == body["ministry"]
    assert row["requested_post"] == "COUNSELOR"


async def test_the_only_ministry_is_taken(client, factory, mails):
    club = await club_with(factory, "only", ["adventurers"])
    person = await verified(factory, "only-asker")

    created = await _request(client, club, person, ministry=None)
    assert created.status_code == 201, created.text
    assert created.json()["ministry"]["slug"] == "adventurers"
    assert created.json()["requested_post"] is None


async def test_a_club_without_ministries_takes_requests(client, factory, mails):
    club = await club_with(factory, "none", [])
    person = await verified(factory, "none-asker")

    refused = await _request(client, club, person, ministry="pathfinders")
    assert refused.status_code == 422, refused.text
    assert refused.json() == {"detail": "ministry_not_in_club"}

    created = await _request(client, club, person)
    assert created.status_code == 201, created.text
    assert created.json()["ministry"] is None
    row = (await _queue(client, club))[person["id"]]
    assert row["ministry"] is None and row["requested_post"] is None


async def test_several_ministries_need_a_choice(client, factory, mails):
    club = await club_with(factory, "several", TWO)
    person = await verified(factory, "several-asker")

    refused = await _request(client, club, person, ministry=None)
    assert refused.status_code == 422, refused.text
    assert refused.json() == {"detail": "ministry_required"}


async def test_the_previous_app_still_can_ask(client, factory, mails):
    club = await club_with(factory, "previous", TWO)
    person = await verified(factory, "previous-asker")

    created = await _request(client, club, person)
    assert created.status_code == 201, created.text
    assert created.json()["ministry"] is None


@pytest.mark.parametrize("slug", ["master-guides", "no existe"])
async def test_a_ministry_of_another_club(client, factory, mails, slug):
    label = f"foreign-{slug.replace(' ', '-')}"
    club = await club_with(factory, label, TWO)
    person = await verified(factory, f"{label}-asker")

    refused = await _request(client, club, person, ministry=slug)
    assert refused.status_code == 422, refused.text
    assert refused.json() == {"detail": "ministry_not_in_club"}


async def test_a_minor_cannot_ask_to_serve(client, factory, mails):
    club = await club_with(factory, "serve", ["pathfinders"])
    minor = await verified(factory, "serve-minor", birth_date=MINOR_BIRTH_DATE)

    refused = await _request(
        client, club, minor, post="OTHER", guardian_email=factory.email("serve-guardian")
    )
    assert refused.status_code == 422, refused.text
    assert refused.json() == {"detail": "post_not_for_minors"}
    row = await fetch_one("SELECT 1 FROM club_memberships WHERE user_id = :id", id=minor["id"])
    assert row is None


async def test_the_queue_of_a_minor_shows_the_ministry_only_after_consent(client, factory, mails):
    club = await club_with(factory, "consent", TWO)
    minor = await verified(factory, "consent-minor", birth_date=MINOR_BIRTH_DATE)
    guardian = await verified(factory, "consent-guardian", "PARENT_GUARDIAN")

    created = await _request(
        client, club, minor, ministry="adventurers", guardian_email=guardian["email"]
    )
    assert created.status_code == 201, created.text
    assert created.json()["status"] == "PENDING_CONSENT"
    assert await _queue(client, club) == {}

    consent = [mail for mail in mails if mail["kind"] == "consent"][-1]
    decided = await client.post(
        f"{MEMBERSHIPS}/consents/decide",
        json={"token": consent["link"].rsplit("=", 1)[1], "decision": "APPROVE"},
        headers=guardian["headers"],
    )
    assert decided.status_code == 200, decided.text
    row = (await _queue(client, club))[minor["id"]]
    assert row["ministry"]["slug"] == "adventurers"


# ----------------------------------------------------------------------------
# Every refusal says why, for whoever asks on somebody's behalf
# ----------------------------------------------------------------------------
async def _membership(user: dict, club: dict, status: str, **columns) -> None:
    values = {"status": status, "source": "REQUEST", **columns}
    names = ", ".join(values)
    marks = ", ".join(f":{name}" for name in values)
    await execute(
        f"INSERT INTO club_memberships (id, user_id, club_id, role, {names})"
        f" VALUES (gen_random_uuid(), :user, :club, 'STUDENT', {marks})",
        user=uuid.UUID(user["id"]),
        club=uuid.UUID(club["id"]),
        **values,
    )


@pytest.mark.parametrize(
    "case, reason",
    [
        ("closed", "club_closed"),
        ("inactive", "club_not_found"),
        ("three-open", "too_many_requests"),
        ("rejected", "recent_rejection"),
        ("member-here", "already_member"),
        ("member-elsewhere", "already_member"),
        ("waiting", "other"),
        ("administrative", "other"),
    ],
)
async def test_refusals_carry_a_reason(factory, case, reason):
    club = await club_with(factory, f"why-{case}", ["pathfinders"])
    role = "ADMIN_ASSOCIATION" if case == "administrative" else "STUDENT"
    person = await verified(factory, f"why-{case}-asker", role)
    club_id = uuid.UUID(club["id"])

    if case == "closed":
        await execute(
            "UPDATE organizations SET metadata_json ="
            " '{\"profile\": {\"accepts_requests\": false}}' WHERE id = :id",
            id=club_id,
        )
    elif case == "inactive":
        await execute("UPDATE organizations SET status = 'pending' WHERE id = :id", id=club_id)
    elif case == "three-open":
        for index in range(membership_service.MAX_OPEN_REQUESTS):
            other = await factory.org(f"why-open-{index}", "club")
            await _membership(person, other, "PENDING_APPROVAL")
    elif case == "rejected":
        await execute(
            "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, decided_at)"
            " VALUES (gen_random_uuid(), :user, :club, 'STUDENT', 'REJECTED', 'REQUEST',"
            " now() - interval '1 day')",
            user=uuid.UUID(person["id"]),
            club=club_id,
        )
    elif case == "member-here":
        await _membership(person, club, "ACTIVE")
    elif case == "member-elsewhere":
        await _membership(person, await factory.org("why-elsewhere", "club"), "ACTIVE")
    elif case == "waiting":
        await _membership(person, club, "PENDING_APPROVAL")

    async with SessionLocal() as db:
        member = await db.get(User, uuid.UUID(person["id"]))
        organization = await db.get(Organization, club_id)
        with pytest.raises(join_rules.JoinRefused) as refused:
            await membership_service.request_to_join(db, member=member, club=organization)
    assert refused.value.reason == reason
