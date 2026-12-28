"""Verifying the e-mail turns the sign-up intent into a join request (C3)."""

import asyncio
import uuid
from datetime import date

import pytest
from sqlalchemy import text

from app.services import memberships as membership_service
from app.services import notifications
from tests.conftest import DEFAULT_PASSWORD, fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute, mails  # noqa: F401

pytestmark = requires_db
factory = module_factory("verjoin")

AUTH = "/api/v1/auth"
CLUBS = "/api/v1/clubs"

ADULT_BIRTH_DATE = date(1990, 5, 4).isoformat()
MINOR_BIRTH_DATE = date(2014, 5, 4).isoformat()
TWO = ["pathfinders", "adventurers"]
ENDPOINTS = ["code", "link"]


async def _register(client, factory, label, club=None, join=None, **extra) -> dict:
    """A new account through the API; with `club`, asking to enter it."""
    payload = {
        "email": factory.email(label),
        "password": DEFAULT_PASSWORD,
        "name": factory.name(label),
        **extra,
    }
    if club is not None:
        payload["join"] = {"club_id": club["id"], **(join or {})}
        payload.setdefault("birth_date", ADULT_BIRTH_DATE)
    response = await client.post(f"{AUTH}/register", json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    token = await fetch_one(
        "SELECT token, code FROM email_verifications"
        " WHERE user_id = :u AND type = 'email_verification'",
        u=uuid.UUID(body["id"]),
    )
    return {
        "id": uuid.UUID(body["id"]),
        "headers": {"Authorization": f"Bearer {body['access_token']}"},
        "token": token["token"],
        "code": token["code"],
    }


async def _verify(client, account: dict, endpoint: str = "link"):
    if endpoint == "code":
        return await client.post(
            f"{AUTH}/verify-email", json={"code": account["code"]}, headers=account["headers"]
        )
    return await client.post(f"{AUTH}/verify-email-link", json={"token": account["token"]})


async def _verified_join(client, account: dict, endpoint: str = "link") -> dict | None:
    """Verify, check what holds whatever became of the request, and return `join`."""
    response = await _verify(client, account, endpoint)
    assert response.status_code == 200, response.text
    await _assert_verified_and_consumed(account)
    return response.json()["join"]


async def _assert_verified_and_consumed(account: dict) -> None:
    user = await fetch_one(
        "SELECT verification_status FROM users WHERE id = :u", u=account["id"]
    )
    assert user["verification_status"] == "VERIFIED"
    assert (
        await fetch_all("SELECT 1 FROM signup_join_intents WHERE user_id = :u", u=account["id"])
        == []
    )


async def _memberships(account: dict) -> list:
    return await fetch_all(
        "SELECT id, club_id, status, source, ministry_id, requested_post, message"
        " FROM club_memberships WHERE user_id = :u",
        u=account["id"],
    )


async def _membership_in(user_id, club: dict, status: str, **columns) -> None:
    """A membership row written directly: the state the person was in when they verified."""
    values = {"role": "STUDENT", "source": "REQUEST", **columns}
    names = ", ".join(values)
    params = ", ".join(f":{name}" for name in values)
    await execute(
        f"INSERT INTO club_memberships (id, user_id, club_id, status, {names})"
        f" VALUES (gen_random_uuid(), :u, :c, :s, {params})",
        u=user_id,
        c=uuid.UUID(club["id"]),
        s=status,
        **values,
    )


async def _failure_audit(account: dict) -> list:
    rows = await fetch_all(
        "SELECT entity_type, metadata_json FROM audit_log"
        " WHERE entity_id = :i AND action = 'SIGNUP_JOIN_FAILED'",
        i=str(account["id"]),
    )
    return [(row["entity_type"], row["metadata_json"]) for row in rows]


def _failed(factory, label: str, club: dict, reason: str) -> dict:
    return {
        "club_id": club["id"],
        "club_name": factory.name(label),
        "membership_id": None,
        "status": "FAILED",
        "reason": reason,
    }


async def _assert_refused(client, factory, account, label, club, reason, endpoint="link"):
    join = await _verified_join(client, account, endpoint)
    assert join == _failed(factory, label, club, reason)
    assert await _failure_audit(account) == [("USER", {"club_id": club["id"], "reason": reason})]


@pytest.mark.parametrize("endpoint", ENDPOINTS)
async def test_verifying_makes_the_request(client, factory, mails, endpoint):
    label = f"made-{endpoint}"
    club = await club_with(factory, label, TWO)
    account = await _register(
        client,
        factory,
        f"{label}-new",
        club,
        {"ministry": "adventurers", "post": "COUNSELOR", "message": "Quiero servir"},
    )

    join = await _verified_join(client, account, endpoint)

    [membership] = await _memberships(account)
    assert join == {
        "club_id": club["id"],
        "club_name": factory.name(label),
        "membership_id": str(membership["id"]),
        "status": "PENDING_APPROVAL",
        "reason": None,
    }
    assert (membership["status"], membership["source"]) == ("PENDING_APPROVAL", "REQUEST")
    ministry = await fetch_one(
        "SELECT slug FROM ministries WHERE id = :m", m=membership["ministry_id"]
    )
    assert ministry["slug"] == "adventurers"
    assert membership["requested_post"] == "COUNSELOR"
    assert membership["message"] == "Quiero servir"

    assert [(mail["kind"], mail["to"]) for mail in mails] == [("queue", club["director"]["email"])]
    queue = await client.get(f"{CLUBS}/{club['id']}/requests", headers=club["director"]["headers"])
    assert queue.status_code == 200, queue.text
    [row] = queue.json()
    assert row["membership_id"] == str(membership["id"])
    assert row["ministry"]["slug"] == "adventurers"
    assert row["requested_post"] == "COUNSELOR"

    user = await fetch_one(
        "SELECT role, organization_id FROM users WHERE id = :u", u=account["id"]
    )
    assert (user["role"], user["organization_id"]) == ("STUDENT", None)


async def test_a_minor_waits_for_the_guardian(client, factory, mails):
    club = await club_with(factory, "minor", ["pathfinders"])
    guardian = factory.email("minor-guardian")
    account = await _register(
        client,
        factory,
        "minor-new",
        club,
        birth_date=MINOR_BIRTH_DATE,
        guardian_email=guardian,
    )
    assert mails == []

    join = await _verified_join(client, account)

    [membership] = await _memberships(account)
    assert join["status"] == "PENDING_CONSENT"
    assert join["membership_id"] == str(membership["id"])
    assert membership["status"] == "PENDING_CONSENT"
    assert [(mail["kind"], mail["to"]) for mail in mails] == [("consent", guardian)]
    headers = club["director"]["headers"]
    queue = await client.get(f"{CLUBS}/{club['id']}/requests", headers=headers)
    assert queue.status_code == 200, queue.text
    assert queue.json() == []
    roster = await client.get(
        f"{CLUBS}/{club['id']}/members", params={"status": "PENDING_CONSENT"}, headers=headers
    )
    assert roster.status_code == 403, roster.text


@pytest.mark.parametrize("endpoint", ENDPOINTS)
async def test_without_intent_join_is_null(client, factory, endpoint):
    account = await _register(client, factory, f"plain-{endpoint}")

    assert await _verified_join(client, account, endpoint) is None
    assert await _memberships(account) == []


async def test_the_second_click_is_not_an_error(client, factory, mails):
    club = await club_with(factory, "twice", [])
    account = await _register(client, factory, "twice-new", club)
    assert (await _verified_join(client, account))["status"] == "PENDING_APPROVAL"

    again = await _verify(client, account)

    assert again.status_code == 200, again.text
    assert again.json()["already_verified"] is True
    assert again.json()["join"] is None
    assert len(await _memberships(account)) == 1


async def test_two_simultaneous_clicks_make_one_request(client, factory, mails):
    club = await club_with(factory, "race", [])
    account = await _register(
        client,
        factory,
        "race-new",
        club,
        birth_date=MINOR_BIRTH_DATE,
        guardian_email=factory.email("race-guardian"),
    )

    responses = await asyncio.gather(_verify(client, account), _verify(client, account))

    assert [r.status_code for r in responses] == [200, 200], [r.text for r in responses]
    assert [r.json()["join"] for r in responses].count(None) == 1
    assert len(await _memberships(account)) == 1
    assert [mail["kind"] for mail in mails] == ["consent"]
    await _assert_verified_and_consumed(account)


async def test_verifying_on_another_device(client, factory, mails):
    club = await club_with(factory, "device", [])
    account = await _register(client, factory, "device-new", club)

    # No session at all: the link is opened where nobody signed in.
    response = await client.post(f"{AUTH}/verify-email-link", json={"token": account["token"]})

    assert response.status_code == 200, response.text
    assert response.json()["join"]["status"] == "PENDING_APPROVAL"
    assert len(await _memberships(account)) == 1
    await _assert_verified_and_consumed(account)


async def test_an_intent_older_than_30_days_is_ignored(client, factory, mails):
    club = await club_with(factory, "old", [])
    account = await _register(client, factory, "old-new", club)
    await execute(
        "UPDATE signup_join_intents SET created_at = now() - make_interval(days => 31)"
        " WHERE user_id = :u",
        u=account["id"],
    )

    assert await _verified_join(client, account) is None
    assert await _memberships(account) == []
    assert await _failure_audit(account) == []
    assert mails == []


@pytest.mark.parametrize(
    "case,reason",
    [
        ("closed", "club_closed"),
        ("inactive", "club_not_found"),
        ("full", "too_many_requests"),
        ("rejected", "recent_rejection"),
    ],
)
async def test_the_reason_when_it_cannot_be(client, factory, mails, case, reason):
    label = f"reason-{case}"
    club = await club_with(factory, label, [])
    account = await _register(client, factory, f"{label}-new", club)
    club_id = uuid.UUID(club["id"])
    if case == "closed":
        await execute(
            "UPDATE organizations SET metadata_json = jsonb_build_object('profile',"
            " jsonb_build_object('accepts_requests', false)) WHERE id = :c",
            c=club_id,
        )
    elif case == "inactive":
        await execute("UPDATE organizations SET status = 'inactive' WHERE id = :c", c=club_id)
    elif case == "full":
        for index in range(membership_service.MAX_OPEN_REQUESTS):
            other = await factory.org(f"{label}-{index}", "club")
            await _membership_in(account["id"], other, "PENDING_APPROVAL")
    else:
        await _membership_in(account["id"], club, "REJECTED")
        await execute(
            "UPDATE club_memberships SET decided_at = now() - interval '1 day'"
            " WHERE user_id = :u",
            u=account["id"],
        )
    before = len(await _memberships(account))

    await _assert_refused(client, factory, account, label, club, reason)

    assert len(await _memberships(account)) == before
    assert mails == []


async def test_someone_already_in_a_club_is_not_moved(client, factory, mails):
    club = await club_with(factory, "stays", [])
    other = await club_with(factory, "stays-other", [])
    account = await _register(client, factory, "stays-new", club)
    await _membership_in(account["id"], other, "ACTIVE", source="INVITATION")
    await execute(
        "UPDATE users SET organization_id = :c WHERE id = :u",
        c=uuid.UUID(other["id"]),
        u=account["id"],
    )

    await _assert_refused(client, factory, account, "stays", club, "already_member", "code")

    [membership] = await _memberships(account)
    assert (str(membership["club_id"]), membership["status"]) == (other["id"], "ACTIVE")
    assert mails == []


async def test_a_ministry_the_club_dropped(client, factory, mails):
    club = await club_with(factory, "dropped", TWO)
    account = await _register(client, factory, "dropped-new", club, {"ministry": "adventurers"})
    await execute(
        "DELETE FROM organization_ministries WHERE organization_id = :c AND ministry_id ="
        " (SELECT id FROM ministries WHERE slug = 'adventurers')",
        c=uuid.UUID(club["id"]),
    )

    join = await _verified_join(client, account)

    assert join["status"] == "PENDING_APPROVAL"
    [membership] = await _memberships(account)
    assert membership["ministry_id"] is None


async def test_a_suspended_account_makes_no_request(client, factory, mails):
    club = await club_with(factory, "suspended", [])
    account = await _register(client, factory, "suspended-new", club)
    await execute("UPDATE users SET status = 'INACTIVE' WHERE id = :u", u=account["id"])

    await _assert_refused(client, factory, account, "suspended", club, "other")

    assert await _memberships(account) == []
    assert mails == []


@pytest.mark.parametrize("case,join", [("guardian", {}), ("post", {"post": "INSTRUCTOR"})])
async def test_a_refusal_without_a_known_reason_is_other(client, factory, mails, case, join):
    """An adult at sign-up who turns out to be a minor: no guardian to ask, or a post."""
    label = f"unknown-{case}"
    club = await club_with(factory, label, [])
    account = await _register(client, factory, f"{label}-new", club, join)
    await execute("UPDATE users SET is_minor = true WHERE id = :u", u=account["id"])

    await _assert_refused(client, factory, account, label, club, "other")

    assert await _memberships(account) == []
    assert mails == []


@pytest.mark.parametrize("endpoint", ENDPOINTS)
async def test_a_database_error_does_not_undo_the_verification(
    client, factory, monkeypatch, endpoint
):
    label = f"dberror-{endpoint}"
    club = await club_with(factory, label, [])
    account = await _register(client, factory, f"{label}-new", club)

    async def broken(db, **kwargs):
        await db.execute(text("SELECT 1/0"))

    monkeypatch.setattr(membership_service, "request_to_join", broken)

    await _assert_refused(client, factory, account, label, club, "other", endpoint)

    assert await _memberships(account) == []


async def test_an_unexpected_error_says_where_and_never_what(
    client, factory, mails, monkeypatch, caplog
):
    """The log names the file and line; the text may hold a guardian's address. And the
    `reason` of an error that is not a refusal is not one of ours, whatever it says."""
    club = await club_with(factory, "where", [])
    account = await _register(client, factory, "where-new", club)
    secret = factory.email("where-guardian")

    class Unexpected(Exception):
        reason = "club_closed"

    async def broken(db, **kwargs):
        raise Unexpected(secret)

    monkeypatch.setattr(membership_service, "request_to_join", broken)

    with caplog.at_level("WARNING", logger="app.services.join_intents"):
        await _assert_refused(client, factory, account, "where", club, "other")

    [record] = [r for r in caplog.records if r.name == "app.services.join_intents"]
    line = broken.__code__.co_firstlineno + 1
    assert "Unexpected" in record.getMessage()
    assert f"{broken.__code__.co_filename}:{line}" in record.getMessage()
    assert secret not in caplog.text


async def test_no_mail_for_a_request_that_was_rolled_back(client, factory, mails, monkeypatch):
    club = await club_with(factory, "rolledback", [])
    account = await _register(
        client,
        factory,
        "rolledback-new",
        club,
        birth_date=MINOR_BIRTH_DATE,
        guardian_email=factory.email("rolledback-guardian"),
    )
    queue_join_request = notifications.queue_join_request
    queued = []

    async def queue_then_fail(db, background, **kwargs):
        await queue_join_request(db, background, **kwargs)
        queued.extend(background.tasks)
        raise RuntimeError("after queueing")

    monkeypatch.setattr(notifications, "queue_join_request", queue_then_fail)

    await _assert_refused(client, factory, account, "rolledback", club, "other")

    assert len(queued) == 1, "the consent mail was queued before the failure"
    assert mails == []
    assert await _memberships(account) == []
    assert (
        await fetch_all(
            "SELECT 1 FROM notification_log WHERE email = :e",
            e=factory.email("rolledback-guardian"),
        )
        == []
    )


# ----------------------------------------------------------------------------
# An administrator decides on the account instead: both doors do the same
# ----------------------------------------------------------------------------
USERS = "/api/v1/users"
DOORS = ["verify", "patch"]


async def _decide(client, factory, account: dict, door: str, status: str = "VERIFIED") -> None:
    admin = await factory.user(f"admin-{uuid.uuid4().hex[:8]}", "MASTER_GC")
    if door == "verify":
        response = await client.post(
            f"{USERS}/{account['id']}/verify",
            params={"approved": status == "VERIFIED"},
            headers=admin["headers"],
        )
    else:
        response = await client.patch(
            f"{USERS}/{account['id']}",
            json={"verification_status": status},
            headers=admin["headers"],
        )
    assert response.status_code == 200, response.text
    assert response.json()["verification_status"] == status


async def _intents(account: dict) -> int:
    return len(
        await fetch_all("SELECT 1 FROM signup_join_intents WHERE user_id = :u", u=account["id"])
    )


async def _queue(client, club: dict) -> list:
    response = await client.get(
        f"{CLUBS}/{club['id']}/requests", headers=club["director"]["headers"]
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("door", DOORS)
async def test_an_administrator_verifying_makes_the_request(client, factory, mails, door):
    club = await club_with(factory, f"admin-{door}", TWO)
    account = await _register(
        client, factory, f"admin-{door}-new", club, {"ministry": "adventurers"}
    )

    await _decide(client, factory, account, door)

    await _assert_verified_and_consumed(account)
    [membership] = await _memberships(account)
    assert (membership["status"], membership["source"]) == ("PENDING_APPROVAL", "REQUEST")
    assert [(mail["kind"], mail["to"]) for mail in mails] == [("queue", club["director"]["email"])]
    [row] = await _queue(client, club)
    assert row["ministry"]["slug"] == "adventurers"
    # The member's own row: it must not carry the address the administrator connected from.
    audit = await fetch_one(
        "SELECT user_id, ip_address FROM audit_log"
        " WHERE action = 'MEMBERSHIP_REQUEST' AND entity_id = :i",
        i=str(membership["id"]),
    )
    assert (audit["user_id"], audit["ip_address"]) == (account["id"], None)

    # The link of the original mail still works, and asks for nothing twice.
    assert await _verified_join(client, account) is None
    assert len(await _memberships(account)) == 1
    assert len(mails) == 1


@pytest.mark.parametrize("door", DOORS)
async def test_an_administrator_verifying_a_minor_asks_the_guardian(client, factory, mails, door):
    club = await club_with(factory, f"adminminor-{door}", [])
    guardian = factory.email(f"adminminor-{door}-guardian")
    account = await _register(
        client,
        factory,
        f"adminminor-{door}-new",
        club,
        birth_date=MINOR_BIRTH_DATE,
        guardian_email=guardian,
    )

    await _decide(client, factory, account, door)

    [membership] = await _memberships(account)
    assert membership["status"] == "PENDING_CONSENT"
    assert [(mail["kind"], mail["to"]) for mail in mails] == [("consent", guardian)]
    assert await _queue(client, club) == []


@pytest.mark.parametrize("door", DOORS)
async def test_an_account_already_verified_is_left_alone(client, factory, mails, door):
    club = await club_with(factory, f"adminagain-{door}", [])
    account = await _register(client, factory, f"adminagain-{door}-new", club)
    await execute(
        "UPDATE users SET verification_status = 'VERIFIED' WHERE id = :u", u=account["id"]
    )

    await _decide(client, factory, account, door)

    assert await _memberships(account) == []
    assert await _intents(account) == 1
    assert mails == []


@pytest.mark.parametrize("door", DOORS)
async def test_a_rejected_account_keeps_no_intent(client, factory, mails, door):
    club = await club_with(factory, f"adminno-{door}", [])
    account = await _register(
        client,
        factory,
        f"adminno-{door}-new",
        club,
        birth_date=MINOR_BIRTH_DATE,
        guardian_email=factory.email(f"adminno-{door}-guardian"),
    )

    await _decide(client, factory, account, door, "REJECTED")

    assert await _intents(account) == 0
    assert await _memberships(account) == []
    assert mails == []
    audits = await fetch_all(
        "SELECT metadata_json FROM audit_log"
        " WHERE action = 'SIGNUP_JOIN_DISCARDED' AND entity_id = :i",
        i=str(account["id"]),
    )
    assert [row["metadata_json"] for row in audits] == [{"club_id": club["id"]}]


async def test_another_edit_of_the_account_leaves_the_intent(client, factory, mails):
    club = await club_with(factory, "adminother", [])
    account = await _register(client, factory, "adminother-new", club)
    admin = await factory.user("adminother-admin", "MASTER_GC")

    response = await client.patch(
        f"{USERS}/{account['id']}",
        json={"name": factory.name("adminother-renamed")},
        headers=admin["headers"],
    )

    assert response.status_code == 200, response.text
    assert await _intents(account) == 1
    assert mails == []


@pytest.mark.parametrize("door", DOORS)
async def test_a_failed_request_does_not_undo_the_administrators_decision(
    client, factory, mails, monkeypatch, door
):
    club = await club_with(factory, f"adminerror-{door}", [])
    account = await _register(client, factory, f"adminerror-{door}-new", club)

    async def broken(db, **kwargs):
        await db.execute(text("SELECT 1/0"))

    monkeypatch.setattr(membership_service, "request_to_join", broken)

    await _decide(client, factory, account, door)

    await _assert_verified_and_consumed(account)
    assert await _failure_audit(account) == [
        ("USER", {"club_id": club["id"], "reason": "other"})
    ]
    assert mails == []
