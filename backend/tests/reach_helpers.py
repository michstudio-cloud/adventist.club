"""Shared helpers of the direction-by-ministry tests."""
import uuid

from sqlalchemy import text

from app.db import SessionLocal
from tests.conftest import fetch_one
from tests.join_helpers import verified

# The ministries of a club with a direction per ministry.
TWO = ["pathfinders", "adventurers"]


async def staff(factory, label: str, club: dict, role: str, ministry: str | None = None) -> dict:
    """A verified adult with an ACTIVE membership of `role` in `club`, in the ministry called
    `ministry` (none when `None`): the user's dict plus `membership_id`."""
    ministry_id = None
    if ministry is not None:
        # An unknown slug must fail here, not leave the membership without a ministry.
        row = await fetch_one("SELECT id FROM ministries WHERE slug = :slug", slug=ministry)
        ministry_id = row["id"]
    user = await verified(factory, label, role, organization_id=uuid.UUID(club["id"]))
    membership_id = uuid.uuid4()
    async with SessionLocal() as db:
        await db.execute(
            text(
                "INSERT INTO club_memberships"
                " (id, user_id, club_id, role, status, source, started_at, ministry_id)"
                " VALUES (:id, :user, :club, :role, 'ACTIVE', 'ADMIN', now(), :ministry)"
            ),
            {
                "id": membership_id,
                "user": uuid.UUID(user["id"]),
                "club": uuid.UUID(club["id"]),
                "role": role,
                "ministry": ministry_id,
            },
        )
        await db.commit()
    return {**user, "membership_id": str(membership_id)}
