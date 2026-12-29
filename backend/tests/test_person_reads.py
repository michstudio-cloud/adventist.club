"""One person's attendance and points (two spaces, C6 to C8).

Open exactly to whoever may see that person's portfolio; anyone else gets the same 404 as for
a person who does not exist.
"""

import uuid
from datetime import date, timedelta

import pytest_asyncio

from app.security import utcnow
from tests.conftest import module_factory, requires_db
from tests.join_helpers import club_with, execute

CLUBS = "/api/v1/clubs"
USERS = "/api/v1/users"
TODAY = utcnow().date()  # the service's «today» is the UTC date
NO_TOTALS = {"present": 0, "late": 0, "absent": 0, "justified": 0}

pytestmark = requires_db
factory = module_factory("personreads")


async def _membership(user: dict, club: dict, *, status: str = "ACTIVE") -> str:
    membership_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, started_at,"
        " ended_at) VALUES (:id, :user, :club, 'STUDENT', :status, 'ADMIN',"
        " now() - interval '1 year', CASE WHEN :ended THEN now() END)",
        id=membership_id,
        user=uuid.UUID(user["id"]),
        club=uuid.UUID(club["id"]),
        status=status,
        ended=status == "ENDED",
    )
    return str(membership_id)


async def _guardian(factory, label: str, child: dict, consent: str = "APPROVED") -> dict:
    guardian = await factory.user(label, "PARENT_GUARDIAN")
    await execute(
        "INSERT INTO guardianships (id, guardian_id, child_id, relationship, consent_status)"
        " VALUES (gen_random_uuid(), :g, :c, 'PARENT', :consent)",
        g=uuid.UUID(guardian["id"]),
        c=uuid.UUID(child["id"]),
        consent=consent,
    )
    return guardian


async def _child(factory, label: str, club: dict) -> dict:
    """A minor who is an ACTIVE member of `club`, with an approved guardian."""
    child = await factory.user(label, "STUDENT", club["id"], is_minor=True)
    await execute(
        "UPDATE users SET birth_date = :born WHERE id = :id",
        born=date(2014, 5, 4),
        id=uuid.UUID(child["id"]),
    )
    child["membership_id"] = await _membership(child, club)
    child["guardian"] = await _guardian(factory, f"{label}-guardian", child)
    return child


async def _meeting(client, club: dict, held_on: date, title: str) -> str:
    response = await client.post(
        f"{CLUBS}/{club['id']}/meetings",
        json={"held_on": held_on.isoformat(), "kind": "REUNION", "title": title},
        headers=club["director"]["headers"],
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _mark(client, club: dict, meeting_id: str, membership_id: str, status: str) -> None:
    response = await client.put(
        f"{CLUBS}/{club['id']}/meetings/{meeting_id}/attendance",
        json={"entries": [{"membership_id": membership_id, "status": status}]},
        headers=club["director"]["headers"],
    )
    assert response.status_code == 200, response.text


async def _row(club: dict, membership_id: str, held_on: date) -> str:
    """A meeting and its attendance written directly: dates the API would not let us mark."""
    meeting_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_meetings (id, club_id, held_on, kind, title)"
        " VALUES (:id, :club, :held_on, 'REUNION', :title)",
        id=meeting_id,
        club=uuid.UUID(club["id"]),
        held_on=held_on,
        title=f"Reunion {meeting_id.hex[:8]}",
    )
    await execute(
        "INSERT INTO club_attendance (meeting_id, membership_id, status)"
        " VALUES (:meeting, :membership, 'PRESENT')",
        meeting=meeting_id,
        membership=uuid.UUID(membership_id),
    )
    return str(meeting_id)


async def _moved(factory, label: str, former: dict, current: dict) -> dict:
    """A minor now in `current` who was in `former`, with one attendance row in each."""
    person = await _child(factory, label, current)
    ended = await _membership(person, former, status="ENDED")
    person["former_meeting"] = await _row(former, ended, TODAY - timedelta(days=40))
    person["current_meeting"] = await _row(
        current, person["membership_id"], TODAY - timedelta(days=3)
    )
    return person


async def _attendance(client, person_id: str, reader: dict, club: dict, **params):
    return await client.get(
        f"{USERS}/{person_id}/attendance",
        params={"club_id": club["id"], **params},
        headers=reader["headers"],
    )


async def _xp(client, person_id: str, reader: dict):
    return await client.get(f"{USERS}/{person_id}/xp", headers=reader["headers"])


