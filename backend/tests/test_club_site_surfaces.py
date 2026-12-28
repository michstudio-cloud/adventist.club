"""The two spaces of a club (039_club_site_surface.sql): the rules of a site's `surface`.

`admin.<primary domain>` and `dash.<primary domain>` hang from the club's primary door, one
active row of each at most, and while one is active the primary cannot go.
"""
import asyncio
import uuid

from sqlalchemy import select

from app.db import SessionLocal
from app.models import ClubSite, User
from app.services import club_sites
from tests.conftest import module_factory, requires_db
from tests.test_club_sites import (_add, _audit, _club, _host, _patch, _primaries, _site,
                                   _sites, world)  # noqa: F401  (`world` is a fixture)

factory = module_factory("sitesurf")

pytestmark = requires_db


async def _door(client, factory, world, club: dict, label: str) -> dict:
    """The club's primary door: a `custom` domain, active."""
    site = await _add(client, world, club, _host(factory, label))
    return await _patch(client, world, site, status="active")


async def _space(client, world, club: dict, door: dict, surface: str = "admin",
                 label: str | None = None) -> dict:
    return await _add(client, world, club, f"{label or surface}.{door['host']}",
                      surface=surface)


async def _listed(client, world, club: dict) -> list[dict]:
    response = await client.get(_sites(club), headers=world["master"]["headers"])
    assert response.status_code == 200, response.text
    return response.json()


async def _refused(response, code: int, detail: str) -> None:
    assert (response.status_code, response.json()["detail"]) == (code, detail), response.text


async def _post(client, world, club: dict, **body):
    return await client.post(_sites(club), headers=world["master"]["headers"], json=body)


def test_a_space_host_is_one_label_under_the_primary():
    assert club_sites.is_space_host("admin.club.example", "club.example")
    for host in ("club.example", "a.admin.club.example", ".club.example",
                 "admin.other.example", "adminclub.example"):
        assert not club_sites.is_space_host(host, "club.example"), host


async def test_a_space_is_created_pending(client, factory, world):
    club, _ = await _club(factory, world, "new")
    door = await _door(client, factory, world, club, "new")
    assert door["surface"] == "door"

    space = await _space(client, world, club, door)

    assert (space["surface"], space["status"], space["is_primary"]) == ("admin", "pending", False)
    assert [(s["host"], s["surface"]) for s in await _listed(client, world, club)] == [
        (door["host"], "door"), (space["host"], "admin")]


async def test_unknown_or_platform_surface(client, factory, world):
    club, _ = await _club(factory, world, "kind")
    door = await _door(client, factory, world, club, "kind")
    host = f"admin.{door['host']}"

    for body in ({"host": host, "surface": "panel"},
                 {"host": host, "surface": "admin", "kind": "platform"}):
        await _refused(await _post(client, world, club, **body),
                       422, "club_site_surface_invalid")


async def test_a_space_hangs_from_the_primary(client, factory, world):
    bare, _ = await _club(factory, world, "bare")
    pending = await _add(client, world, bare, _host(factory, "bare"))
    await _refused(await _post(client, world, bare, host=f"admin.{pending['host']}",
                               surface="admin"), 422, "club_site_surface_host")

    club, _ = await _club(factory, world, "hang")
    door = await _door(client, factory, world, club, "hang")
    for host in ("admin.other.example", f"a.admin.{door['host']}", door["host"]):
        await _refused(await _post(client, world, club, host=host, surface="admin"),
                       422, "club_site_surface_host")


async def test_activating_a_space(client, factory, world):
    club, _ = await _club(factory, world, "act")
    door = await _door(client, factory, world, club, "act")
    space = await _space(client, world, club, door, "dash")

    space = await _patch(client, world, space, status="active")

    assert (space["status"], space["is_primary"]) == ("active", False)
    assert await _primaries(club) == ([door["host"]], 2)
    async with SessionLocal() as db:
        spaces = await club_sites.active_spaces(db, uuid.UUID(club["id"]))
        assert {surface: site.host for surface, site in spaces.items()} == {
            "dash": space["host"]}


async def test_a_space_is_checked_again_when_activated(client, factory, world):
    club, _ = await _club(factory, world, "late")
    door = await _door(client, factory, world, club, "late")
    space = await _space(client, world, club, door)
    other = await _door(client, factory, world, club, "late-other")
    await _patch(client, world, other, is_primary=True)

    refused = await client.patch(_site(space), headers=world["master"]["headers"],
                                 json={"status": "active"})
    await _refused(refused, 422, "club_site_surface_host")

    await _patch(client, world, other, status="disabled")
    await _patch(client, world, door, status="disabled")  # no primary left
    refused = await client.patch(_site(space), headers=world["master"]["headers"],
                                 json={"status": "active"})
    await _refused(refused, 422, "club_site_surface_host")


