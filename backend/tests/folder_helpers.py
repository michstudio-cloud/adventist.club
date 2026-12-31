"""Shared helpers of the class folder tests."""
import uuid

from tests.join_helpers import execute
from tests.reach_helpers import staff, world
from tests.test_club_classes import _program

ENROLLMENTS = "/api/v1/portfolio/enrollments"


async def class_world(factory, label: str) -> dict:
    """`reach_helpers.world` inside an association, and the people of a class folder.

    `admin`: the administration of the association; `cou_p`: a COUNSELOR of pathfinders who
    leads `up`; `guardian` and `waiting`: PARENT_GUARDIAN of `a1` (a minor from here on), with
    the consent APPROVED and PENDING; `program`: a class of adventurers in two sections of 3
    and 1 requirements, the third one practical; `issuer_code`: the code of an organization
    that issues certificates.
    """
    association = await factory.org(f"{label}-assoc", "association")
    w = await world(factory, label, association)
    admin = await factory.user(f"{label}-admin", "ADMIN_ASSOCIATION", association["id"])
    cou_p = await staff(factory, f"{label}-cou_p", w["club"], "COUNSELOR", "pathfinders")
    await execute(
        "UPDATE club_units SET counselor_id = :c WHERE id = :u",
        c=uuid.UUID(cou_p["id"]), u=uuid.UUID(w["up"]),
    )
    await execute("UPDATE users SET is_minor = true WHERE id = :u", u=uuid.UUID(w["a1"]["id"]))
    guardians = {}
    for key, consent in (("guardian", "APPROVED"), ("waiting", "PENDING")):
        guardians[key] = await factory.user(f"{label}-{key}", "PARENT_GUARDIAN")
        await execute(
            "INSERT INTO guardianships (guardian_id, child_id, consent_status) VALUES (:g, :c, :s)",
            g=uuid.UUID(guardians[key]["id"]), c=uuid.UUID(w["a1"]["id"]), s=consent,
        )
    issuer = await factory.org(f"{label}-issuer", "association")
    issuer_code = f"{factory.prefix}-{label}-ISS"
    await execute(
        "UPDATE organizations SET code = :code WHERE id = :id",
        code=issuer_code, id=uuid.UUID(issuer["id"]),
    )
    program = await _program(
        factory, f"{label}-clase", sections=(("a", 3), ("b", 1)), evidence_positions=(3,),
        ministry="adventurers",
    )
    return {**w, **guardians, "admin": admin, "cou_p": cou_p, "program": program,
            "issuer_code": issuer_code}


async def enroll_class(client, user: dict, program: dict) -> dict:
    """`user` opens the card of `program`: the detail of the enrollment."""
    response = await client.post(
        ENROLLMENTS, json={"program_id": program["id"]}, headers=user["headers"]
    )
    assert response.status_code == 201, response.text
    return response.json()
