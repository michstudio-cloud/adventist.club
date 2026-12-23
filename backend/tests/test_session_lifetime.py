"""Meeting sheet §12d: how long a session (the refresh token) lasts.

30 days for members and club staff, so a counselor's phone stays signed in between
weekly meetings; 7 days, as before, for any account that administers the platform.
"""
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pyotp
import pytest
import pytest_asyncio
from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal
from app.routers import auth as auth_router
from app.security import (
    PASSWORD_CLAIM,
    TOKEN_REFRESH,
    TOKEN_TEMP_MFA,
    create_refresh_token,
    decode_claims,
    utcnow,
)
from app.services import email as email_service
from tests.conftest import DEFAULT_PASSWORD, fetch_one, module_factory, requires_db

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


def _issued_days_ago(user: dict, days: int, lifetime: int) -> str:
    """A live refresh token of `lifetime` days whose login was `days` days ago."""
    issued = int(utcnow().timestamp()) - days * 86400
    return create_refresh_token(user["id"], auth_time=issued, days=lifetime)


async def _refresh(client, token: str):
    return await client.post(f"{AUTH}/refresh", json={"refresh_token": token})


async def test_a_promoted_account_cannot_keep_a_long_session(client, factory, orgs):
    club, association = orgs["club"], orgs["association"]
    member = await factory.user("stays", "STUDENT", club["id"])
    principal = await factory.user("promoted", "STUDENT", club["id"])
    scoped = await factory.user("assigned", "STUDENT", club["id"])
    tokens = {u["id"]: _issued_days_ago(u, 8, 30) for u in (member, principal, scoped)}
    for user in (member, principal, scoped):
        assert (await _refresh(client, tokens[user["id"]])).status_code == 200

    async with SessionLocal() as db:
        await db.execute(
            text("UPDATE users SET role = 'ADMIN_ASSOCIATION', organization_id = :o WHERE id = :u"),
            {"u": uuid.UUID(principal["id"]), "o": uuid.UUID(association["id"])},
        )
        await db.commit()
    await _assign(scoped, "ADMIN_ASSOCIATION", association)

    for user in (principal, scoped):
        refused = await _refresh(client, tokens[user["id"]])
        assert refused.status_code == 401, refused.text
        assert refused.json()["detail"] == "Invalid or expired refresh token"
    assert (await _refresh(client, tokens[member["id"]])).status_code == 200


async def test_an_admin_refreshes_within_7_days(client, factory, orgs):
    admin = await factory.user("week-admin", "ADMIN_ASSOCIATION", orgs["association"]["id"])
    response = await _refresh(client, _issued_days_ago(admin, 6, 7))
    assert response.status_code == 200, response.text
    assert set(response.json()) == {"access_token", "token_type"}


async def test_a_token_without_a_login_time_still_refreshes(client, factory, orgs):
    """Tokens minted before `auth_time` existed lasted 7 days: `exp` alone ends them."""
    admin = await factory.user("old-admin", "ADMIN_ASSOCIATION", orgs["association"]["id"])
    response = await _refresh(client, _without_login_time(admin))
    assert response.status_code == 200, response.text


def _without_login_time(user: dict) -> str:
    return jwt.encode(
        {"sub": user["id"], "type": TOKEN_REFRESH, "exp": utcnow() + timedelta(days=1)},
        settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM,
    )


async def _valid_after(user: dict):
    row = await fetch_one("SELECT sessions_valid_after AS at FROM users WHERE id = :id", id=user["id"])
    return row["at"]


async def test_the_session_cut_off_column_exists_and_is_nullable(client):
    row = await fetch_one(
        "SELECT data_type, is_nullable, column_default FROM information_schema.columns"
        " WHERE table_name = 'users' AND column_name = 'sessions_valid_after'"
    )
    assert row is not None
    assert row["data_type"] == "timestamp with time zone"
    assert row["is_nullable"] == "YES" and row["column_default"] is None


async def test_sessions_survive_when_nobody_reset(client, factory, orgs):
    user = await factory.user("untouched", "STUDENT", orgs["club"]["id"])
    assert await _valid_after(user) is None
    for token in (_issued_days_ago(user, 1, 30), _without_login_time(user)):
        response = await _refresh(client, token)
        assert response.status_code == 200, response.text


NEW_PASSWORD = "BrandNew-Pass9"


