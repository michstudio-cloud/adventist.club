"""Shared helpers of the direction-by-ministry tests."""
import uuid

from sqlalchemy import text

from app.db import SessionLocal
from tests.conftest import fetch_one
from tests.join_helpers import club_with, execute, verified

# The ministries of a club with a direction per ministry.
TWO = ["pathfinders", "adventurers"]


async def _ministry_id(slug: str | None) -> uuid.UUID | None:
    if slug is None:
        return None
    # An unknown slug must fail here, not leave the row without a ministry.
    return (await fetch_one("SELECT id FROM ministries WHERE slug = :slug", slug=slug))["id"]


async def staff(factory, label: str, club: dict, role: str, ministry: str | None = None) -> dict:
    """A verified adult with an ACTIVE membership of `role` in `club`, in the ministry called
    `ministry` (none when `None`): the user's dict plus `membership_id`."""
    ministry_id = await _ministry_id(ministry)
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


async def unit(factory, label: str, club: dict, ministry: str | None = None,
               counselor: dict | None = None) -> str:
    """An active unit of `club` in `ministry` (none when `None`), led by `counselor`: its id."""
    unit_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_units (id, club_id, name, ministry_id, counselor_id)"
        " VALUES (:id, :club, :name, :ministry, :counselor)",
        id=unit_id,
        club=uuid.UUID(club["id"]),
        name=factory.name(label),
        ministry=await _ministry_id(ministry),
        counselor=uuid.UUID(counselor["id"]) if counselor else None,
    )
    return str(unit_id)


async def into_unit(person: dict, unit_id: str) -> None:
    await execute(
        "UPDATE club_memberships SET unit_id = :unit WHERE id = :id",
        unit=uuid.UUID(unit_id),
        id=uuid.UUID(person["membership_id"]),
    )


async def world(factory, label: str, parent: dict | None = None) -> dict:
    """A club of two ministries (under `parent`) with staff of adventurers and members of both.

    `club`, `director` (no ministry); `dir_a`, `sec_a`, `ins_a`, `cou_a` (leads `ua`): staff of
    adventurers; `a1` (in `ua`) and `a2` of adventurers, `p1` (in `up`) of pathfinders, `n1`
    without ministry: STUDENT; `ua`, `up`, `u0`: units of adventurers, of pathfinders, without
    ministry; `x1`: a STUDENT of another club. People carry `membership_id`; units are ids.
    """
    club = await club_with(factory, f"{label}-club", TWO, parent)
    other = await club_with(factory, f"{label}-other", TWO)
    membership = await fetch_one(
        "SELECT id FROM club_memberships WHERE user_id = :u",
        u=uuid.UUID(club["director"]["id"]),
    )
    people = {
        key: await staff(factory, f"{label}-{key}", club, role, ministry)
        for key, role, ministry in (
            ("dir_a", "CLUB_DIRECTOR", "adventurers"),
            ("sec_a", "CLUB_SECRETARY", "adventurers"),
            ("ins_a", "INSTRUCTOR", "adventurers"),
            ("cou_a", "COUNSELOR", "adventurers"),
            ("a1", "STUDENT", "adventurers"),
            ("a2", "STUDENT", "adventurers"),
            ("p1", "STUDENT", "pathfinders"),
            ("n1", "STUDENT", None),
        )
    }
    units = {
        "ua": await unit(factory, f"{label}-ua", club, "adventurers", people["cou_a"]),
        "up": await unit(factory, f"{label}-up", club, "pathfinders"),
        "u0": await unit(factory, f"{label}-u0", club),
    }
    await into_unit(people["a1"], units["ua"])
    await into_unit(people["p1"], units["up"])
    return {
        "club": club,
        "director": {**club["director"], "membership_id": str(membership["id"])},
        **people,
        **units,
        "x1": await staff(factory, f"{label}-x1", other, "STUDENT", "adventurers"),
    }
