"""Club invitations with a ministry (D7): where one is born, who invites a direction, and what
accepting one does to somebody who is already in the club."""
import asyncio
import uuid

import pytest

from app.db import SessionLocal
from app.models import User
from app.services import email as email_service
from app.services import memberships as membership_service
from tests.conftest import DEFAULT_PASSWORD, fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute, verified
from tests.reach_helpers import staff, world

factory = module_factory("ministryinvitations")

pytestmark = [requires_db, pytest.mark.usefixtures("mails")]

ACCEPT = "/api/v1/memberships/invitations/accept"
PREVIEW = "/api/v1/memberships/invitations/preview"
REGISTER = "/api/v1/auth/register"
CLUB_WIDE_ONLY = "club_wide_only"
KIND_REQUIRED = "director_kind_required"
NEEDS_MINISTRIES = "ministry_direction_needs_ministries"
NOT_IN_CLUB = "ministry_not_in_club"
NOT_FOUND = "Invitación no encontrada en este club"
NAMED_AND_SINGLE = (
    "Las invitaciones al personal del club son de un solo uso y necesitan el correo de la persona."
)
CANNOT_INVITE_DIRECTOR = "No puedes conceder el rol CLUB_DIRECTOR en este club."
INVALID = "Invitación no válida o vencida"
ALREADY_MEMBER = "Ya eres miembro de este club."
MINOR_ROLE = membership_service.MINOR_ROLE_DETAIL
NOT_OF_THIS_CLUB = "Esa unidad no es de este club o ya está archivada."
TOO_MANY = "El club ya tiene 20 invitaciones vigentes; revoca alguna antes de crear otra."
JA = {"role": "CLUB_DIRECTOR", "post": "DIRECTOR_JA"}


@pytest.fixture
def mails(monkeypatch):
    """The invitation mails: whom to, and what they say besides the club and the role."""
    sent = []

    async def invitation(to, club_name, role, link, inviter_name, **extra):
        sent.append({"to": to, "role": role, **extra})
        return True

    monkeypatch.setattr(email_service, "send_club_invitation_email", invitation)
    return sent


async def _call(client, club: dict, actor: dict, method: str, tail: str = "", body=None):
    return await client.request(
        method,
        f"/api/v1/clubs/{club['id']}/invitations{tail}",
        json=body,
        headers=actor["headers"],
    )


async def _post(client, club, actor, **body):
    return await _call(client, club, actor, "POST", body=body)


async def _invite(client, club, actor, **body) -> dict:
    response = await _post(client, club, actor, **body)
    assert response.status_code == 201, response.text
    return response.json()


async def _accept(client, person, invited: dict, **body):
    return await client.post(
        ACCEPT, json={"token": invited["token"], **body}, headers=person["headers"]
    )