@pytest_asyncio.fixture(scope="module")
async def world(client, factory):
    association = await factory.org("assoc", "association")
    club = await club_with(factory, "club", ["pathfinders"], association)
    other_club = await club_with(factory, "other-club", [], association)
    child = await _child(factory, "child", club)
    history = []
    # Newest first, as the history answers.
    for weeks, status in enumerate(("PRESENT", "LATE", "ABSENT", "JUSTIFIED"), start=1):
        held_on = TODAY - timedelta(weeks=weeks)
        title = factory.name(f"reunion-{weeks}")
        meeting_id = await _meeting(client, club, held_on, title)
        await _mark(client, club, meeting_id, child["membership_id"], status)
        history.append(
            {"meeting_id": meeting_id, "held_on": held_on.isoformat(), "title": title,
             "status": status}
        )
    return {
        "association": association,
        "club": club,
        "other_club": other_club,
        "child": child,
        "history": history,
    }


def _expected(world) -> dict:
    return {
        "meetings": world["history"],
        "totals": {"present": 1, "late": 1, "absent": 1, "justified": 1},
        "pct": 50.0,
    }


async def test_a_guardian_reads_the_history(client, world):
    child = world["child"]
    response = await _attendance(client, child["id"], child["guardian"], world["club"])
    assert response.status_code == 200, response.text
    assert response.json() == _expected(world)


async def test_the_member_reads_their_own(client, world):
    child = world["child"]
    response = await _attendance(client, child["id"], child, world["club"])
    assert response.status_code == 200, response.text
    assert response.json() == _expected(world)


async def test_only_who_may_see_the_portfolio(client, factory, world):
    child = world["child"]
    stranger = await factory.user("stranger")
    unapproved = await _guardian(factory, "unapproved", child, consent="PENDING")
    nobody = str(uuid.uuid4())
    bodies = []
    for person_id, reader in (
        (child["id"], stranger), (child["id"], unapproved), (nobody, child["guardian"]),
    ):
        for response in (
            await _attendance(client, person_id, reader, world["club"]),
            await _xp(client, person_id, reader),
        ):
            assert response.status_code == 404, response.text
            bodies.append(response.content)
    assert set(bodies) == {b'{"detail":"user_not_found"}'}


async def test_an_adult_child_is_closed(client, factory, world):
    grown = await _child(factory, "grown", world["club"])
    # The flag goes too: someone registered as a minor keeps counting as one at any age
    # until an administrator changes it (`app.people.is_minor`).
    await execute(
        "UPDATE users SET birth_date = :born, is_minor = false WHERE id = :id",
        born=TODAY - timedelta(days=18 * 365 + 10),
        id=uuid.UUID(grown["id"]),
    )
    for response in (
        await _attendance(client, grown["id"], grown["guardian"], world["club"]),
        await _xp(client, grown["id"], grown["guardian"]),
    ):
        assert response.status_code == 404, response.text
        assert response.json() == {"detail": "user_not_found"}


async def test_another_club_is_an_empty_history(client, world):
    child = world["child"]
    response = await _attendance(client, child["id"], child["guardian"], world["other_club"])
    assert response.status_code == 200, response.text
    assert response.json() == {"meetings": [], "totals": NO_TOTALS, "pct": None}


async def test_an_earlier_membership_is_part_of_the_history(client, factory, world):
    child = await _child(factory, "returning", world["club"])
    ended = await _membership(child, world["club"], status="ENDED")
    before = await _row(world["club"], ended, TODAY - timedelta(days=40))
    after = await _row(world["club"], child["membership_id"], TODAY - timedelta(days=3))

    response = await _attendance(client, child["id"], child["guardian"], world["club"])
    assert response.status_code == 200, response.text
    assert [row["meeting_id"] for row in response.json()["meetings"]] == [after, before]


async def test_the_window(client, factory, world):
    child = await _child(factory, "window", world["club"])
    membership_id = child["membership_id"]
    old = await _row(world["club"], membership_id, TODAY - timedelta(days=100))
    today = await _row(world["club"], membership_id, TODAY)
    await _row(world["club"], membership_id, TODAY + timedelta(days=1))

    async def listed(**params) -> list[str]:
        response = await _attendance(client, child["id"], child, world["club"], **params)
        assert response.status_code == 200, response.text
        return [row["meeting_id"] for row in response.json()["meetings"]]

    assert await listed() == [today]
    assert await listed(days=120) == [today, old]
    for days in (0, 366):
        response = await _attendance(client, child["id"], child, world["club"], days=days)
        assert response.status_code == 422, response.text


async def test_a_guardian_reads_the_points(client, world):
    child = world["child"]
    own = await client.get("/api/v1/profiles/me/xp", headers=child["headers"])
    assert own.status_code == 200, own.text
    mine = own.json()
    # The attended meetings earned something: the comparison is not between two zeros.
    assert mine["xp"]["total"] > 0

    response = await _xp(client, child["id"], child["guardian"])
    assert response.status_code == 200, response.text
    assert response.json() == {key: mine[key] for key in ("xp", "by_source", "conduct")}