async def _reset_password(client, monkeypatch, user: dict) -> None:
    async def fake_send(to, name, code, token, host=None, **brand):
        return True

    monkeypatch.setattr(email_service, "send_password_reset_email", fake_send)
    asked = await client.post(f"{AUTH}/forgot-password", json={"email": user["email"]})
    assert asked.status_code == 200, asked.text
    row = await fetch_one(
        "SELECT token FROM email_verifications"
        " WHERE user_id = :id AND type = 'password_reset' AND used = false",
        id=user["id"],
    )
    done = await client.post(
        f"{AUTH}/reset-password", json={"token": row["token"], "new_password": NEW_PASSWORD}
    )
    assert done.status_code == 200, done.text


async def test_a_password_reset_ends_earlier_sessions(client, factory, orgs, monkeypatch):
    user = await factory.user("lost-phone", "STUDENT", orgs["club"]["id"])
    earlier = _issued_days_ago(user, 1, 30)
    legacy = _without_login_time(user)
    assert (await _refresh(client, earlier)).status_code == 200

    await _reset_password(client, monkeypatch, user)

    for token in (earlier, legacy):
        refused = await _refresh(client, token)
        assert refused.status_code == 401, refused.text
        assert refused.json()["detail"] == "Invalid or expired refresh token"

    login = await client.post(
        f"{AUTH}/login", json={"email": user["email"], "password": NEW_PASSWORD}
    )
    assert login.status_code == 200, login.text
    assert (await _refresh(client, login.json()["refresh_token"])).status_code == 200

    # `auth_time` has whole seconds: a login in the very second of the reset is not earlier.
    cut_off = await _valid_after(user)
    assert cut_off.microsecond == 0
    second = int(cut_off.timestamp())
    same = create_refresh_token(user["id"], auth_time=second, days=30)
    before = create_refresh_token(user["id"], auth_time=second - 1, days=30)
    assert (await _refresh(client, same)).status_code == 200
    assert (await _refresh(client, before)).status_code == 401


async def _enrol(client, user: dict) -> pyotp.TOTP:
    setup = await client.post(f"{AUTH}/mfa/setup", headers=user["headers"])
    assert setup.status_code == 200, setup.text
    totp = pyotp.TOTP(setup.json()["secret"])
    done = await client.post(
        f"{AUTH}/mfa/verify-setup", json={"totp_code": totp.now()}, headers=user["headers"]
    )
    assert done.status_code == 200, done.text
    user["recovery_codes"] = done.json()["recovery_codes"]
    return totp


def _clock_behind(monkeypatch, seconds: int) -> None:
    """The auth routes read a clock `seconds` slow; tokens still expire by the real one."""
    monkeypatch.setattr(auth_router, "utcnow", lambda: utcnow() - timedelta(seconds=seconds))


async def test_a_login_overtaken_by_a_reset_does_not_survive_it(client, factory, orgs, monkeypatch):
    """The login read the old password hash; the reset lands before the tokens are minted."""
    user = await factory.user("overtaken", "STUDENT", orgs["club"]["id"])
    check_password = auth_router.verify_password

    async def reset_meanwhile(password, password_hash):
        matches = await check_password(password, password_hash)
        async with SessionLocal() as db:
            await db.execute(
                text("UPDATE users SET sessions_valid_after = :at WHERE id = :u"),
                {"at": datetime.fromtimestamp(int(utcnow().timestamp()) - 5, timezone.utc),
                 "u": uuid.UUID(user["id"])},
            )
            await db.commit()
        return matches

    _clock_behind(monkeypatch, 10)
    monkeypatch.setattr(auth_router, "verify_password", reset_meanwhile)
    tokens = await _login(client, user)
    assert (await _refresh(client, tokens["refresh_token"])).status_code == 401


async def test_a_second_factor_challenge_from_before_the_reset_is_refused(
    client, factory, orgs, monkeypatch
):
    user = await factory.user("challenged", "INSTRUCTOR", orgs["club"]["id"])
    totp = await _enrol(client, user)
    with monkeypatch.context() as earlier:
        _clock_behind(earlier, 60)
        challenge = await _login(client, user)
    await _reset_password(client, monkeypatch, user)

    refused = await client.post(
        f"{AUTH}/mfa/verify",
        json={"temp_token": challenge["temp_token"], "totp_code": totp.now()},
    )
    assert refused.status_code == 401, refused.text
    assert refused.json()["detail"] == "Invalid or expired token"

    again = await client.post(
        f"{AUTH}/login", json={"email": user["email"], "password": NEW_PASSWORD}
    )
    verified = await client.post(
        f"{AUTH}/mfa/verify",
        json={"temp_token": again.json()["temp_token"], "totp_code": totp.now()},
    )
    assert verified.status_code == 200, verified.text
    assert (await _refresh(client, verified.json()["refresh_token"])).status_code == 200


