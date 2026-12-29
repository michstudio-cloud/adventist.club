"""The three directions of a club (D6) and who changes whose ministry (D5)."""
import asyncio
import uuid

import pytest

from app.db import SessionLocal
from app.models import ClubMembership, User
from app.services import memberships as membership_service
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute, mails, verified  # noqa: F401 (mails: fixture)
from tests.reach_helpers import into_unit, staff, unit, world

factory = module_factory("directions")

pytestmark = requires_db

CLUB_WIDE_ONLY = "club_wide_only"
CANNOT_ACT = "No puedes gestionar a esta persona en el club."
CANNOT_REMOVE = "No puedes dar de baja a esta persona en el club."
CANNOT_NAME = "No puedes conceder el rol CLUB_DIRECTOR en este club."
ONLY_DIRECTOR = membership_service.ONLY_DIRECTOR_DETAIL


async def _call(client, club: dict, actor: dict, method: str, tail: str, body: dict | None = None):
    return await client.request(
        method, f"/api/v1/clubs/{club['id']}{tail}", json=body, headers=actor["headers"]
    )


async def _move(client, club, actor, person, ministry):
    tail = f"/members/{person['membership_id']}/ministry"
    return await _call(client, club, actor, "PATCH", tail, {"ministry": ministry})


async def _role(client, club, actor, person, role):
    return await _call(client, club, actor, "PATCH", f"/members/{person['membership_id']}", {"role": role})


async def _remove(client, club, actor, person):
    tail = f"/members/{person['membership_id']}/remove"
    return await _call(client, club, actor, "POST", tail, {"reason": "Cambio de equipo"})


async def _leave(client, person):
    return await client.delete("/api/v1/memberships/me", headers=person["headers"])


async def _patch_user(client, actor, person, **changes):
    return await client.patch(
        f"/api/v1/users/{person['id']}", json=changes, headers=actor["headers"]
    )


async def _ask(client, club, person, **payload) -> str:
    created = await client.post(
        "/api/v1/memberships/requests",
        json={"club_id": club["id"], **payload},
        headers=person["headers"],
    )
    assert created.status_code == 201, created.text
    return created.json()["membership_id"]


async def _invite_to_direct(client, admin, club, person) -> str:
    """The administration invites `person` to direct `club`: the token."""
    invited = await client.post(
        f"/api/v1/org-nodes/{club['id']}/invitations",
        json={"role": "CLUB_DIRECTOR", "email": person["email"]},
        headers=admin["headers"],
    )
    assert invited.status_code == 201, invited.text
    return invited.json()["token"]


async def _accept(client, person, token):
    return await client.post(
        "/api/v1/org-invitations/accept", json={"token": token}, headers=person["headers"]
    )


async def _membership(membership_id: str) -> dict:
    row = await fetch_one(
        "SELECT c.role, c.status, c.unit_id::text AS unit, m.slug AS ministry"
        " FROM club_memberships c LEFT JOIN ministries m ON m.id = c.ministry_id WHERE c.id = :id",
        id=uuid.UUID(membership_id),
    )
    return dict(row)


async def _account(person: dict) -> dict:
    row = await fetch_one(
        "SELECT role, organization_id::text AS org, club_approval, club_approval_reason AS reason,"
        " club_approval_at AS approved_at FROM users WHERE id = :id",
        id=uuid.UUID(person["id"]),
    )
    return dict(row)


async def _active_of(person: dict) -> list[str]:
    rows = await fetch_all(
        "SELECT id::text AS id FROM club_memberships WHERE user_id = :u AND status = 'ACTIVE'",
        u=uuid.UUID(person["id"]),
    )
    return [row["id"] for row in rows]


async def _counselor(unit_id: str) -> str | None:
    row = await fetch_one(
        "SELECT counselor_id::text AS id FROM club_units WHERE id = :id", id=uuid.UUID(unit_id)
    )
    return row["id"]


