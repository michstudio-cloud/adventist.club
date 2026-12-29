"""Units with a ministry (D8): where one is born, who sees and touches it, who sits in it and
who leads it."""
import uuid

from tests.conftest import fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute, mails, verified  # noqa: F401 (mails: fixture)
from tests.reach_helpers import TWO, into_unit, staff, unit, world

factory = module_factory("ministryunits")

pytestmark = requires_db

MISMATCH = "unit_ministry_mismatch"
CLUB_WIDE_ONLY = "club_wide_only"
UNIT_NOT_FOUND = "Unidad no encontrada en este club"
NOT_OF_THIS_CLUB = "Esa unidad no es de este club o ya está archivada."
DUPLICATE_NAME = "Ya existe una unidad activa con ese nombre en el club."


async def _call(client, w: dict, actor: str, method: str, tail: str, body: dict | None = None):
    return await client.request(
        method, f"/api/v1/clubs/{w['club']['id']}{tail}", json=body, headers=w[actor]["headers"]
    )


async def _create(client, w: dict, actor: str, name: str, **body):
    return await _call(client, w, actor, "POST", "/units", {"name": name, **body})


async def _patch(client, w: dict, actor: str, unit_id: str, **body):
    return await _call(client, w, actor, "PATCH", f"/units/{unit_id}", body)


async def _lead(client, w: dict, actor: str, unit_id: str, person: dict | None):
    membership_id = person["membership_id"] if person else None
    return await _call(
        client, w, actor, "PUT", f"/units/{unit_id}/counselor", {"membership_id": membership_id}
    )


async def _enter(client, w: dict, actor: str, person: dict, unit_id: str | None):
    return await _call(
        client, w, actor, "PUT", f"/members/{person['membership_id']}/unit", {"unit_id": unit_id}
    )


async def _listed(client, w: dict, actor: str) -> dict[str, dict]:
    response = await _call(client, w, actor, "GET", "/units")
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()}


