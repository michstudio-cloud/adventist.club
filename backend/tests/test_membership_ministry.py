"""The club's side of a member's ministry: deciding a request (C6), the roster, `me` and the
change of a member's ministry (C7)."""

import uuid
from datetime import date

from tests.conftest import fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute, mails, verified  # noqa: F401

pytestmark = requires_db
factory = module_factory("memmin")

CLUBS = "/api/v1/clubs"
MEMBERSHIPS = "/api/v1/memberships"
REQUESTS = f"{MEMBERSHIPS}/requests"
ME = f"{MEMBERSHIPS}/me"

MINOR_BIRTH_DATE = date(2014, 5, 4)
TWO = ["pathfinders", "adventurers"]


async def _ask(client, club, person, **payload) -> str:
    created = await client.post(
        REQUESTS, json={"club_id": club["id"], **payload}, headers=person["headers"]
    )
    assert created.status_code == 201, created.text
    return created.json()["membership_id"]


async def _approve(client, club, membership_id, **payload):
    return await client.post(
        f"{CLUBS}/{club['id']}/requests/{membership_id}/approve",
        json=payload,
        headers=club["director"]["headers"],
    )


async def _attach(factory, label: str, club: dict, role: str = "STUDENT") -> dict:
    """An ACTIVE membership written as the ones before this change were: no ministry."""
    user = await factory.user(label, role, club["id"])
    membership_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, started_at)"
        " VALUES (:id, :u, :c, :r, 'ACTIVE', 'ADMIN', now())",
        id=membership_id,
        u=uuid.UUID(user["id"]),
        c=uuid.UUID(club["id"]),
        r=role,
    )
    return {**user, "membership_id": str(membership_id)}


async def _roster(client, club) -> dict:
    response = await client.get(
        f"{CLUBS}/{club['id']}/members", headers=club["director"]["headers"]
    )
    assert response.status_code == 200, response.text
    return {row["user_id"]: row for row in response.json()}


async def _mine(client, person) -> dict:
    response = await client.get(ME, headers=person["headers"])
    assert response.status_code == 200, response.text
    return response.json()["active"]


async def _change(client, club, membership_id, actor, body):
    return await client.patch(
        f"{CLUBS}/{club['id']}/members/{membership_id}/ministry",
        json=body,
        headers=actor["headers"],
    )


async def _row(membership_id: str) -> dict:
    return await fetch_one(
        "SELECT c.status, c.role, m.slug AS ministry FROM club_memberships c"
        " LEFT JOIN ministries m ON m.id = c.ministry_id WHERE c.id = :id",
        id=uuid.UUID(membership_id),
    )


async def _audits(membership_id: str) -> list[dict]:
    rows = await fetch_all(
        "SELECT metadata_json AS metadata FROM audit_log WHERE action = 'MEMBERSHIP_MINISTRY'"
        " AND entity_type = 'MEMBERSHIP' AND entity_id = :id ORDER BY created_at",
        id=membership_id,
    )
    return [row["metadata"] for row in rows]


# ----------------------------------------------------------------------------
# Deciding a request (C6)
# ----------------------------------------------------------------------------
async def test_approving_keeps_the_requested_ministry(client, factory, mails):
    club = await club_with(factory, "keeps", TWO)
    for label, body in (("keeps-bare", {}), ("keeps-null", {"ministry": None})):
        person = await verified(factory, label)
        membership_id = await _ask(client, club, person, ministry="adventurers")

        approved = await _approve(client, club, membership_id, **body)
        assert approved.status_code == 200, approved.text
        assert approved.json()["ministry"]["slug"] == "adventurers"
        assert (await _roster(client, club))[person["id"]]["ministry"] == approved.json()["ministry"]
        assert (await _mine(client, person))["ministry"] == approved.json()["ministry"]
        assert await _audits(membership_id) == []


