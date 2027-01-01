"""What the API tells the web app about ministries (D12): how far a membership reaches, its open
cargos, and the ministry of a unit, a meeting and an invitation. Closed models: no other key."""
import uuid
from datetime import date, datetime, timezone

import pytest

from app.schemas.membership import InvitationOut, InvitationPreview, MembershipOut
from app.schemas.secretaria import MeetingOut
from app.schemas.unit import UnitOut
from tests.conftest import module_factory, requires_db
from tests.join_helpers import club_with, execute, mails, verified  # noqa: F401 (mails: fixture)
from tests.reach_helpers import staff, world

factory = module_factory("ministrycontract")

pytestmark = [requires_db, pytest.mark.usefixtures("mails")]

ME = "/api/v1/memberships/me"
PREVIEW = "/api/v1/memberships/invitations/preview"


async def _me(client, person: dict) -> dict:
    response = await client.get(ME, headers=person["headers"])
    assert response.status_code == 200, response.text
    return response.json()


async def _cargo(person: dict, club: dict, title: str, custom: str | None = None,
                 until: date | None = None) -> None:
    await execute(
        "INSERT INTO club_officers (id, club_id, membership_id, title, custom_title, since, until)"
        " VALUES (gen_random_uuid(), :club, :membership, :title, :custom, :since, :until)",
        club=uuid.UUID(club["id"]), membership=uuid.UUID(person["membership_id"]),
        title=title, custom=custom, since=date(2026, 1, 1), until=until,
    )


async def test_me_says_the_reach(client, factory):
    w = await world(factory, "me")
    w["ja"] = await staff(factory, "me-ja", w["club"], "CLUB_DIRECTOR")
    await _cargo(w["ja"], w["club"], "DIRECTOR_JA")
    single = await club_with(factory, "me-single", ["adventurers"])
    w["only"] = await staff(factory, "me-only", single, "CLUB_DIRECTOR", "adventurers")

    active = {
        key: (await _me(client, w[key]))["active"]
        for key in ("dir_a", "sec_a", "ins_a", "cou_a", "director", "ja", "n1", "only")
    }
    assert {key: row["scope"] for key, row in active.items()} == {
        "dir_a": "ministry", "sec_a": "ministry", "ins_a": "ministry", "cou_a": "ministry",
        "director": "club", "ja": "club", "n1": "club", "only": "club",
    }
    assert active["ja"]["titles"] == ["DIRECTOR_JA"]
    assert active["director"]["titles"] == []


async def test_the_titles_are_those_of_the_roster(client, factory):
    w = await world(factory, "titles")
    await _cargo(w["sec_a"], w["club"], "OTRO", "Cronista")
    await _cargo(w["sec_a"], w["club"], "SECRETARIO")
    await _cargo(w["sec_a"], w["club"], "TESORERO", until=date(2026, 2, 1))
    roster = await client.get(
        f"/api/v1/clubs/{w['club']['id']}/members", headers=w["director"]["headers"]
    )
    row = next(r for r in roster.json() if r["membership_id"] == w["sec_a"]["membership_id"])
    titles = (await _me(client, w["sec_a"]))["active"]["titles"]
    assert titles == row["officer_titles"] == ["SECRETARIO", "Cronista"]


async def test_a_pending_membership_reads_club(client, factory):
    w = await world(factory, "pending")
    asker = await verified(factory, "pending-asker")
    for ministry in ("adventurers", None):
        club = w["club"] if ministry else await club_with(factory, "pending-second", ["pathfinders"])
        await execute(
            "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, ministry_id)"
            " VALUES (gen_random_uuid(), :u, :c, 'STUDENT', 'PENDING_APPROVAL', 'REQUEST',"
            " (SELECT id FROM ministries WHERE slug = :m))",
            u=uuid.UUID(asker["id"]), c=uuid.UUID(club["id"]), m=ministry,
        )
    mine = await _me(client, asker)
    assert mine["active"] is None
    assert [(row["scope"], row["titles"]) for row in mine["pending"]] == [("club", [])] * 2


async def test_every_row_names_its_ministry(client, factory):
    w = await world(factory, "rows")
    base = f"/api/v1/clubs/{w['club']['id']}"
    headers = w["director"]["headers"]

    async def call(method: str, url: str, status: int = 200, body: dict | None = None):
        response = await client.request(method, url, json=body, headers=headers)
        assert response.status_code == status, response.text
        return response.json()

    def check(row: dict, slug: str | None) -> None:
        ministry = row["ministry"]
        if slug is None:
            assert ministry is None
            return
        assert set(ministry) == {"id", "slug", "name"}
        assert ministry["slug"] == slug and ministry["id"] and ministry["name"]

    today = datetime.now(timezone.utc).date().isoformat()
    created: dict[str, dict[str, str | None]] = {"units": {}, "meetings": {}, "invitations": {}}
    for slug in ("adventurers", None):
        unit = await call("POST", f"{base}/units", 201, {"name": f"Unidad {slug}", "ministry": slug})
        meeting = await call(
            "POST", f"{base}/meetings", 201,
            {"held_on": today, "title": f"Reunión {slug}", "ministry": slug},
        )
        invited = await call("POST", f"{base}/invitations", 201, {"ministry": slug})
        for kind, row in (
            ("units", unit), ("meetings", meeting), ("invitations", invited["invitation"])
        ):
            check(row, slug)
            created[kind][row["id"]] = slug
        # The other writes, and the only single reads there are.
        check(await call("PATCH", f"{base}/units/{unit['id']}", body={"capacity": 8}), slug)
        check(await call("PATCH", f"{base}/meetings/{meeting['id']}", body={"notes": "Nota"}), slug)
        check(await call("GET", f"{base}/meetings/{meeting['id']}"), slug)
        check(await call("POST", PREVIEW, body={"token": invited["token"]}), slug)

    for kind, rows in created.items():
        listed = {row["id"]: row for row in await call("GET", f"{base}/{kind}")}
        for row_id, slug in rows.items():
            check(listed[row_id], slug)


def test_the_keys_are_closed():
    expected = {
        MembershipOut: {
            "membership_id", "club", "role", "status", "source", "since", "ended_at",
            "end_reason", "unit", "counselor", "ministry",
        } | {"scope", "titles"},
        UnitOut: {
            "id", "club_id", "name", "min_age", "max_age", "capacity", "members", "counselor",
            "status",
        } | {"ministry"},
        MeetingOut: {
            "id", "club_id", "held_on", "kind", "title", "notes", "created_at", "counts",
            "programme",
        } | {"ministry"} | {
            "starts_at", "ends_at", "ends_on", "place", "bring", "cancelled_at", "cancel_reason",
            "updated_at", "time_zone",
        },
        InvitationOut: {
            "id", "club_id", "role", "email", "unit_id", "max_uses", "uses", "expires_at",
            "state", "requires_approval", "created_by", "created_at",
        } | {"ministry", "post"},
        InvitationPreview: {"club", "role", "requires_approval", "expires_at"}
        | {"ministry", "post"},
    }
    for model, keys in expected.items():
        assert set(model.model_fields) == keys, model.__name__