def _refused(response, status: int, detail: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["detail"] == detail


def _slug(response, status: int = 200) -> str | None:
    """The ministry of the unit a write answers with."""
    assert response.status_code == status, response.text
    ministry = response.json()["ministry"]
    return ministry["slug"] if ministry else None


async def _row(unit_id: str):
    return await fetch_one(
        "SELECT name, status, counselor_id, ministry_id FROM club_units WHERE id = :id",
        id=uuid.UUID(unit_id),
    )


async def _unit_of(person: dict) -> str | None:
    row = await fetch_one(
        "SELECT unit_id FROM club_memberships WHERE id = :id",
        id=uuid.UUID(person["membership_id"]),
    )
    return str(row["unit_id"]) if row["unit_id"] else None


async def test_a_unit_is_born_in_the_creators_ministry(client, factory):
    w = await world(factory, "born")
    for actor in ("dir_a", "sec_a"):
        assert _slug(await _create(client, w, actor, f"Propia {actor}"), 201) == "adventurers"
        named = await _create(client, w, actor, f"Nombrada {actor}", ministry="adventurers")
        assert _slug(named, 201) == "adventurers"
        _refused(
            await _create(client, w, actor, f"Ajena {actor}", ministry="pathfinders"),
            403,
            CLUB_WIDE_ONLY,
        )

    plain = await _create(client, w, "director", "Del club")
    assert _slug(plain, 201) is None
    named = await _create(client, w, "director", "De aventureros", ministry="adventurers")
    assert _slug(named, 201) == "adventurers"
    for created, ministry in ((plain, None), (named, "adventurers")):
        row = await fetch_one(
            "SELECT metadata_json FROM audit_log WHERE action = 'UNIT_CREATE' AND entity_id = :id",
            id=created.json()["id"],
        )
        assert row["metadata_json"]["ministry"] == ministry
    _refused(
        await _create(client, w, "director", "De nadie", ministry="unknown-one"),
        422,
        "ministry_not_in_club",
    )


async def test_the_name_is_unique_per_ministry(client, factory):
    w = await world(factory, "names")
    for body in ({"ministry": "adventurers"}, {"ministry": "pathfinders"}, {}):
        response = await _create(client, w, "director", "Halcones", **body)
        assert response.status_code == 201, response.text
    for body in ({"ministry": "adventurers"}, {}):
        _refused(await _create(client, w, "director", "halcones", **body), 409, DUPLICATE_NAME)

    # Renaming asks the same question, inside the unit's own ministry.
    _refused(await _patch(client, w, "dir_a", w["ua"], name="Halcones"), 409, DUPLICATE_NAME)


async def test_units_follow_the_reach(client, factory):
    w = await world(factory, "reach")
    for actor in ("dir_a", "sec_a", "ins_a", "cou_a"):
        listed = await _listed(client, w, actor)
        assert set(listed) == {w["ua"]}
        assert listed[w["ua"]]["ministry"]["slug"] == "adventurers"
        assert listed[w["ua"]]["members"] == 1
    assert set(await _listed(client, w, "director")) == {w["ua"], w["up"], w["u0"]}

    # Somebody leads each, so that taking the post away would be a visible change.
    lead_p = await staff(factory, "reach-lead-p", w["club"], "COUNSELOR", "pathfinders")
    for unit_id in (w["up"], w["u0"]):
        assert (await _lead(client, w, "director", unit_id, lead_p)).status_code == 200
        before = await _row(unit_id)
        for response in (
            await _patch(client, w, "dir_a", unit_id, name="Otra"),
            await _call(client, w, "dir_a", "DELETE", f"/units/{unit_id}"),
            await _lead(client, w, "dir_a", unit_id, w["ins_a"]),
            await _lead(client, w, "dir_a", unit_id, None),
            await _patch(client, w, "sec_a", unit_id, name="Otra"),
            await _call(client, w, "sec_a", "DELETE", f"/units/{unit_id}"),
        ):
            _refused(response, 404, UNIT_NOT_FOUND)
        assert await _row(unit_id) == before

    # Their own: everything.
    assert (await _patch(client, w, "dir_a", w["ua"], name="Abejas")).status_code == 200
    assert (await _lead(client, w, "dir_a", w["ua"], None)).status_code == 200
    assert (await _enter(client, w, "dir_a", w["a1"], None)).status_code == 200
    archived = await _call(client, w, "dir_a", "DELETE", f"/units/{w['ua']}")
    assert archived.status_code == 204, archived.text


async def test_a_member_enters_a_unit_of_their_ministry(client, factory):
    w = await world(factory, "enter")
    for person in ("p1", "n1"):
        before = await _unit_of(w[person])
        _refused(await _enter(client, w, "director", w[person], w["ua"]), 409, MISMATCH)
        assert await _unit_of(w[person]) == before
    entered = await _enter(client, w, "director", w["p1"], w["u0"])
    assert entered.status_code == 200, entered.text
    assert await _unit_of(w["p1"]) == w["u0"]

    for unit_id in (w["up"], w["u0"]):
        _refused(await _enter(client, w, "dir_a", w["a2"], unit_id), 400, NOT_OF_THIS_CLUB)
    assert await _unit_of(w["a2"]) is None
    entered = await _enter(client, w, "dir_a", w["a2"], w["ua"])
    assert entered.status_code == 200, entered.text


async def test_who_leads_a_unit_with_a_ministry(client, factory):
    w = await world(factory, "lead")
    ins_p = await staff(factory, "lead-ins-p", w["club"], "INSTRUCTOR", "pathfinders")
    ins_0 = await staff(factory, "lead-ins-0", w["club"], "INSTRUCTOR")

    _refused(await _lead(client, w, "director", w["ua"], ins_p), 409, MISMATCH)
    assert str((await _row(w["ua"]))["counselor_id"]) == w["cou_a"]["id"]
    for person in (ins_0, w["ins_a"]):
        response = await _lead(client, w, "director", w["ua"], person)
        assert response.status_code == 200, response.text
        assert response.json()["counselor"]["id"] == person["id"]
    # A unit of the whole club is led by anybody's staff.
    assert (await _lead(client, w, "director", w["u0"], ins_p)).status_code == 200


async def test_giving_a_unit_its_ministry(client, factory):
    w = await world(factory, "give")
    cou_p = await staff(factory, "give-cou-p", w["club"], "COUNSELOR", "pathfinders")
    cou_0 = await staff(factory, "give-cou-0", w["club"], "COUNSELOR")
    u0 = w["u0"]
    await into_unit(w["a2"], u0)
    await into_unit(w["p1"], u0)

    _refused(await _patch(client, w, "director", u0, ministry="adventurers"), 409, MISMATCH)
    # A member without a ministry is not of it either.
    await into_unit(w["n1"], u0)
    assert (await _enter(client, w, "director", w["p1"], None)).status_code == 200
    _refused(await _patch(client, w, "director", u0, ministry="adventurers"), 409, MISMATCH)
    assert (await _enter(client, w, "director", w["n1"], None)).status_code == 200

    assert (await _lead(client, w, "director", u0, cou_p)).status_code == 200
    _refused(await _patch(client, w, "director", u0, ministry="adventurers"), 409, MISMATCH)
    assert (await _row(u0))["ministry_id"] is None
    assert (await _lead(client, w, "director", u0, cou_0)).status_code == 200
    assert _slug(await _patch(client, w, "director", u0, ministry="adventurers")) == "adventurers"
    audit = await fetch_all(
        "SELECT metadata_json FROM audit_log WHERE action = 'UNIT_UPDATE' AND entity_id = :id",
        id=u0,
    )
    assert [row["metadata_json"] for row in audit] == [
        {"club_id": w["club"]["id"], "fields": ["ministry"],
         "ministry_from": None, "ministry_to": "adventurers"}
    ]

    # What is not named stays.
    assert _slug(await _patch(client, w, "director", u0, capacity=9)) == "adventurers"

    # Only the whole club's reach decides it, whatever the value and whatever the unit.
    for unit_id in (w["ua"], w["up"]):
        for value in ("pathfinders", "adventurers", None):
            _refused(
                await _patch(client, w, "dir_a", unit_id, ministry=value), 403, CLUB_WIDE_ONLY
            )
    _refused(
        await _patch(client, w, "director", u0, ministry="unknown-one"),
        422,
        "ministry_not_in_club",
    )

    # A name taken in the ministry it goes to, also with a rename in the same request.
    free = (await _create(client, w, "director", "Halcones")).json()["id"]
    taken = await _create(client, w, "director", "Halcones", ministry="adventurers")
    assert taken.status_code == 201, taken.text
    _refused(await _patch(client, w, "director", free, ministry="adventurers"), 409, DUPLICATE_NAME)
    _refused(
        await _patch(client, w, "director", taken.json()["id"], ministry=None), 409, DUPLICATE_NAME
    )
    moved = await _patch(client, w, "director", free, ministry="adventurers", name="Colibríes")
    assert _slug(moved) == "adventurers"

    # Clearing it asks nothing of the people inside.
    assert _slug(await _patch(client, w, "director", u0, ministry=None)) is None
    audit = await fetch_all(
        "SELECT metadata_json FROM audit_log WHERE action = 'UNIT_UPDATE' AND entity_id = :id"
        " ORDER BY created_at",
        id=u0,
    )
    # The capacity in between says nothing of ministries.
    assert [
        {key: value for key, value in row["metadata_json"].items() if key.startswith("ministry")}
        for row in audit[1:]
    ] == [{}, {"ministry_from": "adventurers", "ministry_to": None}]
    assert await _unit_of(w["a2"]) == u0


async def _waiting(factory, label: str, w: dict, ministry: str, invitation_id: str) -> dict:
    """Somebody who used that invitation and waits for the club's approval."""
    person = await verified(factory, label)
    membership_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_memberships"
        " (id, user_id, club_id, role, status, source, invitation_id, ministry_id)"
        " VALUES (:id, :user, :club, 'STUDENT', 'PENDING_APPROVAL', 'INVITATION', :invitation,"
        "  (SELECT id FROM ministries WHERE slug = :ministry))",
        id=membership_id,
        user=uuid.UUID(person["id"]),
        club=uuid.UUID(w["club"]["id"]),
        invitation=uuid.UUID(invitation_id),
        ministry=ministry,
    )
    return {**person, "membership_id": str(membership_id)}