async def test_a_failing_role_lookup_saves_nothing(client, factory, orgs, monkeypatch):
    user = await factory.user("unlucky", "INSTRUCTOR", orgs["club"]["id"])
    await _enrol(client, user)
    challenge = await _login(client, user)

    async def broken(db, who):
        raise RuntimeError("role lookup failed")

    monkeypatch.setattr(auth_router, "effective_roles", broken)
    with pytest.raises(RuntimeError):
        await client.post(
            f"{AUTH}/mfa/verify",
            json={"temp_token": challenge["temp_token"], "recovery_code": user["recovery_codes"][0]},
        )
    spent = await fetch_one(
        "SELECT count(*) AS n FROM mfa_recovery_codes WHERE user_id = :id AND used_at IS NOT NULL",
        id=user["id"],
    )
    assert spent["n"] == 0

    with pytest.raises(RuntimeError):
        await client.post(
            f"{AUTH}/register",
            json={
                "email": factory.email("never"),
                "password": DEFAULT_PASSWORD,
                "name": factory.name("never"),
                "role": "STUDENT",
            },
        )
    assert await fetch_one("SELECT id FROM users WHERE email = :e", e=factory.email("never")) is None


async def _as_if_reset_in_the_same_second(user: dict) -> None:
    """The cut-off has whole seconds, so it cannot tell a login a moment before the reset
    from one a moment after. Moved back, it stops refusing the sessions under test, as it
    would have had they shared the reset's second."""
    async with SessionLocal() as db:
        await db.execute(
            text(
                "UPDATE users SET sessions_valid_after = sessions_valid_after - interval '1 day'"
                " WHERE id = :u"
            ),
            {"u": uuid.UUID(user["id"])},
        )
        await db.commit()


async def test_a_session_opened_with_the_old_password_ends_whatever_the_second(
    client, factory, orgs, monkeypatch
):
    user = await factory.user("same-second", "STUDENT", orgs["club"]["id"])
    old = (await _login(client, user))["refresh_token"]
    claims = decode_claims(old, TOKEN_REFRESH)
    stored = await fetch_one("SELECT password_hash AS h FROM users WHERE id = :id", id=user["id"])
    # A keyed fingerprint, never the hash itself.
    assert len(claims[PASSWORD_CLAIM]) == 32 and claims[PASSWORD_CLAIM] not in stored["h"]
    assert (await _refresh(client, old)).status_code == 200

    await _reset_password(client, monkeypatch, user)
    await _as_if_reset_in_the_same_second(user)

    # The cut-off alone lets a token of that moment through (one from before the claim)...
    unbound = create_refresh_token(user["id"], auth_time=claims["auth_time"], days=30)
    assert (await _refresh(client, unbound)).status_code == 200
    # ...the password the session was opened with does not.
    refused = await _refresh(client, old)
    assert refused.status_code == 401, refused.text
    assert refused.json()["detail"] == "Invalid or expired refresh token"

    login = await client.post(
        f"{AUTH}/login", json={"email": user["email"], "password": NEW_PASSWORD}
    )
    assert login.status_code == 200, login.text
    fresh = login.json()["refresh_token"]
    assert decode_claims(fresh, TOKEN_REFRESH)[PASSWORD_CLAIM] != claims[PASSWORD_CLAIM]
    assert (await _refresh(client, fresh)).status_code == 200


async def test_a_second_factor_challenge_is_bound_to_its_password(
    client, factory, orgs, monkeypatch
):
    user = await factory.user("bound-challenge", "INSTRUCTOR", orgs["club"]["id"])
    totp = await _enrol(client, user)
    challenge = await _login(client, user)
    assert challenge["mfa_required"] is True
    await _reset_password(client, monkeypatch, user)
    await _as_if_reset_in_the_same_second(user)

    refused = await client.post(
        f"{AUTH}/mfa/verify",
        json={"temp_token": challenge["temp_token"], "totp_code": totp.now()},
    )
    assert refused.status_code == 401, refused.text
    assert refused.json()["detail"] == "Invalid or expired token"

    again = await client.post(
        f"{AUTH}/login", json={"email": user["email"], "password": NEW_PASSWORD}
    )
    carried = decode_claims(again.json()["temp_token"], TOKEN_TEMP_MFA)[PASSWORD_CLAIM]
    verified = await client.post(
        f"{AUTH}/mfa/verify",
        json={"temp_token": again.json()["temp_token"], "totp_code": totp.now()},
    )
    assert verified.status_code == 200, verified.text
    session = verified.json()["refresh_token"]
    assert decode_claims(session, TOKEN_REFRESH)[PASSWORD_CLAIM] == carried
    assert (await _refresh(client, session)).status_code == 200