async def _audits(action: str, entity_id: str) -> list[dict]:
    rows = await fetch_all(
        "SELECT metadata_json AS metadata FROM audit_log WHERE action = :a AND entity_id = :e"
        " ORDER BY created_at",
        a=action,
        e=entity_id,
    )
    return [row["metadata"] for row in rows]


async def _direction_audits(action: str, club: dict, person: dict) -> list[dict]:
    return [m for m in await _audits(action, club["id"]) if m["director_id"] == person["id"]]


def _refused(response, status: int, detail: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["detail"] == detail


def _ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


async def _full(factory, label: str) -> tuple[dict, dict, dict, dict]:
    """`world` under an association: (world, club, `ja` — a second direction without ministry —,
    an ADMIN_ASSOCIATION above the club)."""
    association = await factory.org(f"{label}-assoc", "association")
    w = await world(factory, label, association)
    ja = await staff(factory, f"{label}-ja", w["club"], "CLUB_DIRECTOR")
    admin = await factory.user(f"{label}-admin", "ADMIN_ASSOCIATION", association["id"])
    return w, w["club"], ja, admin


# ----------------------------------------------------------------------------
# Who changes whose ministry (D5)
# ----------------------------------------------------------------------------
async def test_only_the_whole_club_changes_a_ministry(client, factory):
    w = await world(factory, "whole")
    unknown = {"membership_id": str(uuid.uuid4())}
    for actor in ("dir_a", "sec_a"):
        # Refused before the row is looked up: in reach, out of it, or not there at all.
        for person in (w["a1"], w["p1"], w[actor], unknown):
            _refused(
                await _move(client, w["club"], w[actor], person, "pathfinders"), 403, CLUB_WIDE_ONLY
            )
    assert (await _membership(w["a1"]["membership_id"]))["ministry"] == "adventurers"


async def test_who_changes_whose_ministry(client, factory):
    w, club, ja, admin = await _full(factory, "whose")
    secretary = await staff(factory, "whose-sec", club, "CLUB_SECRETARY")
    director = w["director"]

    assert _ok(await _move(client, club, secretary, w["a1"], "pathfinders"))["ministry"]["slug"] == (
        "pathfinders"
    )
    for person in (w["ins_a"], w["cou_a"], w["sec_a"]):
        _refused(
            await _move(client, club, secretary, person, "pathfinders"),
            403,
            "staff_ministry_forbidden",
        )
        _refused(
            await _move(client, club, secretary, person, None), 403, "staff_ministry_forbidden"
        )
    _refused(
        await _move(client, club, secretary, w["dir_a"], None), 403, "direction_ministry_forbidden"
    )
    _refused(await _move(client, club, secretary, secretary, "pathfinders"), 403, "own_ministry")

    _ok(await _move(client, club, director, w["ins_a"], "pathfinders"))
    for person in (w["dir_a"], ja):
        for slug in ("pathfinders", None):
            _refused(
                await _move(client, club, director, person, slug),
                403,
                "direction_ministry_forbidden",
            )
    _refused(await _move(client, club, director, director, "adventurers"), 403, "own_ministry")
    assert (await _membership(w["dir_a"]["membership_id"]))["ministry"] == "adventurers"
    assert (await _membership(ja["membership_id"]))["ministry"] is None

    _ok(await _move(client, club, admin, w["dir_a"], "pathfinders"))
    assert await _audits("MEMBERSHIP_MINISTRY", w["dir_a"]["membership_id"]) == [
        {"club_id": club["id"], "from": "adventurers", "to": "pathfinders"}
    ]


async def test_a_direction_with_a_ministry_sees_a_one_ministry_club_but_moves_no_staff(
    client, factory
):
    club = await club_with(factory, "onemove", ["adventurers"])
    dir_a = await staff(factory, "onemove-dir", club, "CLUB_DIRECTOR", "adventurers")
    ins = await staff(factory, "onemove-ins", club, "INSTRUCTOR", "adventurers")
    member = await staff(factory, "onemove-member", club, "STUDENT")

    _ok(await _move(client, club, dir_a, member, "adventurers"))
    _refused(await _move(client, club, dir_a, ins, None), 403, "staff_ministry_forbidden")
    _refused(await _move(client, club, dir_a, dir_a, None), 403, "own_ministry")


async def test_changing_a_ministry_leaves_the_units_of_another(client, factory):
    w = await world(factory, "leaves")
    club, director = w["club"], w["director"]

    _ok(await _move(client, club, director, w["a1"], "pathfinders"))
    assert (await _membership(w["a1"]["membership_id"]))["unit"] is None
    assert await _audits("UNIT_ASSIGN", w["a1"]["membership_id"]) == [
        {"club_id": club["id"], "from": w["ua"], "to": None}
    ]
    await into_unit(w["a2"], w["u0"])
    _ok(await _move(client, club, director, w["a2"], "pathfinders"))
    assert (await _membership(w["a2"]["membership_id"]))["unit"] == w["u0"]
    assert await _audits("UNIT_ASSIGN", w["a2"]["membership_id"]) == []

    led = await unit(factory, "leaves-led", club, "adventurers", w["ins_a"])
    free = await unit(factory, "leaves-free", club, None, w["ins_a"])
    _ok(await _move(client, club, director, w["ins_a"], None))
    assert await _counselor(led) == await _counselor(free) == w["ins_a"]["id"]
    _ok(await _move(client, club, director, w["ins_a"], "pathfinders"))
    assert await _counselor(led) is None
    assert await _audits("UNIT_COUNSELOR", led) == [{"club_id": club["id"], "counselor_id": None}]
    assert await _counselor(free) == w["ins_a"]["id"]
    assert await _counselor(w["ua"]) == w["cou_a"]["id"]


async def test_approving_cannot_move_a_request_to_another_ministry(client, factory, mails):
    w = await world(factory, "approve")
    club = w["club"]
    person = await verified(factory, "approve-asker")
    asked = await _ask(client, club, person, ministry="adventurers")
    approve = f"/requests/{asked}/approve"

    _refused(
        await _call(client, club, w["dir_a"], "POST", approve, {"ministry": "pathfinders"}),
        403,
        CLUB_WIDE_ONLY,
    )
    for actor in ("dir_a", "director"):
        _refused(
            await _call(client, club, w[actor], "POST", approve, {"role": "CLUB_DIRECTOR"}),
            403,
            CANNOT_NAME,
        )
    waiting = await _membership(asked)
    assert (waiting["status"], waiting["role"]) == ("PENDING_APPROVAL", "STUDENT")

    # Nor by changing the role of the request first: whoever waits is not on the roster.
    _refused(
        await _role(client, club, w["director"], {"membership_id": asked}, "CLUB_DIRECTOR"),
        403,
        CANNOT_NAME,
    )
    _ok(await _call(client, club, w["dir_a"], "POST", approve, {"ministry": "adventurers"}))
    assert (await _membership(asked))["status"] == "ACTIVE"


# ----------------------------------------------------------------------------
# The direction of a ministry (D6)
# ----------------------------------------------------------------------------
async def test_naming_a_ministry_direction_from_the_roster(client, factory):
    w, club, _, admin = await _full(factory, "naming")
    ins_a = w["ins_a"]
    for actor in ("sec_a", "dir_a"):
        _refused(await _role(client, club, w[actor], ins_a, "CLUB_DIRECTOR"), 403, CANNOT_NAME)
    secretary = await staff(factory, "naming-sec", club, "CLUB_SECRETARY")
    _refused(await _role(client, club, secretary, ins_a, "CLUB_DIRECTOR"), 403, CANNOT_NAME)
    _refused(
        await _role(client, club, w["director"], w["n1"], "CLUB_DIRECTOR"),
        422,
        "director_kind_required",
    )

    # They had asked to move to another club: directing this one closes that request.
    other = await club_with(factory, "naming-elsewhere", ["pathfinders"])
    created = await client.post(
        "/api/v1/memberships/requests",
        json={"club_id": other["id"], "confirm_transfer": True},
        headers=ins_a["headers"],
    )
    assert created.status_code == 201, created.text

    _ok(await _role(client, club, w["director"], ins_a, "CLUB_DIRECTOR"))
    account = await _account(ins_a)
    assert (account["role"], account["org"]) == ("CLUB_DIRECTOR", club["id"])
    assert account["club_approval"] == "APPROVED" and account["approved_at"] is not None
    assert await _direction_audits("CLUB_DIRECTOR_ASSIGN", club, ins_a) == [
        {"via": "club_roster", "director_id": ins_a["id"], "membership_id": ins_a["membership_id"]}
    ]
    assert await _audits("MEMBERSHIP_ROLE_CHANGE", ins_a["membership_id"]) == [
        {"club_id": club["id"], "from": "INSTRUCTOR", "to": "CLUB_DIRECTOR"}
    ]
    named = await _membership(ins_a["membership_id"])
    assert (named["role"], named["ministry"]) == ("CLUB_DIRECTOR", "adventurers")
    assert (await _membership(created.json()["membership_id"]))["status"] == "CANCELLED"

    # What they became reaches their ministry, and names nobody.
    _refused(await _role(client, club, ins_a, w["cou_a"], "CLUB_DIRECTOR"), 403, CANNOT_NAME)
    _refused(await _role(client, club, ins_a, w["dir_a"], "INSTRUCTOR"), 403, CANNOT_ACT)
    _refused(await _remove(client, club, ins_a, w["dir_a"]), 403, CANNOT_REMOVE)

    _ok(await _role(client, club, admin, w["cou_a"], "CLUB_DIRECTOR"))


async def test_a_direction_with_a_ministry_never_names_directions(client, factory):
    club = await club_with(factory, "single", ["adventurers"])
    dir_a = await staff(factory, "single-dir", club, "CLUB_DIRECTOR", "adventurers")
    ins = await staff(factory, "single-ins", club, "INSTRUCTOR", "adventurers")
    _refused(await _role(client, club, dir_a, ins, "CLUB_DIRECTOR"), 403, CANNOT_NAME)
    _refused(
        await _role(client, club, club["director"], ins, "CLUB_DIRECTOR"),
        422,
        "ministry_direction_needs_ministries",
    )
    assert (await _membership(ins["membership_id"]))["role"] == "INSTRUCTOR"


async def test_a_ministry_direction_that_stops_being_one(client, factory, mails):
    w = await world(factory, "stops")
    club, director, dir_a = w["club"], w["director"], w["dir_a"]
    second = await staff(factory, "stops-second", club, "CLUB_DIRECTOR", "pathfinders")
    await execute(
        "UPDATE users SET club_approval = 'APPROVED', club_approval_at = now() WHERE id IN (:a, :b)",
        a=uuid.UUID(dir_a["id"]),
        b=uuid.UUID(second["id"]),
    )

    _ok(await _role(client, club, director, dir_a, "INSTRUCTOR"))
    account = await _account(dir_a)
    assert (account["role"], account["org"]) == ("INSTRUCTOR", club["id"])
    assert account["club_approval"] is None and account["approved_at"] is None
    assert len(await _direction_audits("CLUB_DIRECTOR_RELEASE", club, dir_a)) == 1

    _ok(await _remove(client, club, director, second))
    assert await _account(second) == {
        "role": "STUDENT", "org": None, "club_approval": None, "reason": None, "approved_at": None
    }
    assert len(await _direction_audits("CLUB_DIRECTOR_RELEASE", club, second)) == 1
    other = await club_with(factory, "stops-elsewhere", ["pathfinders"])
    await _ask(client, other, second)


async def test_a_direction_without_ministry_is_not_touched_from_the_club(client, factory):
    w, club, ja, admin = await _full(factory, "untouched")
    director = w["director"]
    for actor, person in ((director, ja), (ja, director), (admin, ja), (admin, director)):
        for role in ("INSTRUCTOR", "STUDENT"):
            _refused(await _role(client, club, actor, person, role), 403, CANNOT_ACT)
        _refused(await _role(client, club, actor, person, "CLUB_DIRECTOR"), 403, CANNOT_ACT)
        _refused(await _remove(client, club, actor, person), 403, CANNOT_REMOVE)
    for person in (ja, director):
        row = await _membership(person["membership_id"])
        assert (row["role"], row["status"]) == ("CLUB_DIRECTOR", "ACTIVE")


# ----------------------------------------------------------------------------
# There is always somebody with the whole club in view
# ----------------------------------------------------------------------------
async def test_the_last_club_direction_stays(client, factory):
    association = await factory.org("last-assoc", "association")
    w = await world(factory, "last", association)
    club, director, dir_a = w["club"], w["director"], w["dir_a"]
    admin = await factory.user("last-admin", "ADMIN_ASSOCIATION", association["id"])
    await execute(
        "UPDATE users SET club_approval = 'APPROVED', club_approval_at = now() WHERE id = :id",
        id=uuid.UUID(dir_a["id"]),
    )

    # `dir_a` does not count.
    _refused(await _leave(client, director), 409, ONLY_DIRECTOR)
    _refused(await _move(client, club, admin, director, "pathfinders"), 409, ONLY_DIRECTOR)

    _ok(await _leave(client, dir_a))
    account = await _account(dir_a)
    assert (account["role"], account["org"], account["club_approval"]) == ("STUDENT", None, None)

    ja = await staff(factory, "last-ja", club, "CLUB_DIRECTOR")
    _ok(await _leave(client, director))
    _refused(await _leave(client, ja), 409, ONLY_DIRECTOR)


@pytest.mark.parametrize("second", ["leaves", "is given a ministry"])
async def test_two_directions_cannot_go_at_once(client, factory, second):
    label = f"race-{second.split()[0]}"
    w, club, ja, admin = await _full(factory, label)
    async with SessionLocal() as db:
        director = await db.get(User, uuid.UUID(w["director"]["id"]))
        await membership_service.leave(db, director)
        # `director` is gone but not committed: the other request has to wait for the answer.
        other = asyncio.create_task(
            _leave(client, ja)
            if second == "leaves"
            else _move(client, club, admin, ja, "pathfinders")
        )
        try:
            await asyncio.sleep(0.5)
            assert not other.done()
        finally:
            await db.commit()
    _refused(await asyncio.wait_for(other, 10), 409, ONLY_DIRECTOR)
    row = await _membership(ja["membership_id"])
    assert (row["status"], row["ministry"]) == ("ACTIVE", None)


async def test_a_promotion_never_runs_on_a_ministry_being_taken_away(client, factory):
    """Both at once would make a direction of the whole club, which only the administration may."""
    w = await world(factory, "promote")
    club, ins_a = w["club"], w["ins_a"]
    async with SessionLocal() as db:
        membership = await db.get(ClubMembership, uuid.UUID(ins_a["membership_id"]))
        actor = await db.get(User, uuid.UUID(w["director"]["id"]))
        await membership_service.lock_membership(db, membership)
        await membership_service._set_ministry(db, membership, None, actor=actor)
        await db.flush()
        other = asyncio.create_task(_role(client, club, w["director"], ins_a, "CLUB_DIRECTOR"))
        try:
            await asyncio.sleep(0.5)
            assert not other.done()
        finally:
            await db.commit()
    _refused(await asyncio.wait_for(other, 10), 422, "director_kind_required")
    assert await _membership(ins_a["membership_id"]) == {
        "role": "INSTRUCTOR", "status": "ACTIVE", "unit": None, "ministry": None
    }


# ----------------------------------------------------------------------------
# The administration
# ----------------------------------------------------------------------------
async def test_the_administration_names_the_club_direction_in_place(client, factory):
    w, club, _, admin = await _full(factory, "inplace")
    ins_a, sec_a, cou_a = w["ins_a"], w["sec_a"], w["cou_a"]

    _ok(await _patch_user(client, admin, ins_a, role="CLUB_DIRECTOR"))
    assert await _active_of(ins_a) == [ins_a["membership_id"]]
    row = await _membership(ins_a["membership_id"])
    assert (row["role"], row["ministry"]) == ("CLUB_DIRECTOR", None)
    assert (await _account(ins_a))["club_approval"] is None  # as today

    # Someone of the staff, and someone who became the direction of a ministry since they were
    # invited, accept an invitation of the administration.
    tokens = [await _invite_to_direct(client, admin, club, person) for person in (sec_a, cou_a)]
    _ok(await _role(client, club, w["director"], cou_a, "CLUB_DIRECTOR"))
    for person, token, named in (
        (sec_a, tokens[0], ["admin"]),
        (cou_a, tokens[1], ["club_roster", "admin"]),
    ):
        _ok(await _accept(client, person, token))
        assert await _active_of(person) == [person["membership_id"]]
        row = await _membership(person["membership_id"])
        assert (row["role"], row["ministry"]) == ("CLUB_DIRECTOR", None)
        account = await _account(person)
        assert (account["role"], account["org"]) == ("CLUB_DIRECTOR", club["id"])
        assert account["club_approval"] == "APPROVED"
        audits = await _direction_audits("CLUB_DIRECTOR_ASSIGN", club, person)
        assert [m["via"] for m in audits] == named
        roles = await fetch_all(
            "SELECT role, is_primary FROM role_assignments WHERE user_id = :u AND status = 'ACTIVE'",
            u=uuid.UUID(person["id"]),
        )
        assert [dict(r) for r in roles] == [{"role": "CLUB_DIRECTOR", "is_primary": True}]


async def test_the_administration_changes_a_ministry_direction(client, factory):
    w, club, _, admin = await _full(factory, "admindir")
    dir_a = w["dir_a"]
    await execute(
        "UPDATE users SET club_approval = 'APPROVED', club_approval_at = now() WHERE id = :id",
        id=uuid.UUID(dir_a["id"]),
    )
    # The club alone, without a role, names nobody.
    _ok(await _patch_user(client, admin, dir_a, organization_id=club["id"]))
    assert (await _membership(dir_a["membership_id"]))["ministry"] == "adventurers"

    _ok(await _patch_user(client, admin, dir_a, role="STUDENT"))
    row = await _membership(dir_a["membership_id"])
    assert (row["role"], row["ministry"], row["status"]) == ("STUDENT", "adventurers", "ACTIVE")
    account = await _account(dir_a)
    assert (account["role"], account["club_approval"]) == ("STUDENT", None)
    assert len(await _direction_audits("CLUB_DIRECTOR_RELEASE", club, dir_a)) == 1


async def test_a_club_without_ministries_grants_as_before(client, factory):
    association = await factory.org("none-assoc", "association")
    club = await club_with(factory, "none", [], association)
    director = club["director"]
    secretary = await staff(factory, "none-sec", club, "CLUB_SECRETARY")
    admin = await factory.user("none-admin", "ADMIN_ASSOCIATION", association["id"])
    person = await staff(factory, "none-person", club, "STUDENT")
    helper = await staff(factory, "none-helper", club, "INSTRUCTOR")

    for actor in (director, secretary, admin):
        _refused(await _role(client, club, actor, person, "CLUB_DIRECTOR"), 403, CANNOT_NAME)
    for role in ("COUNSELOR", "INSTRUCTOR", "CLUB_SECRETARY", "STUDENT"):
        _ok(await _role(client, club, director, person, role))
        assert (await _account(person))["role"] == role
    _refused(await _role(client, club, secretary, helper, "STUDENT"), 403, CANNOT_ACT)
    _refused(await _remove(client, club, secretary, helper), 403, CANNOT_REMOVE)
    _ok(await _remove(client, club, secretary, person))
    _ok(await _remove(client, club, director, helper))
    # INSTRUCTOR is the person's own and survives the exit.
    assert (await _account(helper))["role"] == "INSTRUCTOR"
