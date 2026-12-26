"""Shared fixtures of the club-entry tests (ministry and post of a join request)."""
import uuid

import pytest
from sqlalchemy import text

from app.db import SessionLocal
from app.services import email as email_service
from tests.conftest import fetch_all


@pytest.fixture
def mails(monkeypatch):
    sent = []

    async def consent(to, child_name, club_name, link):
        sent.append({"kind": "consent", "to": to, "child": child_name, "link": link})
        return True

    async def queue(to, director_name, club_name, pending, link):
        sent.append({"kind": "queue", "to": to, "pending": pending, "club": club_name})
        return True

    async def decision(to, name, club_name, approved, reason):
        sent.append(
            {"kind": "decision", "to": to, "approved": approved, "reason": reason, "name": name}
        )
        return True

    monkeypatch.setattr(email_service, "send_consent_request_email", consent)
    monkeypatch.setattr(email_service, "send_pending_requests_email", queue)
    monkeypatch.setattr(email_service, "send_membership_decision_email", decision)
    return sent


async def execute(sql: str, **params) -> None:
    async with SessionLocal() as db:
        await db.execute(text(sql), params)
        await db.commit()


async def club_with(factory, label: str, slugs: list[str], parent: dict | None = None) -> dict:
    """A club of this run working with `slugs` (principal first; `[]` = no ministry), with an
    ACTIVE director under the key `director`."""
    club = await factory.org(label, "club", parent)
    club_id = uuid.UUID(club["id"])
    rows = await fetch_all("SELECT slug, id FROM ministries WHERE status = 'active'")
    ids = {row["slug"]: row["id"] for row in rows}
    if slugs:
        await execute(
            "UPDATE organizations SET ministry_id = :m WHERE id = :c", m=ids[slugs[0]], c=club_id
        )
    for index, slug in enumerate(slugs):
        await execute(
            "INSERT INTO organization_ministries (organization_id, ministry_id, created_at)"
            " VALUES (:c, :m, now() + make_interval(secs => :i))",
            c=club_id,
            m=ids[slug],
            i=index,
        )
    director = await factory.user(f"{label}-director", "CLUB_DIRECTOR", club["id"])
    await execute(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, started_at)"
        " VALUES (gen_random_uuid(), :u, :c, 'CLUB_DIRECTOR', 'ACTIVE', 'ADMIN', now())",
        u=uuid.UUID(director["id"]),
        c=club_id,
    )
    return {**club, "director": director}


async def verified(factory, label: str, role: str = "STUDENT", **columns) -> dict:
    """A user with a verified e-mail; `columns` are extra `users` columns to set."""
    user = await factory.user(label, role)
    columns = {"verification_status": "VERIFIED", **columns}
    assignments = ", ".join(f"{name} = :{name}" for name in columns)
    await execute(
        f"UPDATE users SET {assignments} WHERE id = :id", **columns, id=uuid.UUID(user["id"])
    )
    return user