def _refused(response, status: int, detail: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["detail"] == detail


def _ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


def _slug(invited: dict) -> str | None:
    ministry = invited["invitation"]["ministry"]
    return ministry["slug"] if ministry else None


async def _uses(invited: dict) -> int:
    row = await fetch_one(
        "SELECT uses FROM club_invitations WHERE id = :id",
        id=uuid.UUID(invited["invitation"]["id"]),
    )
    return row["uses"]


async def _row(membership_id: str) -> dict:
    return dict(
        await fetch_one("SELECT * FROM club_memberships WHERE id = :id", id=uuid.UUID(membership_id))
    )


async def _account(person: dict) -> dict:
    row = await fetch_one(
        "SELECT role, organization_id::text AS org, club_approval AS approval,"
        " club_approval_via AS via FROM users WHERE id = :id",
        id=uuid.UUID(person["id"]),
    )
    return dict(row)


async def _audits(action: str, entity_id: str) -> list[dict]:
    rows = await fetch_all(
        "SELECT user_id::text AS actor, metadata_json AS metadata FROM audit_log"
        " WHERE action = :a AND entity_id = :e ORDER BY created_at",
        a=action,
        e=entity_id,
    )
    return [dict(row) for row in rows]


async def _open_titles(membership_id: str) -> list[str]:
    rows = await fetch_all(
        "SELECT title FROM club_officers WHERE membership_id = :id AND until IS NULL",
        id=uuid.UUID(membership_id),
    )
    return [row["title"] for row in rows]


async def _roster(client, club, actor) -> set[str]:
    response = await client.get(f"/api/v1/clubs/{club['id']}/members", headers=actor["headers"])
    assert response.status_code == 200, response.text
    return {row["user_id"] for row in response.json()}


async def _drop_ministry(club: dict, slug: str) -> None:
    await execute(
        "DELETE FROM organization_ministries WHERE organization_id = :c"
        " AND ministry_id = (SELECT id FROM ministries WHERE slug = :s)",
        c=uuid.UUID(club["id"]),
        s=slug,
    )


async def _full(factory, label: str) -> dict:
    """`world` under an association, plus `ja` (a second direction without ministry) and
    `admin` (an ADMIN_ASSOCIATION above the club)."""
    association = await factory.org(f"{label}-assoc", "association")
    w = await world(factory, label, association)
    return {
        **w,
        "ja": await staff(factory, f"{label}-ja", w["club"], "CLUB_DIRECTOR"),
        "admin": await factory.user(f"{label}-admin", "ADMIN_ASSOCIATION", association["id"]),
    }


# ----------------------------------------------------------------------------
# Creating
# ----------------------------------------------------------------------------
async def test_an_invitation_is_born_in_the_inviters_ministry(client, factory):
    w = await world(factory, "born")
    club = w["club"]
    for actor in (w["dir_a"], w["sec_a"]):
        assert _slug(await _invite(client, club, actor, role="STUDENT")) == "adventurers"
        own = await _invite(client, club, actor, role="STUDENT", ministry="adventurers")
        assert _slug(own) == "adventurers"
        _refused(
            await _post(client, club, actor, role="STUDENT", ministry="pathfinders"),
            403,
            CLUB_WIDE_ONLY,
        )
    assert _slug(await _invite(client, club, w["director"], role="STUDENT")) is None
    named = await _invite(client, club, w["director"], role="STUDENT", ministry="pathfinders")
    assert _slug(named) == "pathfinders"
    for slug in ("master-guides", "no-such-ministry"):
        _refused(
            await _post(client, club, w["director"], role="STUDENT", ministry=slug), 422, NOT_IN_CLUB
        )


async def test_inviting_a_director(client, factory):
    w = await world(factory, "invdir")
    club, director = w["club"], w["director"]
    email = factory.email("invdir-guest")
    base = {"role": "CLUB_DIRECTOR", "email": email}

    of_ministry = (await _invite(client, club, director, **base, ministry="adventurers"))["invitation"]
    assert of_ministry["ministry"]["slug"] == "adventurers" and of_ministry["post"] is None
    of_ja = (await _invite(client, club, director, **base, post="DIRECTOR_JA"))["invitation"]
    assert of_ja["ministry"] is None and of_ja["post"] == "DIRECTOR_JA"
    created = await _audits("INVITATION_CREATE", of_ministry["id"])
    assert (created[0]["metadata"]["ministry"], created[0]["metadata"]["post"]) == ("adventurers", None)
    created = await _audits("INVITATION_CREATE", of_ja["id"])
    assert (created[0]["metadata"]["ministry"], created[0]["metadata"]["post"]) == (None, "DIRECTOR_JA")

    _refused(await _post(client, club, director, **base), 422, KIND_REQUIRED)
    _refused(
        await _post(client, club, director, **base, ministry="adventurers", post="DIRECTOR_JA"),
        422,
        KIND_REQUIRED,
    )
    for kind in ({"ministry": "adventurers"}, {"post": "DIRECTOR_JA"}):
        _refused(
            await _post(client, club, director, role="CLUB_DIRECTOR", **kind), 422, NAMED_AND_SINGLE
        )
        refused = await _post(client, club, director, **base, **kind, max_uses=2)
        assert refused.status_code == 422, refused.text
    for body in ({"role": "COUNSELOR", "email": email}, {"role": "STUDENT"}):
        _refused(
            await _post(client, club, director, **body, post="DIRECTOR_JA"),
            422,
            "post_only_for_director",
        )

    single = await club_with(factory, "invdir-single", ["adventurers"])
    _refused(
        await _post(client, single, single["director"], **base, ministry="adventurers"),
        422,
        NEEDS_MINISTRIES,
    )
    await _invite(client, single, single["director"], **base, post="DIRECTOR_JA")


async def test_who_invites_a_director(client, factory):
    w = await _full(factory, "whoinv")
    club = w["club"]
    secretary = await staff(factory, "whoinv-sec", club, "CLUB_SECRETARY")
    single = await club_with(factory, "whoinv-single", ["adventurers"])
    lone = await staff(factory, "whoinv-lone", single, "CLUB_DIRECTOR", "adventurers")
    email = factory.email("whoinv-guest")
    kinds = ({"ministry": "adventurers"}, {"post": "DIRECTOR_JA"})
    for where, actor in ((club, w["sec_a"]), (club, secretary), (club, w["dir_a"]), (single, lone)):
        for kind in kinds:
            _refused(
                await _post(client, where, actor, role="CLUB_DIRECTOR", email=email, **kind),
                403,
                CANNOT_INVITE_DIRECTOR,
            )
    for actor in (w["admin"], w["ja"]):
        for kind in kinds:
            await _invite(client, club, actor, role="CLUB_DIRECTOR", email=email, **kind)


async def test_units_and_invitations_share_a_ministry(client, factory):
    w = await world(factory, "unitinv")
    club, director, dir_a = w["club"], w["director"], w["dir_a"]
    for body in ({"ministry": "adventurers", "unit_id": w["up"]}, {"unit_id": w["up"]}):
        _refused(
            await _post(client, club, director, role="STUDENT", **body), 409, "unit_ministry_mismatch"
        )
    for unit_id in (w["u0"], w["ua"]):
        await _invite(
            client, club, director, role="STUDENT", ministry="adventurers", unit_id=unit_id
        )
    # Out of reach: the answer of a unit of another club.
    for unit_id in (w["up"], w["u0"]):
        _refused(
            await _post(client, club, dir_a, role="STUDENT", unit_id=unit_id), 400, NOT_OF_THIS_CLUB
        )
    invited = await _invite(client, club, dir_a, role="STUDENT", unit_id=w["ua"])
    person = await verified(factory, "unitinv-guest")
    joined = _ok(await _accept(client, person, invited))
    assert (joined["unit"]["id"], joined["ministry"]["slug"]) == (w["ua"], "adventurers")


async def test_the_limit_counts_per_ministry(client, factory):
    w = await world(factory, "limit")
    club, director = w["club"], w["director"]
    for _ in range(20):
        await _invite(client, club, director, role="STUDENT", ministry="adventurers")
    for actor in (director, w["dir_a"]):
        _refused(
            await _post(client, club, actor, role="STUDENT", ministry="adventurers"), 409, TOO_MANY
        )
    await _invite(client, club, director, role="STUDENT", ministry="pathfinders")
    await _invite(client, club, director, role="STUDENT")


# ----------------------------------------------------------------------------
# Accepting, from outside the club
# ----------------------------------------------------------------------------
async def test_accepting_makes_a_ministry_direction(client, factory):
    w = await world(factory, "newdir")
    club = w["club"]
    person = await verified(factory, "newdir-guest")
    invited = await _invite(
        client, club, w["director"],
        role="CLUB_DIRECTOR", email=person["email"], ministry="adventurers",
    )
    joined = _ok(await _accept(client, person, invited))
    assert (joined["role"], joined["status"]) == ("CLUB_DIRECTOR", "ACTIVE")
    assert joined["ministry"]["slug"] == "adventurers"
    # Named by the club: approved, without the grace of the administration (RA13).
    assert await _account(person) == {
        "role": "CLUB_DIRECTOR", "org": club["id"], "approval": "APPROVED", "via": "club"
    }
    named = [
        row for row in await _audits("CLUB_DIRECTOR_ASSIGN", club["id"])
        if row["metadata"]["director_id"] == person["id"]
    ]
    assert [(row["actor"], row["metadata"]["via"]) for row in named] == [
        (w["director"]["id"], "club_invitation")
    ]
    assert await _open_titles(joined["membership_id"]) == []
    adventurers = {w[key]["id"] for key in ("dir_a", "sec_a", "ins_a", "cou_a", "a1", "a2")}
    assert await _roster(client, club, person) == adventurers | {person["id"]}


async def test_accepting_makes_the_ja_direction(client, factory):
    w = await _full(factory, "newja")
    club = w["club"]
    # Also when the administration invites: a club invitation carries no grace.
    for label, inviter in (("one", w["director"]), ("two", w["admin"])):
        person = await verified(factory, f"newja-{label}")
        invited = await _invite(client, club, inviter, **JA, email=person["email"])
        joined = _ok(await _accept(client, person, invited))
        assert (joined["role"], joined["ministry"]) == ("CLUB_DIRECTOR", None)
        assert (await _account(person))["via"] == "club"
        assert await _open_titles(joined["membership_id"]) == ["DIRECTOR_JA"]
        roster = await _roster(client, club, person)
        assert {w[key]["id"] for key in ("director", "dir_a", "a1", "p1", "n1")} <= roster
    officers = await client.get(
        f"/api/v1/clubs/{club['id']}/officers", headers=w["director"]["headers"]
    )
    assert [row["title"] for row in _ok(officers)] == ["DIRECTOR_JA", "DIRECTOR_JA"]


async def test_a_director_of_another_club_cannot_accept(client, factory):
    w = await world(factory, "leads")
    other = await club_with(factory, "leads-elsewhere", [])
    for kind in ({"ministry": "adventurers"}, {"post": "DIRECTOR_JA"}):
        invited = await _invite(
            client, w["club"], w["director"],
            role="CLUB_DIRECTOR", email=other["director"]["email"], **kind,
        )
        refused = await _accept(client, other["director"], invited, confirm_transfer=True)
        _refused(refused, 409, "director_has_club")
        assert await _uses(invited) == 0
    assert (await _account(other["director"]))["org"] == other["id"]


async def test_a_minor_is_never_a_direction(client, factory):
    w = await world(factory, "minor")
    minor = await verified(factory, "minor-guest", is_minor=True)
    for body in (
        {"role": "CLUB_DIRECTOR", "ministry": "adventurers"}, JA, {"role": "COUNSELOR"},
    ):
        invited = await _invite(client, w["club"], w["director"], **body, email=minor["email"])
        refused = await _accept(client, minor, invited, guardian_email=factory.email("minor-g"))
        _refused(refused, 400, MINOR_ROLE)
        assert await _uses(invited) == 0


async def test_a_direction_only_of_a_ministry_the_club_still_has(client, factory):
    w = await world(factory, "dropped")
    club = w["club"]
    guest = await verified(factory, "dropped-guest")
    invited = [
        (person, await _invite(
            client, club, w["director"],
            role="CLUB_DIRECTOR", email=person["email"], ministry="adventurers",
        ))
        for person in (guest, w["a1"])
    ]
    await _drop_ministry(club, "adventurers")
    for person, link in invited:
        _refused(await _accept(client, person, link), 422, NEEDS_MINISTRIES)
        assert await _uses(link) == 0
    await execute(
        "INSERT INTO organization_ministries (organization_id, ministry_id, created_at)"
        " SELECT :c, id, now() FROM ministries WHERE slug = 'master-guides'",
        c=uuid.UUID(club["id"]),
    )
    for person, link in invited:
        _refused(await _accept(client, person, link), 422, NOT_IN_CLUB)
        assert await _uses(link) == 0


async def test_registering_with_a_direction_link(client, factory):
    w = await world(factory, "reg")
    club = w["club"]

    async def register(label: str, kind: dict, **body):
        email = factory.email(label)
        invited = await _invite(
            client, club, w["director"], role="CLUB_DIRECTOR", email=email, **kind
        )
        response = await client.post(
            REGISTER,
            json={
                "email": email, "password": DEFAULT_PASSWORD, "name": factory.name(label),
                "invitation_token": invited["token"], **body,
            },
        )
        return invited, response

    _, response = await register(
        "reg-adult", {"ministry": "adventurers"}, birth_date="1985-03-02"
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["role"], body["membership"]["role"]) == ("CLUB_DIRECTOR", "CLUB_DIRECTOR")
    assert "pending approval" not in body["message"]
    assert await _account(body) == {
        "role": "CLUB_DIRECTOR", "org": club["id"], "approval": "APPROVED", "via": "club"
    }
    row = await _row(body["membership"]["membership_id"])
    adventurers = await fetch_one("SELECT id FROM ministries WHERE slug = 'adventurers'")
    assert (row["status"], row["ministry_id"]) == ("ACTIVE", adventurers["id"])

    for label, kind in (("reg-minor-a", {"ministry": "adventurers"}), ("reg-minor-ja", {"post": "DIRECTOR_JA"})):
        invited, response = await register(
            label, kind, birth_date="2014-05-04", guardian_email=factory.email("reg-guardian")
        )
        _refused(response, 400, MINOR_ROLE)
        assert await _uses(invited) == 0
        left = await fetch_one(
            "SELECT count(*) AS n FROM users WHERE email = :e", e=factory.email(label)
        )
        assert left["n"] == 0


async def _patch_user(client, admin, person, **changes) -> None:
    _ok(await client.patch(
        f"/api/v1/users/{person['id']}", json=changes, headers=admin["headers"]
    ))


async def _lower(client, admin, person) -> None:
    await execute(  # what the administration asks of an instructor
        "UPDATE users SET child_protection_completed = true WHERE id = :id",
        id=uuid.UUID(person["id"]),
    )
    await _patch_user(client, admin, person, role="INSTRUCTOR")


async def _remove(client, master, person) -> None:
    await _patch_user(client, master, person, organization_id=None)


async def _suspend(client, admin, person) -> None:
    await execute(
        "UPDATE users SET status = 'SUSPENDED' WHERE id = :id", id=uuid.UUID(person["id"])
    )


async def _forget(client, admin, person) -> None:
    await execute(
        "UPDATE club_invitations SET created_by_id = NULL WHERE created_by_id = :id",
        id=uuid.UUID(person["id"]),
    )


async def _narrow(client, admin, person) -> None:
    """The administration gives them the ministry of adventurers."""
    row = await _row(person["membership_id"])
    _ok(await client.patch(
        f"/api/v1/clubs/{row['club_id']}/members/{person['membership_id']}/ministry",
        json={"ministry": "adventurers"},
        headers=admin["headers"],
    ))


async def _link_pair(client, factory, club, maker, label: str, **body) -> list[tuple]:
    """Two links alike: for somebody with an account, and for somebody without one."""
    guest = await verified(factory, label)
    newcomer = factory.email(f"{label}-new")
    return [
        (await _invite(client, club, maker, email=guest["email"], **body), guest, guest["email"]),
        (await _invite(client, club, maker, email=newcomer, **body), None, newcomer),
    ]


async def _use(client, invited, guest, email):
    """Accept with the account, or register without one."""
    if guest is not None:
        return await _accept(client, guest, invited)
    return await client.post(REGISTER, json={
        "email": email, "password": DEFAULT_PASSWORD, "name": email.split("@")[0],
        "invitation_token": invited["token"],
    })


async def _all_dead(client, links) -> None:
    for invited, guest, email in links:
        _refused(await client.post(PREVIEW, json={"token": invited["token"]}), 404, INVALID)
        _refused(await _use(client, invited, guest, email), 400 if guest is None else 404, INVALID)
        assert await _uses(invited) == 0
        accounts = await fetch_one("SELECT count(*) AS n FROM users WHERE email = :e", e=email)
        assert accounts["n"] == (0 if guest is None else 1)
        # They still count for the limit of 20 until somebody revokes them.
        await execute(
            "UPDATE club_invitations SET revoked_at = now() WHERE id = :id",
            id=uuid.UUID(invited["invitation"]["id"]),
        )


async def _all_alive(client, links) -> None:
    for invited, guest, email in links:
        _ok(await client.post(PREVIEW, json={"token": invited["token"]}))
        used = await _use(client, invited, guest, email)
        assert used.status_code == (201 if guest is None else 200), used.text
        assert await _uses(invited) == 1


async def test_a_direction_link_dies_with_its_makers_authority(client, factory):
    w = await _full(factory, "maker")
    club = w["club"]
    master = await factory.user("maker-master", "MASTER_GC")

    async def links_of(maker, label) -> list[tuple]:
        return [
            *await _link_pair(client, factory, club, maker, f"{label}-ministry",
                              role="CLUB_DIRECTOR", ministry="adventurers"),
            *await _link_pair(client, factory, club, maker, f"{label}-ja", **JA),
        ]

    for relieve in (_lower, _narrow, _remove, _suspend, _forget):
        label = f"maker{relieve.__name__}"
        maker = await staff(factory, label, club, "CLUB_DIRECTOR")
        links = await links_of(maker, label)
        links += await _link_pair(client, factory, club, maker, f"{label}-cou", role="COUNSELOR")
        await relieve(client, master, maker)
        await _all_dead(client, links)

    # The administration: without the role, and with the role but another field.
    elsewhere = await factory.org("maker-elsewhere", "association")
    changes = {
        "role": {"role": "STUDENT", "organization_id": None},
        "scope": {"organization_id": uuid.UUID(elsewhere["id"])},
    }
    for label, columns in changes.items():
        association = club["path"].split(".")[0]
        admin = await factory.user(
            f"maker-admin-{label}", "ADMIN_ASSOCIATION", str(uuid.UUID(association))
        )
        links = await links_of(admin, f"maker-admin-{label}-guest")
        assignments = ", ".join(f"{name} = :{name}" for name in columns)
        await execute(
            f"UPDATE users SET {assignments} WHERE id = :id", **columns, id=uuid.UUID(admin["id"])
        )
        await _all_dead(client, links)

    await _all_alive(client, await links_of(w["ja"], "maker-still"))


async def test_a_staff_link_dies_with_its_makers_authority(client, factory):
    w = await _full(factory, "staffmaker")
    club = w["club"]
    master = await factory.user("staffmaker-master", "MASTER_GC")

    for relieve in (_remove, _lower, _suspend):
        label = f"staffmaker{relieve.__name__}"
        maker = await staff(factory, label, club, "CLUB_DIRECTOR")
        links = [
            *await _link_pair(client, factory, club, maker, f"{label}-cou", role="COUNSELOR"),
            *await _link_pair(client, factory, club, maker, f"{label}-sec", role="CLUB_SECRETARY"),
        ]
        # A STUDENT link asks nothing of its maker.
        single = await _invite(client, club, maker, role="STUDENT")
        multiple = await _invite(client, club, maker, role="STUDENT", max_uses=5)
        await relieve(client, master, maker)
        await _all_dead(client, links)
        for link, expected in ((single, "ACTIVE"), (multiple, "PENDING_APPROVAL")):
            _ok(await client.post(PREVIEW, json={"token": link["token"]}))
            person = await verified(factory, f"{label}-{expected.lower()}")
            assert _ok(await _accept(client, person, link))["status"] == expected

    # Given a ministry since: only the links of that ministry are still theirs to make.
    maker = await staff(factory, "staffmaker-narrow", club, "CLUB_DIRECTOR")
    links = {
        slug: await _link_pair(client, factory, club, maker, f"staffmaker-{slug}",
                               role="COUNSELOR", ministry=slug)
        for slug in ("adventurers", "pathfinders", None)
    }
    await _narrow(client, master, maker)
    await _all_dead(client, [*links["pathfinders"], *links[None]])
    await _all_alive(client, links["adventurers"])


async def test_the_mail_names_the_direction(client, factory, mails):
    w = await world(factory, "mailed")
    email = factory.email("mailed-guest")
    for body in (
        {"role": "CLUB_DIRECTOR", "ministry": "adventurers"}, JA,
        {"role": "COUNSELOR", "ministry": "adventurers"},
    ):
        await _invite(client, w["club"], w["director"], **body, email=email)
    assert mails == [
        {"to": email, "role": "CLUB_DIRECTOR", "ministry_name": "Aventureros", "post": None},
        {"to": email, "role": "CLUB_DIRECTOR", "ministry_name": None, "post": "DIRECTOR_JA"},
        {"to": email, "role": "COUNSELOR"},
    ]


# ----------------------------------------------------------------------------
# Accepting, from inside the club
# ----------------------------------------------------------------------------
async def _refused_in_place(client, person: dict, invited: dict) -> None:
    before = await _row(person["membership_id"])
    account = await _account(person)
    for body in ({}, {"confirm_transfer": True}):
        _refused(await _accept(client, person, invited, **body), 409, ALREADY_MEMBER)
    assert await _uses(invited) == 0
    assert await _row(person["membership_id"]) == before
    assert await _account(person) == account


async def _changed_in_place(client, person: dict, invited: dict, role: str, ministry: str | None) -> dict:
    changed = _ok(await _accept(client, person, invited))
    assert changed["membership_id"] == person["membership_id"]
    assert (changed["role"], changed["status"]) == (role, "ACTIVE")
    assert (changed["ministry"] or {}).get("slug") == ministry
    assert await _uses(invited) == 1
    account = await _account(person)
    assert account["role"] == role
    if role == "CLUB_DIRECTOR":
        assert (account["approval"], account["via"]) == ("APPROVED", "club")
    return changed


async def test_accepting_while_already_a_member(client, factory):
    w = await _full(factory, "already")
    club, director, dir_a, p1, a2, ja = (
        w[key] for key in ("club", "director", "dir_a", "p1", "a2", "ja")
    )
    instructor = await staff(factory, "already-ins", club, "INSTRUCTOR")

    async def link(actor, person, **body):
        return await _invite(client, club, actor, email=person["email"], **body)

    # Refusals first: they leave the row as it was.
    await _refused_in_place(client, ja, await link(director, ja, **JA))
    await _refused_in_place(client, p1, await link(dir_a, p1, role="COUNSELOR"))
    await _refused_in_place(client, p1, await link(director, p1, role="STUDENT"))
    await _refused_in_place(client, director, await link(director, director, role="COUNSELOR"))
    of_ja = await link(ja, p1, role="COUNSELOR")
    await execute(
        "UPDATE club_memberships SET status = 'ENDED', ended_at = now(), end_reason = 'REMOVED'"
        " WHERE id = :id",
        id=uuid.UUID(ja["membership_id"]),
    )
    await execute(
        "UPDATE users SET organization_id = NULL, role = 'STUDENT' WHERE id = :id",
        id=uuid.UUID(ja["id"]),
    )
    await _refused_in_place(client, p1, of_ja)

    invited = await link(director, p1, role="COUNSELOR", ministry="adventurers")
    await _changed_in_place(client, p1, invited, "COUNSELOR", "adventurers")
    extra = {
        "club_id": club["id"], "invitation_id": invited["invitation"]["id"], "accepted_by": p1["id"]
    }
    assert await _audits("MEMBERSHIP_ROLE_CHANGE", p1["membership_id"]) == [
        {"actor": director["id"], "metadata": {**extra, "from": "STUDENT", "to": "COUNSELOR"}}
    ]
    assert await _audits("MEMBERSHIP_MINISTRY", p1["membership_id"]) == [
        {"actor": director["id"], "metadata": {**extra, "from": "pathfinders", "to": "adventurers"}}
    ]
    # They left the unit of the other ministry, and the link is spent.
    assert (await _row(p1["membership_id"]))["unit_id"] is None
    assert (await _accept(client, p1, invited)).status_code == 404

    invited = await link(director, instructor, role="CLUB_DIRECTOR", ministry="adventurers")
    await _changed_in_place(client, instructor, invited, "CLUB_DIRECTOR", "adventurers")

    invited = await link(dir_a, a2, role="COUNSELOR")
    await _changed_in_place(client, a2, invited, "COUNSELOR", "adventurers")

    invited = await link(director, dir_a, **JA)
    await _changed_in_place(client, dir_a, invited, "CLUB_DIRECTOR", None)
    assert await _open_titles(dir_a["membership_id"]) == ["DIRECTOR_JA"]


async def test_the_only_club_direction_is_never_given_a_ministry_by_a_link(client, factory):
    w = await _full(factory, "onlydir")
    club, director = w["club"], w["director"]
    await execute(
        "UPDATE club_memberships SET status = 'ENDED', ended_at = now() WHERE id = :id",
        id=uuid.UUID(w["ja"]["membership_id"]),
    )
    invited = await _invite(
        client, club, w["admin"],
        role="CLUB_DIRECTOR", email=director["email"], ministry="adventurers",
    )
    await _refused_in_place(client, director, invited)


async def test_an_in_place_change_the_inviter_could_not_make_by_hand(client, factory):
    w = await _full(factory, "byhand")
    club, director, admin = w["club"], w["director"], w["admin"]

    async def link(actor, person, where=club, **body):
        return await _invite(client, where, actor, email=person["email"], **body)

    # A minor who is a member keeps STUDENT.
    await execute("UPDATE users SET is_minor = true WHERE id = :id", id=uuid.UUID(w["a1"]["id"]))
    await _refused_in_place(client, w["a1"], await link(director, w["a1"], role="COUNSELOR"))

    # An inviter whose account is suspended.
    suspended = await link(admin, w["n1"], role="COUNSELOR")
    await execute("UPDATE users SET status = 'SUSPENDED' WHERE id = :id", id=uuid.UUID(admin["id"]))
    await _refused_in_place(client, w["n1"], suspended)

    # A ministry the club no longer has.
    gone = await link(director, w["n1"], role="COUNSELOR", ministry="adventurers")
    await _drop_ministry(club, "adventurers")
    await _refused_in_place(client, w["n1"], gone)

    # A direction with a ministry sees a one-ministry club whole, but moves no staff (D5), and
    # its link would leave this instructor without a ministry.
    single = await club_with(factory, "byhand-single", ["adventurers"])
    lone = await staff(factory, "byhand-lone", single, "CLUB_DIRECTOR", "adventurers")
    ins = await staff(factory, "byhand-ins", single, "INSTRUCTOR", "adventurers")
    await _refused_in_place(client, ins, await link(lone, ins, single, role="COUNSELOR"))
    invited = await link(lone, ins, single, role="COUNSELOR", ministry="adventurers")
    await _changed_in_place(client, ins, invited, "COUNSELOR", "adventurers")


async def test_whoever_left_while_the_acceptance_waited_joins_anew(client, factory):
    w = await world(factory, "waited")
    a2 = w["a2"]
    invited = await _invite(
        client, w["club"], w["director"],
        role="CLUB_DIRECTOR", email=a2["email"], ministry="adventurers",
    )
    async with SessionLocal() as db:
        member = await db.get(User, uuid.UUID(a2["id"]))
        await membership_service.leave(db, member)
        waiting = asyncio.create_task(_accept(client, a2, invited))
        await asyncio.sleep(0.3)
        assert not waiting.done()
        await db.commit()
    joined = _ok(await waiting)
    assert joined["membership_id"] != a2["membership_id"]
    assert (await _row(a2["membership_id"]))["status"] == "ENDED"
    assert await _account(a2) == {
        "role": "CLUB_DIRECTOR", "org": w["club"]["id"], "approval": "APPROVED", "via": "club"
    }


async def test_a_link_made_before_the_inviter_was_narrowed(client, factory):
    """The reach is that of today, not that of the day the link was made."""
    w = await world(factory, "narrowed")
    club, director = w["club"], w["director"]
    second = await staff(factory, "narrowed-second", club, "CLUB_DIRECTOR")
    invited = await _invite(
        client, club, second, role="COUNSELOR", email=w["p1"]["email"], ministry="pathfinders"
    )
    named = await _invite(
        client, club, second,
        role="CLUB_DIRECTOR", email=w["a2"]["email"], ministry="adventurers",
    )
    await execute(
        "UPDATE club_memberships SET ministry_id = (SELECT id FROM ministries"
        " WHERE slug = 'adventurers') WHERE id = :id",
        id=uuid.UUID(second["membership_id"]),
    )
    await _refused_in_place(client, w["p1"], invited)
    await _refused_in_place(client, w["a2"], named)
    again = await _invite(
        client, club, director, role="COUNSELOR", email=w["p1"]["email"], ministry="pathfinders"
    )
    await _changed_in_place(client, w["p1"], again, "COUNSELOR", "pathfinders")


# ----------------------------------------------------------------------------
# Listing, revoking, renewing, previewing
# ----------------------------------------------------------------------------
async def test_listing_revoking_and_renewing_follow_the_reach(client, factory):
    w = await world(factory, "follow")
    club, director, dir_a = w["club"], w["director"], w["dir_a"]
    links = {
        slug: await _invite(client, club, director, role="STUDENT", max_uses=5, ministry=slug)
        for slug in ("adventurers", "pathfinders", None)
    }
    ids = {slug: link["invitation"]["id"] for slug, link in links.items()}

    for actor in (dir_a, w["sec_a"]):
        listed = _ok(await _call(client, club, actor, "GET"))
        assert [(row["id"], row["ministry"]["slug"]) for row in listed] == [
            (ids["adventurers"], "adventurers")
        ]
        for slug in ("pathfinders", None):
            _refused(await _call(client, club, actor, "DELETE", f"/{ids[slug]}"), 404, NOT_FOUND)
            _refused(
                await _call(client, club, actor, "POST", f"/{ids[slug]}/renew"), 404, NOT_FOUND
            )
    listed = _ok(await _call(client, club, director, "GET"))
    assert {row["id"] for row in listed} == set(ids.values())
    assert {row["state"] for row in listed} == {"ACTIVE"}

    for actor, slug in ((dir_a, "adventurers"), (director, "pathfinders"), (director, None)):
        renewed = await _call(client, club, actor, "POST", f"/{ids[slug]}/renew")
        assert renewed.status_code == 201, renewed.text
        assert _slug(renewed.json()) == slug
        ids[slug] = renewed.json()["invitation"]["id"]
    dropped = await _call(client, club, dir_a, "DELETE", f"/{ids['adventurers']}")
    assert dropped.status_code == 204, dropped.text

    # In reach, but a direction is not theirs to touch.
    named = await _invite(
        client, club, director,
        role="CLUB_DIRECTOR", email=factory.email("follow-guest"), ministry="adventurers",
    )
    for actor in (dir_a, w["sec_a"]):
        refused = await _call(client, club, actor, "DELETE", f"/{named['invitation']['id']}")
        assert refused.status_code == 403, refused.text


async def test_the_preview_names_ministry_and_post(client, factory):
    w = await world(factory, "preview")
    email = factory.email("preview-guest")

    async def preview(**body) -> dict:
        invited = await _invite(client, w["club"], w["director"], **body)
        return _ok(await client.post(PREVIEW, json={"token": invited["token"]}))

    adventurers = await fetch_one("SELECT id::text AS id, slug, name FROM ministries WHERE slug = 'adventurers'")
    seen = await preview(role="CLUB_DIRECTOR", email=email, ministry="adventurers")
    assert (seen["ministry"], seen["post"]) == (dict(adventurers), None)
    seen = await preview(**JA, email=email)
    assert (seen["ministry"], seen["post"]) == (None, "DIRECTOR_JA")
    seen = await preview(role="STUDENT")
    assert (seen["ministry"], seen["post"]) == (None, None)


async def test_a_body_without_the_new_keys_works_as_before(client, factory):
    w = await world(factory, "asbefore")
    person = await verified(factory, "asbefore-guest")
    invited = await _invite(client, w["club"], w["director"], role="STUDENT")
    joined = _ok(await _accept(client, person, invited))
    assert (joined["role"], joined["ministry"]) == ("STUDENT", None)
    assert (await _account(person))["approval"] is None