async def test_an_invitation_unit_that_no_longer_fits(client, factory, mails):  # noqa: F811
    w = await world(factory, "invited")
    invitation = await _call(
        client, w, "director", "POST", "/invitations", {"role": "STUDENT", "unit_id": w["u0"]}
    )
    assert invitation.status_code == 201, invitation.text
    invitation_id = invitation.json()["invitation"]["id"]
    given = await _patch(client, w, "director", w["u0"], ministry="adventurers")
    assert _slug(given) == "adventurers"

    for ministry, expected in (("pathfinders", None), ("adventurers", w["u0"])):
        person = await _waiting(factory, f"invited-{ministry}", w, ministry, invitation_id)
        approved = await _call(
            client, w, "director", "POST", f"/requests/{person['membership_id']}/approve", {}
        )
        assert approved.status_code == 200, approved.text
        mine = await client.get("/api/v1/memberships/me", headers=person["headers"])
        active = mine.json()["active"]
        assert active["status"] == "ACTIVE"
        assert (active["unit"]["id"] if active["unit"] else None) == expected


async def test_units_without_ministry_work_as_before(client, factory):
    """The rest of this promise is `test_units.py`, which knows nothing of ministries."""
    bare = await club_with(factory, "plain-bare", [])
    one = await club_with(factory, "plain-one", TWO[:1])
    # In a club of one ministry, a director who has it still reaches the whole club.
    own = await staff(factory, "plain-own", one, "CLUB_DIRECTOR", TWO[0])
    other = await staff(factory, "plain-student", one, "STUDENT")
    for w in ({"club": bare, "actor": bare["director"]}, {"club": one, "actor": own}):
        created = await _create(client, w, "actor", "Zorros")
        assert _slug(created, 201) is None
        unit_id = created.json()["id"]
        assert _slug(await _patch(client, w, "actor", unit_id, capacity=5)) is None
        assert _slug(await _lead(client, w, "actor", unit_id, None)) is None
        assert (await _listed(client, w, "actor"))[unit_id]["ministry"] is None
    w = {"club": one, "actor": own}
    assert (await _enter(client, w, "actor", other, unit_id)).status_code == 200
    with_ministry = await unit(factory, "plain-with", one, TWO[0])
    assert with_ministry in await _listed(client, w, "actor")