def _meeting_ids(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [row["meeting_id"] for row in response.json()["meetings"]]


async def test_a_director_reads_only_their_own_club(client, factory, world):
    former, current = world["club"], world["other_club"]
    member = await _moved(factory, "moved", former, current)
    stranger = await factory.user("moved-stranger")

    own = await _attendance(client, member["id"], current["director"], current)
    assert _meeting_ids(own) == [member["current_meeting"]]

    refused = await _attendance(client, member["id"], current["director"], former)
    assert refused.status_code == 404, refused.text
    assert refused.json() == {"detail": "user_not_found"}
    unknown = await _attendance(client, member["id"], stranger, former)
    assert refused.content == unknown.content


async def _linked_director(factory, member: dict, current: dict, consent: str) -> dict:
    """The director of `current` declared as guardian of `member`, in the given state."""
    director = current["director"]
    await execute(
        "INSERT INTO guardianships (id, guardian_id, child_id, relationship, consent_status)"
        " VALUES (gen_random_uuid(), :g, :c, 'PARENT', :consent)",
        g=uuid.UUID(director["id"]),
        c=uuid.UUID(member["id"]),
        consent=consent,
    )
    return director


async def test_a_director_with_a_pending_link_reads_only_their_own_club(client, factory, world):
    former, current = world["club"], world["other_club"]
    member = await _moved(factory, "pending-link", former, current)
    director = await _linked_director(factory, member, current, "PENDING")

    own = await _attendance(client, member["id"], director, current)
    assert _meeting_ids(own) == [member["current_meeting"]]

    refused = await _attendance(client, member["id"], director, former)
    assert refused.status_code == 404, refused.text
    assert refused.json() == {"detail": "user_not_found"}


async def test_a_director_who_was_the_guardian_of_someone_grown_reads_only_their_own_club(
    client, factory, world
):
    former, current = world["club"], world["other_club"]
    member = await _moved(factory, "grown-link", former, current)
    director = await _linked_director(factory, member, current, "APPROVED")
    # The flag goes too, as in `test_an_adult_child_is_closed`.
    await execute(
        "UPDATE users SET birth_date = :born, is_minor = false WHERE id = :id",
        born=TODAY - timedelta(days=18 * 365 + 10),
        id=uuid.UUID(member["id"]),
    )

    own = await _attendance(client, member["id"], director, current)
    assert _meeting_ids(own) == [member["current_meeting"]]

    refused = await _attendance(client, member["id"], director, former)
    assert refused.status_code == 404, refused.text
    assert refused.json() == {"detail": "user_not_found"}


async def test_the_person_and_the_guardian_read_any_club(client, factory, world):
    former, current = world["club"], world["other_club"]
    member = await _moved(factory, "any-club", former, current)
    # Being staff too takes nothing away from a guardian: the widest path they hold applies.
    director_guardian = current["director"]
    await execute(
        "INSERT INTO guardianships (id, guardian_id, child_id, relationship, consent_status)"
        " VALUES (gen_random_uuid(), :g, :c, 'PARENT', 'APPROVED')",
        g=uuid.UUID(director_guardian["id"]),
        c=uuid.UUID(member["id"]),
    )

    for reader in (member, member["guardian"], director_guardian):
        for club, meeting in (
            (former, member["former_meeting"]), (current, member["current_meeting"]),
        ):
            response = await _attendance(client, member["id"], reader, club)
            assert _meeting_ids(response) == [meeting]


async def test_the_hierarchy_reads_inside_its_scope(client, factory, world):
    current = world["other_club"]
    member = await _moved(factory, "scoped", world["club"], current)
    administrator = await factory.user(
        "association-admin", "ADMIN_ASSOCIATION", world["association"]["id"]
    )
    far_association = await factory.org("far-assoc", "association")
    far_club = await club_with(factory, "far-club", [], far_association)

    inside = await _attendance(client, member["id"], administrator, current)
    assert _meeting_ids(inside) == [member["current_meeting"]]

    outside = await _attendance(client, member["id"], administrator, far_club)
    assert outside.status_code == 404, outside.text
    assert outside.json() == {"detail": "user_not_found"}


async def test_master_reads_any_club(client, factory, world):
    former, current = world["club"], world["other_club"]
    member = await _moved(factory, "mastered", former, current)
    master = await factory.user("master", "MASTER_GC")

    for club, meeting in (
        (former, member["former_meeting"]), (current, member["current_meeting"]),
    ):
        response = await _attendance(client, member["id"], master, club)
        assert _meeting_ids(response) == [meeting]
