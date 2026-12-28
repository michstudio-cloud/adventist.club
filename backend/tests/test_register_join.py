"""Registering with the club one wants to enter (C2): the intent is stored, nobody is told."""

import uuid
from datetime import date

import pytest

from tests.conftest import DEFAULT_PASSWORD, fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute, mails  # noqa: F401

pytestmark = requires_db
factory = module_factory("regjoin")

REGISTER = "/api/v1/auth/register"
CLUBS = "/api/v1/clubs"

ADULT_BIRTH_DATE = date(1990, 5, 4).isoformat()
MINOR_BIRTH_DATE = date(2014, 5, 4).isoformat()
TWO = ["pathfinders", "adventurers"]


async def _register(client, factory, label, join=None, **extra):
    payload = {
        "email": factory.email(label),
        "password": DEFAULT_PASSWORD,
        "name": factory.name(label),
        **extra,
    }
    if join is not None:
        payload["join"] = join
        payload.setdefault("birth_date", ADULT_BIRTH_DATE)
    return await client.post(REGISTER, json=payload)


def _join(club: dict, **extra) -> dict:
    return {"club_id": club["id"], **extra}


async def _account(factory, label):
    return await fetch_one(
        "SELECT id, role, organization_id, birth_date, is_minor FROM users WHERE email = :e", e=factory.email(label)
    )


async def _intent(user_id):
    return await fetch_one(
        "SELECT i.club_id, m.slug AS ministry, i.requested_post, i.guardian_email, i.message"
        " FROM signup_join_intents i LEFT JOIN ministries m ON m.id = i.ministry_id"
        " WHERE i.user_id = :u",
        u=uuid.UUID(str(user_id)),
    )


async def _audit_actions(user_id) -> list[str]:
    rows = await fetch_all("SELECT action FROM audit_log WHERE entity_id = :i", i=str(user_id))
    return [row["action"] for row in rows]


async def _refused(response, factory, label, status_code: int, code: str) -> None:
    """The refusal is the code alone, and no account is left behind."""
    assert response.status_code == status_code, response.text
    assert response.json() == {"detail": code}
    assert await _account(factory, label) is None


