"""Meeting sheet §12d: how long a session (the refresh token) lasts.

30 days for members and club staff, so a counselor's phone stays signed in between
weekly meetings; 7 days, as before, for any account that administers the platform.
"""
import uuid

import pyotp
import pytest_asyncio
from sqlalchemy import text

from app.db import SessionLocal
from app.security import TOKEN_REFRESH, decode_claims, utcnow
from tests.conftest import DEFAULT_PASSWORD, module_factory, requires_db

pytestmark = requires_db
factory = module_factory("session")

AUTH = "/api/v1/auth"


@pytest_asyncio.fixture(scope="module")
async def orgs(factory):
    association = await factory.org("assoc", "association")
    club = await factory.org("club", "club", association)
    return {"association": association, "club": club}


def _days_left(refresh_token: str) -> float:
    claims = decode_claims(refresh_token, TOKEN_REFRESH)
    assert claims is not None
    return (claims["exp"] - utcnow().timestamp()) / 86400


async def _login(client, user: dict) -> dict:
    response = await client.post(
        f"{AUTH}/login", json={"email": user["email"], "password": DEFAULT_PASSWORD}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _assign(user: dict, role: str, node: dict, status: str = "ACTIVE") -> None:
    """A scoped, non-principal assignment: `users.role` stays as it was."""
    async with SessionLocal() as db:
        await db.execute(
            text(
                "INSERT INTO role_assignments (id, user_id, role, organization_id, status,"
                " is_primary, source, ended_at) VALUES (gen_random_uuid(), :u, :r, :o, :s, false,"
                " 'ADMIN', CASE WHEN :ended THEN now() END)"
            ),
            {"u": uuid.UUID(user["id"]), "r": role, "o": uuid.UUID(node["id"]), "s": status,
             "ended": status == "ENDED"},
        )
        await db.commit()


async def test_a_member_session_lasts_30_days(client, factory, orgs):
    for label, role in (("student", "STUDENT"), ("director", "CLUB_DIRECTOR")):
        user = await factory.user(label, role, orgs["club"]["id"])
        tokens = await _login(client, user)
        assert 29.9 < _days_left(tokens["refresh_token"]) <= 30, role


async def test_a_new_account_session_lasts_30_days(client, factory):
    response = await client.post(
        f"{AUTH}/register",
        json={
            "email": factory.email("newcomer"),
            "password": DEFAULT_PASSWORD,
            "name": factory.name("newcomer"),
            "role": "STUDENT",
        },
    )
    assert response.status_code == 201, response.text
    assert 29.9 < _days_left(response.json()["refresh_token"]) <= 30


async def test_an_admin_session_stays_at_7_days(client, factory, orgs):
    admin = await factory.user("assoc-admin", "ADMIN_ASSOCIATION", orgs["association"]["id"])
    tokens = await _login(client, admin)
    assert 6.9 < _days_left(tokens["refresh_token"]) <= 7

    master = await factory.user("master", "MASTER_GC")
    setup = await client.post(f"{AUTH}/mfa/setup", headers=master["headers"])
    assert setup.status_code == 200, setup.text
    totp = pyotp.TOTP(setup.json()["secret"])
    enrolled = await client.post(
        f"{AUTH}/mfa/verify-setup", json={"totp_code": totp.now()}, headers=master["headers"]
    )
    assert enrolled.status_code == 200, enrolled.text
    challenge = await _login(client, master)
    assert challenge["mfa_required"] is True
    verified = await client.post(
        f"{AUTH}/mfa/verify",
        json={"temp_token": challenge["temp_token"], "totp_code": totp.now()},
    )
    assert verified.status_code == 200, verified.text
    assert 6.9 < _days_left(verified.json()["refresh_token"]) <= 7


async def test_a_member_with_a_second_factor_session_lasts_30_days(client, factory, orgs):
    user = await factory.user("member-mfa", "INSTRUCTOR", orgs["club"]["id"])
    setup = await client.post(f"{AUTH}/mfa/setup", headers=user["headers"])
    assert setup.status_code == 200, setup.text
    totp = pyotp.TOTP(setup.json()["secret"])
    enrolled = await client.post(
        f"{AUTH}/mfa/verify-setup", json={"totp_code": totp.now()}, headers=user["headers"]
    )
    assert enrolled.status_code == 200, enrolled.text
    challenge = await _login(client, user)
    verified = await client.post(
        f"{AUTH}/mfa/verify",
        json={"temp_token": challenge["temp_token"], "totp_code": totp.now()},
    )
    assert verified.status_code == 200, verified.text
    assert 29.9 < _days_left(verified.json()["refresh_token"]) <= 30


async def test_a_scoped_admin_role_counts_as_admin(client, factory, orgs):
    user = await factory.user("scoped", "STUDENT", orgs["club"]["id"])
    await _assign(user, "ADMIN_ASSOCIATION", orgs["association"])
    tokens = await _login(client, user)
    assert 6.9 < _days_left(tokens["refresh_token"]) <= 7
    me = await client.get(
        f"{AUTH}/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )
    assert me.json()["role"] == "STUDENT"  # the shorter session came from the assignment


async def test_an_ended_admin_role_no_longer_counts(client, factory, orgs):
    user = await factory.user("former", "STUDENT", orgs["club"]["id"])
    await _assign(user, "ADMIN_ASSOCIATION", orgs["association"], status="ENDED")
    tokens = await _login(client, user)
    assert 29.9 < _days_left(tokens["refresh_token"]) <= 30


async def test_refreshing_does_not_extend_the_session(client, factory, orgs):
    user = await factory.user("refresher", "STUDENT", orgs["club"]["id"])
    tokens = await _login(client, user)
    response = await client.post(
        f"{AUTH}/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "access_token" in body
    assert "refresh_token" not in body