async def test_one_active_space_of_each_kind(client, factory, world):
    club, _ = await _club(factory, world, "each")
    door = await _door(client, factory, world, club, "each")
    await _patch(client, world, await _space(client, world, club, door), status="active")
    second = await _space(client, world, club, door, "admin", label="panel")

    refused = await client.patch(_site(second), headers=world["master"]["headers"],
                                 json={"status": "active"})

    await _refused(refused, 409, "club_site_surface_taken")
    # The other surface is free.
    await _patch(client, world, await _space(client, world, club, door, "dash"),
                 status="active")


async def test_two_activations_of_one_surface(client, factory, world):
    club, _ = await _club(factory, world, "race")
    door = await _door(client, factory, world, club, "race")
    spaces = [await _space(client, world, club, door, "admin", label=label)
              for label in ("admin", "panel")]

    answers = await asyncio.gather(*(
        client.patch(_site(space), headers=world["master"]["headers"],
                     json={"status": "active"})
        for space in spaces))

    assert sorted(r.status_code for r in answers) == [200, 409], [r.text for r in answers]
    assert [r.json()["detail"] for r in answers if r.status_code == 409] == [
        "club_site_surface_taken"]


async def test_a_space_is_never_primary(client, factory, world):
    club, _ = await _club(factory, world, "never")
    door = await _door(client, factory, world, club, "never")
    space = await _patch(client, world, await _space(client, world, club, door),
                         status="active")

    refused = await client.patch(_site(space), headers=world["master"]["headers"],
                                 json={"is_primary": True})

    await _refused(refused, 422, "club_site_surface_invalid")
    assert await _primaries(club) == ([door["host"]], 2)


async def test_the_primary_stays_while_spaces_are_active(client, factory, world):
    club, _ = await _club(factory, world, "stay")
    master = world["master"]["headers"]
    door = await _door(client, factory, world, club, "stay")
    other = await _door(client, factory, world, club, "stay-other")
    space = await _patch(client, world, await _space(client, world, club, door),
                         status="active")
    before = await _listed(client, world, club)

    for response in (
        await client.patch(_site(door), headers=master, json={"status": "disabled"}),
        await client.delete(_site(door), headers=master),
        await client.patch(_site(other), headers=master, json={"is_primary": True}),
    ):
        await _refused(response, 409, "club_site_primary_in_use")
    assert await _listed(client, world, club) == before

    await _patch(client, world, space, status="disabled")
    await _patch(client, world, other, is_primary=True)
    await _patch(client, world, other, status="disabled")
    assert await _primaries(club) == ([door["host"]], 1)
    assert (await client.delete(_site(door), headers=master)).status_code == 204


async def test_a_space_is_never_the_heir(client, factory, world):
    """The API never lets a primary go while a space is active: the service on its own."""
    club, _ = await _club(factory, world, "heir")
    club_id = uuid.UUID(club["id"])
    door_host = _host(factory, "heir")
    async with SessionLocal() as db:
        # The space first: it is the older of the two active rows.
        for host, surface in ((f"admin.{door_host}", "admin"), (door_host, "door")):
            db.add(ClubSite(club_id=club_id, host=host, kind="custom", surface=surface,
                            status="active"))
            await db.commit()
        actor = await db.get(User, uuid.UUID(world["master"]["id"]))

        await club_sites._replace_primary(db, club_id, actor, None)
        await db.commit()

        rows = await db.execute(select(ClubSite.host, ClubSite.is_primary)
                                .where(ClubSite.club_id == club_id))
        assert dict(rows.all()) == {door_host: True, f"admin.{door_host}": False}


async def test_the_limit_counts_doors(client, factory, world):
    club, _ = await _club(factory, world, "limit")
    door = await _door(client, factory, world, club, "limit")
    for number in range(2, club_sites.MAX_SITES + 1):
        await _add(client, world, club, _host(factory, f"limit-{number}"))

    await _space(client, world, club, door, "admin")
    await _space(client, world, club, door, "dash")

    await _refused(await _post(client, world, club, host=_host(factory, "limit-6")),
                   409, "club_site_limit")
    assert len(await _listed(client, world, club)) == club_sites.MAX_SITES + 2


async def test_the_audit_names_the_surface(client, factory, world):
    club, _ = await _club(factory, world, "audit")
    door = await _door(client, factory, world, club, "audit")

    space = await _space(client, world, club, door)

    created = [entry["metadata_json"] for entry in await _audit(club)
               if entry["action"] == "CLUB_SITE_CREATE"]
    assert {"host": space["host"], "surface": "admin"} in created
    assert {"host": door["host"], "surface": "door"} in created
