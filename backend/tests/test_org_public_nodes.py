"""Organization nodes read without a session (C9, decision D7).

The directory of clubs is not public: without a session the node reads answer `metadata` as
`{}` and, for a club, a null address and place. The keys stay, and a session sees what it saw.
"""
import json
import uuid

import pytest
import pytest_asyncio

from app.config import settings
from app.security import create_access_token
from tests.conftest import module_factory, requires_db
from tests.join_helpers import club_with, execute

pytestmark = requires_db
factory = module_factory("publicnodes")

ORG = "/api/v1/org-nodes"
ROUTES = ("list", "by_type", "one", "children")
CLUB_PLACE = ("address", "latitude", "longitude", "location", "place_id", "maps_url")
CONTACT = "contacto-del-club@example.com"
ADDRESS = "Calle Reservada 123"
PLACE_ID = "ChIJ_nodo-reservado"
MAPS_URL = f"https://www.google.com/maps/place/?q=place_id:{PLACE_ID}"
LOGO = "https://media.test/clubs/logo.webp"


async def _fill(node: dict, metadata: dict, **columns) -> None:
    assignments = "".join(f", {name} = :{name}" for name in columns)
    await execute(
        f"UPDATE organizations SET metadata_json = CAST(:metadata AS jsonb){assignments}"
        " WHERE id = :id",
        metadata=json.dumps(metadata),
        id=uuid.UUID(node["id"]),
        **columns,
    )


@pytest_asyncio.fixture(scope="module")
async def world(factory):
    division = await factory.org("div", "division")
    union = await factory.org("uni", "union", division)
    association = await factory.org("assoc", "association", union)
    await _fill(association, {"note": "interna-de-la-asociacion"}, latitude=25.5, longitude=-99.5)
    club = await club_with(factory, "club", ["adventurers"], association)
    await _fill(
        club,
        {"profile": {"contact": CONTACT, "accepts_requests": True}},
        city="Ciudad Visible",
        address=ADDRESS,
        latitude=26.0508,
        longitude=-98.2979,
        place_id=PLACE_ID,
        maps_url=MAPS_URL,
        logo_url=LOGO,
    )
    member = await factory.user("cuenta")
    return {"association": association, "club": club, "member": member}


async def _read(
    client, factory, route: str, node: dict, parent: dict, headers: dict | None = None,
    node_type: str = "club",
):
    """-> (the row of `node` as `route` answers it, the whole response)."""
    url, params = {
        "list": (ORG, {"type": node_type, "q": factory.prefix}),
        "by_type": (f"{ORG}/type/{node_type}", {"limit": 1000}),
        "one": (f"{ORG}/{node['id']}", None),
        "children": (f"{ORG}/{parent['id']}/children", None),
    }[route]
    response = await client.get(url, params=params, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    if route == "one":
        return body, response
    return next(row for row in body if row["id"] == node["id"]), response


@pytest.mark.parametrize("route", ROUTES)
async def test_strangers_do_not_see_private_data(client, factory, world, route):
    row, response = await _read(client, factory, route, world["club"], world["association"])

    assert row["metadata"] == {}
    for key in CLUB_PLACE:
        assert key in row and row[key] is None, key
    assert row["name"] == factory.name("club")
    assert row["city"] == "Ciudad Visible"
    assert row["ministry"]["slug"] == "adventurers"
    assert row["logo_url"] == LOGO
    for private in (CONTACT, ADDRESS, PLACE_ID):
        assert private not in response.text


async def test_other_nodes_keep_their_place(client, factory, world):
    for route in ("list", "by_type", "one"):
        row, _ = await _read(
            client, factory, route, world["association"], world["association"],
            node_type="association",
        )

        assert row["metadata"] == {}, route
        assert (row["latitude"], row["longitude"]) == (25.5, -99.5), route
        assert row["location"]["coordinates"] == [-99.5, 25.5], route


@pytest.mark.parametrize("route", ROUTES)
async def test_a_session_sees_what_it_saw(client, factory, world, route):
    row, _ = await _read(
        client, factory, route, world["club"], world["association"], world["member"]["headers"]
    )

    assert row["metadata"]["profile"]["contact"] == CONTACT
    assert row["address"] == ADDRESS
    assert (row["latitude"], row["longitude"]) == (26.0508, -98.2979)
    assert row["location"]["coordinates"] == [-98.2979, 26.0508]
    assert row["place_id"] == PLACE_ID
    assert row["maps_url"] == MAPS_URL


async def test_a_session_that_does_not_count_is_a_stranger(client, factory, world, monkeypatch):
    """An expired token, a suspended account and an account that still owes its second factor
    are answered like nobody at all, not refused."""
    suspended = await factory.user("suspendida", status="SUSPENDED")
    owes_mfa = await factory.user("debe-segundo-factor", "MASTER_GC")
    monkeypatch.setattr(settings, "MASTER_MFA_ENFORCED", True)
    with monkeypatch.context() as past:
        past.setattr(settings, "ACCESS_TOKEN_EXPIRE_MINUTES", -5)
        expired = {"Authorization": f"Bearer {create_access_token(world['member']['id'])}"}

    for headers in (expired, suspended["headers"], owes_mfa["headers"]):
        row, _ = await _read(client, factory, "one", world["club"], world["association"], headers)
        assert row["metadata"] == {} and row["address"] is None


async def test_a_ministry_declared_only_in_metadata_still_shows(client, factory, world):
    club = await factory.org("solo-metadata", "club", world["association"])
    await _fill(club, {"ministry": "pathfinders"})

    row, _ = await _read(client, factory, "one", club, world["association"])

    assert row["metadata"] == {}
    assert row["ministry"]["slug"] == "pathfinders"
    assert [m["slug"] for m in row["ministries"]] == ["pathfinders"]