async def test_approving_may_correct_it(client, factory, mails):
    club = await club_with(factory, "corrects", TWO)
    person = await verified(factory, "corrects-asker")
    membership_id = await _ask(client, club, person, ministry="adventurers")

    approved = await _approve(
        client, club, membership_id, ministry="pathfinders", role="COUNSELOR"
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["role"] == "COUNSELOR"
    assert body["ministry"]["slug"] == "pathfinders"
    assert set(body["ministry"]) == {"id", "slug", "name"}
    assert (await _roster(client, club))[person["id"]]["ministry"] == body["ministry"]
    assert (await _mine(client, person))["ministry"] == body["ministry"]
    assert await _audits(membership_id) == [
        {"club_id": club["id"], "from": "adventurers", "to": "pathfinders"}
    ]


async def test_approving_with_a_foreign_ministry(client, factory, mails):
    club = await club_with(factory, "foreign", TWO)
    person = await verified(factory, "foreign-asker")
    membership_id = await _ask(client, club, person, ministry="adventurers")

    refused = await _approve(
        client, club, membership_id, ministry="master-guides", role="COUNSELOR"
    )
    assert refused.status_code == 422, refused.text
    assert refused.json() == {"detail": "ministry_not_in_club"}
    assert await _row(membership_id) == {
        "status": "PENDING_APPROVAL", "role": "STUDENT", "ministry": "adventurers"
    }


async def test_rejecting_ignores_the_ministry(client, factory, mails):
    club = await club_with(factory, "rejects", TWO)
    person = await verified(factory, "rejects-asker")
    membership_id = await _ask(client, club, person, ministry="adventurers")

    rejected = await client.post(
        f"{CLUBS}/{club['id']}/requests/{membership_id}/reject",
        json={"ministry": "master-guides"},
        headers=club["director"]["headers"],
    )
    assert rejected.status_code == 200, rejected.text
    assert await _row(membership_id) == {
        "status": "REJECTED", "role": "STUDENT", "ministry": "adventurers"
    }


async def test_the_hint_never_becomes_a_role(client, factory, mails):
    club = await club_with(factory, "hint", ["pathfinders"])
    person = await verified(factory, "hint-asker")
    membership_id = await _ask(client, club, person, post="CLUB_SECRETARY")

    approved = await _approve(client, club, membership_id)
    assert approved.status_code == 200, approved.text
    assert approved.json()["role"] == "STUDENT"
    assert (await _row(membership_id))["role"] == "STUDENT"


async def test_approve_all_keeps_ministry_and_role(client, factory, mails):
    club = await club_with(factory, "bulk", TWO)
    asked = {}
    for slug in TWO:
        person = await verified(factory, f"bulk-{slug}")
        asked[slug] = (person, await _ask(client, club, person, ministry=slug))

    done = await client.post(
        f"{CLUBS}/{club['id']}/requests/approve-all", headers=club["director"]["headers"]
    )
    assert done.status_code == 200, done.text
    assert done.json() == {"approved": 2}
    for slug, (_, membership_id) in asked.items():
        assert await _row(membership_id) == {
            "status": "ACTIVE", "role": "STUDENT", "ministry": slug
        }


async def test_approve_all_leaves_those_who_come_to_serve(client, factory, mails):
    club = await club_with(factory, "serving", TWO)
    member = await verified(factory, "serving-member")
    plain = await _ask(client, club, member, ministry="adventurers")
    helper = await verified(factory, "serving-helper")
    serving = await _ask(client, club, helper, ministry="pathfinders", post="COUNSELOR")

    done = await client.post(
        f"{CLUBS}/{club['id']}/requests/approve-all", headers=club["director"]["headers"]
    )
    assert done.status_code == 200, done.text
    assert done.json() == {"approved": 1}
    assert (await _row(plain))["status"] == "ACTIVE"
    assert await _row(serving) == {
        "status": "PENDING_APPROVAL", "role": "STUDENT", "ministry": "pathfinders"
    }


async def test_old_memberships_have_no_ministry(client, factory, mails):
    club = await club_with(factory, "old", TWO)
    old = await _attach(factory, "old-member", club)
    roster = await _roster(client, club)
    assert "ministry" in roster[old["id"]] and roster[old["id"]]["ministry"] is None
    mine = await _mine(client, old)
    assert "ministry" in mine and mine["ministry"] is None

    person = await verified(factory, "old-asker")
    membership_id = await _ask(client, club, person)
    approved = await _approve(client, club, membership_id)
    assert approved.status_code == 200, approved.text
    assert approved.json()["ministry"] is None
    assert await _audits(membership_id) == []


# ----------------------------------------------------------------------------
# Changing a member's ministry (C7)
# ----------------------------------------------------------------------------
async def test_changing_a_members_ministry(client, factory):
    club = await club_with(factory, "change", TWO)
    secretary = await _attach(factory, "change-secretary", club, "CLUB_SECRETARY")
    member = await _attach(factory, "change-member", club)
    membership_id = member["membership_id"]

    first = await _change(client, club, membership_id, club["director"], {"ministry": "adventurers"})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body == (await _roster(client, club))[member["id"]]
    assert body["ministry"]["slug"] == "adventurers"

    second = await _change(client, club, membership_id, secretary, {"ministry": "pathfinders"})
    assert second.status_code == 200, second.text
    assert second.json()["ministry"]["slug"] == "pathfinders"
    assert "guardian_email" not in second.json()

    repeated = await _change(client, club, membership_id, secretary, {"ministry": "pathfinders"})
    assert repeated.status_code == 200, repeated.text

    cleared = await _change(client, club, membership_id, club["director"], {"ministry": None})
    assert cleared.status_code == 200, cleared.text
    assert "ministry" in cleared.json() and cleared.json()["ministry"] is None

    assert await _audits(membership_id) == [
        {"club_id": club["id"], "from": None, "to": "adventurers"},
        {"club_id": club["id"], "from": "adventurers", "to": "pathfinders"},
        {"club_id": club["id"], "from": "pathfinders", "to": None},
    ]


async def test_who_may_change_it(client, factory):
    association = await factory.org("who-assoc", "association")
    elsewhere = await factory.org("who-other-assoc", "association")
    club = await club_with(factory, "who", TWO, association)
    other = await club_with(factory, "who-other", TWO, elsewhere)
    member = await _attach(factory, "who-member", club)
    plain = await _attach(factory, "who-plain", club)
    instructor = await _attach(factory, "who-instructor", club, "INSTRUCTOR")
    outside = await factory.user("who-outside", "ADMIN_ASSOCIATION", elsewhere["id"])
    inside = await factory.user("who-inside", "ADMIN_ASSOCIATION", association["id"])
    secretary = await _attach(factory, "who-secretary", club, "CLUB_SECRETARY")
    body = {"ministry": "adventurers"}

    for actor in (plain, instructor, other["director"], outside):
        refused = await _change(client, club, member["membership_id"], actor, body)
        assert refused.status_code == 403, refused.text
    assert (await _row(member["membership_id"]))["ministry"] is None

    # A ministry of the staff gives authority (D5): the direction of the club or whoever is above.
    # Nobody their own.
    for actor, person, detail in (
        (secretary, instructor, "staff_ministry_forbidden"),
        (secretary, secretary, "own_ministry"),
    ):
        refused = await _change(client, club, person["membership_id"], actor, body)
        assert refused.status_code == 403, refused.text
        assert refused.json() == {"detail": detail}
        assert (await _row(person["membership_id"]))["ministry"] is None

    for actor, person in (
        (inside, member), (secretary, plain), (club["director"], instructor), (inside, secretary)
    ):
        allowed = await _change(client, club, person["membership_id"], actor, body)
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["ministry"]["slug"] == "adventurers"


async def test_change_refusals(client, factory, mails):
    club = await club_with(factory, "refusals", TWO)
    other = await club_with(factory, "refusals-other", TWO)
    member = await _attach(factory, "refusals-member", club)
    stranger = await _attach(factory, "refusals-stranger", other)
    director = club["director"]

    foreign = await _change(
        client, club, member["membership_id"], director, {"ministry": "master-guides"}
    )
    assert foreign.status_code == 422, foreign.text
    assert foreign.json() == {"detail": "ministry_not_in_club"}

    empty = await _change(client, club, member["membership_id"], director, {})
    assert empty.status_code == 422, empty.text

    of_another = await _change(
        client, club, stranger["membership_id"], director, {"ministry": "adventurers"}
    )
    assert of_another.status_code == 404, of_another.text

    await execute(
        "UPDATE club_memberships SET status = 'ENDED' WHERE id = :id",
        id=uuid.UUID(member["membership_id"]),
    )
    ended = await _change(
        client, club, member["membership_id"], director, {"ministry": "adventurers"}
    )
    assert ended.status_code == 409, ended.text

    # A minor nobody has authorized answers like a membership that does not exist.
    minor = await verified(factory, "refusals-minor", birth_date=MINOR_BIRTH_DATE)
    waiting = await _ask(
        client, club, minor, ministry="adventurers",
        guardian_email=factory.email("refusals-guardian"),
    )
    unknown = await _change(client, club, str(uuid.uuid4()), director, {"ministry": "pathfinders"})
    hidden = await _change(client, club, waiting, director, {"ministry": "pathfinders"})
    assert unknown.status_code == hidden.status_code == 404
    assert hidden.json() == unknown.json()

    # Nor after they withdraw the request: the club never got to know about them.
    withdrawn = await client.delete(f"{REQUESTS}/{waiting}", headers=minor["headers"])
    assert withdrawn.status_code in (200, 204), withdrawn.text
    gone = await _change(client, club, waiting, director, {"ministry": "pathfinders"})
    assert gone.status_code == 404 and gone.json() == unknown.json()
    assert (await _row(waiting))["ministry"] == "adventurers"


# ----------------------------------------------------------------------------
# Changing a member's role hides the same people
# ----------------------------------------------------------------------------
async def test_the_role_of_a_hidden_minor_is_not_found(client, factory, mails):
    club = await club_with(factory, "role", TWO)
    minor = await verified(factory, "role-minor", birth_date=MINOR_BIRTH_DATE)
    waiting = await _ask(
        client, club, minor, ministry="adventurers",
        guardian_email=factory.email("role-guardian"),
    )

    async def change_role(membership_id):
        return await client.patch(
            f"{CLUBS}/{club['id']}/members/{membership_id}",
            json={"role": "STUDENT"},
            headers=club["director"]["headers"],
        )

    unknown = await change_role(str(uuid.uuid4()))
    hidden = await change_role(waiting)
    assert unknown.status_code == hidden.status_code == 404, hidden.text
    assert hidden.json() == unknown.json()

    # Nor after they withdraw the request: the club never got to know about them.
    withdrawn = await client.delete(f"{REQUESTS}/{waiting}", headers=minor["headers"])
    assert withdrawn.status_code == 200, withdrawn.text
    gone = await change_role(waiting)
    assert gone.status_code == 404 and gone.json() == unknown.json()

    assert (await _row(waiting))["role"] == "STUDENT"
    assert (
        await fetch_all(
            "SELECT 1 FROM audit_log WHERE action = 'MEMBERSHIP_ROLE_CHANGE' AND entity_id = :id",
            id=waiting,
        )
        == []
    )


async def test_the_role_of_a_waiting_request_can_still_change(client, factory, mails):
    club = await club_with(factory, "rolewait", TWO)
    person = await verified(factory, "rolewait-asker")
    membership_id = await _ask(client, club, person, ministry="adventurers")

    changed = await client.patch(
        f"{CLUBS}/{club['id']}/members/{membership_id}",
        json={"role": "COUNSELOR"},
        headers=club["director"]["headers"],
    )
    assert changed.status_code == 200, changed.text
    assert await _row(membership_id) == {
        "status": "PENDING_APPROVAL", "role": "COUNSELOR", "ministry": "adventurers"
    }