async def test_the_intent_is_saved_with_the_account(client, factory, mails):
    club = await club_with(factory, "saved", TWO)

    response = await _register(
        client,
        factory,
        "saved-new",
        _join(club, ministry="adventurers", post="COUNSELOR", message="  Quiero   servir  "),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["join"] == {
        "club_id": club["id"],
        "club_name": factory.name("saved"),
        "status": "AWAITING_VERIFICATION",
    }
    assert body["membership"] is None

    account = await _account(factory, "saved-new")
    assert (account["role"], account["organization_id"]) == ("STUDENT", None)
    intent = await _intent(body["id"])
    assert str(intent["club_id"]) == club["id"]
    assert intent["ministry"] == "adventurers"
    assert intent["requested_post"] == "COUNSELOR"
    assert intent["message"] == "Quiero servir"

    actions = await _audit_actions(body["id"])
    assert "REGISTER" in actions and "SIGNUP_JOIN_INTENT" in actions
    audit = await fetch_one(
        "SELECT entity_type, metadata_json FROM audit_log"
        " WHERE entity_id = :i AND action = 'SIGNUP_JOIN_INTENT'",
        i=body["id"],
    )
    assert audit["entity_type"] == "USER"
    assert audit["metadata_json"] == {
        "club_id": club["id"],
        "ministry": "adventurers",
        "post": "COUNSELOR",
    }


async def test_an_instructor_who_comes_to_serve(client, factory):
    club = await club_with(factory, "instructor", TWO)

    response = await _register(
        client,
        factory,
        "instructor-new",
        _join(club, ministry="pathfinders", post="INSTRUCTOR"),
        role="INSTRUCTOR",
    )
    assert response.status_code == 201, response.text
    account = await _account(factory, "instructor-new")
    assert (account["role"], account["organization_id"]) == ("INSTRUCTOR", None)
    intent = await _intent(response.json()["id"])
    assert str(intent["club_id"]) == club["id"]
    assert (intent["ministry"], intent["requested_post"]) == ("pathfinders", "INSTRUCTOR")


async def test_without_join_nothing_changes(client, factory):
    response = await _register(client, factory, "plain-new")
    assert response.status_code == 201, response.text
    assert response.json()["join"] is None
    assert await _intent(response.json()["id"]) is None


async def test_registering_with_join_tells_nobody_yet(client, factory, mails):
    club = await club_with(factory, "quiet", ["pathfinders"])
    guardian = factory.email("quiet-guardian")

    response = await _register(
        client,
        factory,
        "quiet-minor",
        _join(club),
        birth_date=MINOR_BIRTH_DATE,
        guardian_email=guardian.upper(),
    )
    assert response.status_code == 201, response.text
    user_id = response.json()["id"]
    assert (await _intent(user_id))["guardian_email"] == guardian

    assert mails == []
    assert (
        await fetch_all(
            "SELECT 1 FROM club_memberships WHERE user_id = :u", u=uuid.UUID(user_id)
        )
        == []
    )
    assert await fetch_all("SELECT 1 FROM notification_log WHERE email = :e", e=guardian) == []
    queue = await client.get(
        f"{CLUBS}/{club['id']}/requests", headers=club["director"]["headers"]
    )
    assert queue.status_code == 200, queue.text
    assert queue.json() == []


@pytest.mark.parametrize(
    "case,extra",
    [
        ("guardian-role", {"role": "PARENT_GUARDIAN"}),
        ("director-role", {"role": "CLUB_DIRECTOR"}),
        ("invitation", {"invitation_token": "not-a-real-token"}),
        (
            "new-club",
            {"club": {"name": "Club", "church_name": "Iglesia", "association_id": str(uuid.uuid4())}},
        ),
        ("club-director", {"club_director_request": {"club_id": str(uuid.uuid4())}}),
        ("event-director", {"event_director_request": {"registration_id": str(uuid.uuid4())}}),
    ],
)
async def test_join_not_allowed(client, factory, case, extra):
    club = await club_with(factory, f"notallowed-{case}", [])
    label = f"notallowed-{case}-new"

    response = await _register(client, factory, label, _join(club), **extra)
    await _refused(response, factory, label, 422, "join_not_allowed")


@pytest.mark.parametrize("case", ["unknown", "association", "inactive"])
async def test_club_not_found(client, factory, case):
    if case == "unknown":
        club = {"id": str(uuid.uuid4())}
    elif case == "association":
        club = await factory.org("notfound-association", "association")
    else:
        club = await factory.org("notfound-inactive", "club")
        await execute(
            "UPDATE organizations SET status = 'inactive' WHERE id = :c", c=uuid.UUID(club["id"])
        )
    label = f"notfound-{case}-new"

    response = await _register(client, factory, label, _join(club))
    await _refused(response, factory, label, 404, "club_not_found")


async def test_club_closed(client, factory):
    club = await club_with(factory, "closed", [])
    await execute(
        "UPDATE organizations SET metadata_json = jsonb_build_object('profile',"
        " jsonb_build_object('accepts_requests', false)) WHERE id = :c",
        c=uuid.UUID(club["id"]),
    )

    response = await _register(client, factory, "closed-new", _join(club))
    await _refused(response, factory, "closed-new", 409, "club_closed")


async def test_ministry_not_in_club(client, factory):
    club = await club_with(factory, "foreign", ["pathfinders"])

    response = await _register(client, factory, "foreign-new", _join(club, ministry="adventurers"))
    await _refused(response, factory, "foreign-new", 422, "ministry_not_in_club")


@pytest.mark.parametrize("case,extra", [("null", {"ministry": None}), ("absent", {})])
async def test_ministry_required(client, factory, case, extra):
    club = await club_with(factory, f"required-{case}", TWO)
    label = f"required-{case}-new"

    response = await _register(client, factory, label, _join(club, **extra))
    await _refused(response, factory, label, 422, "ministry_required")


async def test_the_only_ministry_is_taken(client, factory):
    club = await club_with(factory, "only", ["adventurers"])

    response = await _register(client, factory, "only-new", _join(club))
    assert response.status_code == 201, response.text
    assert (await _intent(response.json()["id"]))["ministry"] == "adventurers"


@pytest.mark.parametrize(
    "case,extra",
    [("declared", {"is_minor": True}), ("birth-date", {"birth_date": MINOR_BIRTH_DATE})],
)
async def test_post_not_for_minors(client, factory, case, extra):
    club = await club_with(factory, f"minorpost-{case}", [])
    label = f"minorpost-{case}-new"

    response = await _register(
        client,
        factory,
        label,
        _join(club, post="INSTRUCTOR"),
        guardian_email=factory.email(f"{label}-guardian"),
        **extra,
    )
    await _refused(response, factory, label, 422, "post_not_for_minors")


@pytest.mark.parametrize(
    "case,extra",
    [
        ("declared", {"is_minor": True}),
        # The date decides, whatever the box says.
        ("birth-date", {"is_minor": False, "birth_date": MINOR_BIRTH_DATE}),
    ],
)
async def test_guardian_email_required(client, factory, case, extra):
    club = await club_with(factory, f"noguardian-{case}", [])
    label = f"noguardian-{case}-new"

    response = await _register(client, factory, label, _join(club), **extra)
    await _refused(response, factory, label, 422, "guardian_email_required")


@pytest.mark.parametrize("extra", [{}, {"is_minor": True}])
async def test_birth_date_required(client, factory, extra):
    """Before the ministry, which is missing too; a declared minor needs the date as well."""
    label = f"nodate-{len(extra)}"
    club = await club_with(factory, label, TWO)

    response = await _register(
        client, factory, f"{label}-new", _join(club, post="OTHER"), birth_date=None, **extra
    )
    await _refused(response, factory, f"{label}-new", 422, "birth_date_required")


async def test_a_closed_club_answers_before_the_birth_date(client, factory):
    club = await club_with(factory, "nodate-closed", [])
    await execute(
        "UPDATE organizations SET metadata_json = jsonb_build_object('profile',"
        " jsonb_build_object('accepts_requests', false)) WHERE id = :c",
        c=uuid.UUID(club["id"]),
    )

    response = await _register(
        client, factory, "nodate-closed-new", _join(club), birth_date=None
    )
    await _refused(response, factory, "nodate-closed-new", 409, "club_closed")


async def test_an_adults_birth_date_is_kept(client, factory):
    club = await club_with(factory, "date", [])

    response = await _register(client, factory, "date-new", _join(club))
    assert response.status_code == 201, response.text
    account = await _account(factory, "date-new")
    assert (account["birth_date"].isoformat(), account["is_minor"]) == (ADULT_BIRTH_DATE, False)
    assert await _intent(response.json()["id"]) is not None


async def test_an_adults_guardian_email_is_not_kept(client, factory):
    club = await club_with(factory, "adult", [])

    response = await _register(
        client,
        factory,
        "adult-new",
        _join(club),
        guardian_email=factory.email("adult-guardian"),
    )
    assert response.status_code == 201, response.text
    assert (await _intent(response.json()["id"]))["guardian_email"] is None


async def test_old_intents_of_others_are_purged(client, factory):
    club = await club_with(factory, "purge", [])
    ids = {}
    for label in ("purge-old", "purge-recent"):
        response = await _register(client, factory, label, _join(club))
        assert response.status_code == 201, response.text
        ids[label] = response.json()["id"]
    for label, days in (("purge-old", 31), ("purge-recent", 29)):
        await execute(
            "UPDATE signup_join_intents SET created_at = now() - make_interval(days => :d)"
            " WHERE user_id = :u",
            d=days,
            u=uuid.UUID(ids[label]),
        )

    response = await _register(client, factory, "purge-next", _join(club))
    assert response.status_code == 201, response.text
    assert await _intent(ids["purge-old"]) is None
    assert await _intent(ids["purge-recent"]) is not None
    assert await _intent(response.json()["id"]) is not None
