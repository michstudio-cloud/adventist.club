"""A club's domains (035_club_sites.sql): host validation, `GET`/`POST /clubs/{id}/sites`,
`PATCH`/`DELETE /club-sites/{id}`.

Only MASTER_GC manages them in this stage; reading takes the right to change the club logo.
`club_sites.host` is unique across the whole database, so every host here carries the run.
"""
import asyncio
import time
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal
from app.services import club_sites
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db

factory = module_factory("clubsites")

SITE_FIELDS = {
    "id", "club_id", "host", "kind", "status", "is_primary", "created_at", "activated_at",
    "disabled_at",
}


@pytest.fixture(autouse=True)
def _cold_cache():
    club_sites.forget_hosts()
    yield
    club_sites.forget_hosts()


def _sites(club: dict) -> str:
    return f"/api/v1/clubs/{club['id']}/sites"


def _site(site: dict) -> str:
    return f"/api/v1/club-sites/{site['id']}"


def _host(factory, label: str) -> str:
    return f"{factory.prefix}-{label}.example".lower()


async def _club(factory, world, label: str) -> tuple[dict, dict]:
    club = await factory.org(label, "club", world["association"])
    return club, await factory.user(f"{label}-dir", "CLUB_DIRECTOR", club["id"])


async def _audit(club: dict) -> list:
    return await fetch_all(
        "SELECT action, entity_type, user_email, metadata_json FROM audit_log"
        " WHERE entity_id = :id AND action LIKE 'CLUB_SITE_%' ORDER BY created_at",
        id=club["id"],
    )


async def _primaries(club: dict) -> tuple[list[str], int]:
    """-> (hosts marked primary, how many are active), straight from the database."""
    rows = await fetch_all(
        "SELECT host, status, is_primary FROM club_sites WHERE club_id = :id",
        id=uuid.UUID(club["id"]),
    )
    return ([r["host"] for r in rows if r["is_primary"]],
            sum(r["status"] == "active" for r in rows))


async def _add(client, world, club: dict, host: str, **body) -> dict:
    response = await client.post(_sites(club), headers=world["master"]["headers"],
                                 json={"host": host, **body})
    assert response.status_code == 201, response.text
    return response.json()


async def _patch(client, world, site: dict, **body) -> dict:
    response = await client.patch(_site(site), headers=world["master"]["headers"], json=body)
    assert response.status_code == 200, response.text
    return response.json()


@pytest_asyncio.fixture(scope="module")
async def world(factory):
    division = await factory.org("div", "division")
    union = await factory.org("uni", "union", division)
    association = await factory.org("assoc", "association", union)
    return {
        "association": association,
        "assoc_admin": await factory.user("assoc-admin", "ADMIN_ASSOCIATION", association["id"]),
        "master": await factory.user("master", "MASTER_GC"),
    }


# ----------------------------------------------------------------------------
# No database
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("raw,clean", [
    ("Mahanaim.ORG", "mahanaim.org"),
    (" https://www.ClubMahanaim.org/ ", "www.clubmahanaim.org"),
    ("HTTP://clubmahanaim.org", "clubmahanaim.org"),
    ("clubmahanaim.org.", "clubmahanaim.org"),
    ("clubmahanaim.org:443", "clubmahanaim.org"),
    ("https://clubmahanaim.org.:443/", "clubmahanaim.org"),
    ("mañana.org", "xn--maana-pta.org"),
    ("XN--MAANA-PTA.org", "xn--maana-pta.org"),
    ("a" * 63 + ".org", "a" * 63 + ".org"),
])
def test_clean_host(raw, clean):
    assert club_sites.clean_host(raw) == clean


@pytest.mark.parametrize("raw", [
    "localhost", "mahanaim", "10.0.0.1", "-a.org", "a-.org", "a..org", "a.org/..", "a.org/x",
    "a.org//", "a.org?x=1", "a.org#x", "a b.org", "", "   ", "a.123", "a.o-rg", "a_b.org",
    "user@a.org", "ftp://a.org", "[::1]", "a.org:", "a.org:x", "a.org:443:443", "a.org..",
    "a" * 64 + ".org", ".".join(["a" * 63] * 4) + ".org",
])
def test_clean_host_rejects(raw):
    with pytest.raises(HTTPException) as refused:
        club_sites.clean_host(raw)
    assert (refused.value.status_code, refused.value.detail) == (422, "club_site_host_invalid")


def _refusal(host: str, kind: str) -> str | None:
    try:
        club_sites.check_host(host, kind)
    except HTTPException as exc:
        assert exc.status_code == 422
        return exc.detail
    return None


def test_reserved_hosts(monkeypatch):
    monkeypatch.setattr(settings, "PLATFORM_DOMAINS",
                        "adventist.club, Conquistadores.app ,aventureros.app")
    monkeypatch.setattr(settings, "RETURN_TO_HOSTS", "partner.example")
    assert settings.platform_domains == (
        "adventist.club", "conquistadores.app", "aventureros.app")

    for host in ("adventist.club", "dash.adventist.club", "x.conquistadores.app",
                 "a.b.aventureros.app", "partner.example"):
        assert _refusal(host, "custom") == "club_site_host_reserved", host
    assert _refusal("clubmahanaim.org", "custom") is None
    assert _refusal("notadventist.club", "custom") is None
    # An internationalized domain of the club's own is punycode, and that is fine.
    assert _refusal("xn--maana-pta.org", "custom") is None

    assert _refusal("mahanaim.adventist.club", "platform") is None
    assert _refusal("mahanaim.aventureros.app", "platform") is None
    for host in ("adventist.club", "partner.example", "admin.adventist.club",
                 "www.conquistadores.app", "xn--maana-pta.adventist.club",
                 "ab--cd.adventist.club"):
        assert _refusal(host, "platform") == "club_site_host_reserved", host
    for host in ("a.b.adventist.club", "clubmahanaim.org", "notadventist.club"):
        assert _refusal(host, "platform") == "club_site_host_invalid", host


# ----------------------------------------------------------------------------
# Routes
# ----------------------------------------------------------------------------
@requires_db
async def test_only_master_manages(client, factory, world):
    club, director = await _club(factory, world, "who")
    secretary = await factory.user("who-sec", "CLUB_SECRETARY", club["id"])
    _, other_director = await _club(factory, world, "who-other")
    site = await _add(client, world, club, _host(factory, "who"))

    for user in (director, secretary, world["assoc_admin"]):
        for response in (
            await client.post(_sites(club), headers=user["headers"],
                              json={"host": _host(factory, "who-2")}),
            await client.patch(_site(site), headers=user["headers"], json={"status": "active"}),
            await client.delete(_site(site), headers=user["headers"]),
        ):
            assert response.status_code == 403, response.text
            assert response.json()["detail"] == "club_site_forbidden"
    assert (await client.post(_sites(club), json={"host": "x.example"})).status_code == 401
    assert (await client.patch(_site(site), json={})).status_code == 401
    assert (await client.delete(_site(site))).status_code == 401
    assert (await client.get(_sites(club))).status_code == 401

    for user in (director, world["assoc_admin"], world["master"]):
        listed = await client.get(_sites(club), headers=user["headers"])
        assert listed.status_code == 200, listed.text
        assert listed.json() == [site]
    for user in (secretary, other_director):
        refused = await client.get(_sites(club), headers=user["headers"])
        assert refused.status_code == 403, refused.text

    master = world["master"]["headers"]
    unknown = {"id": str(uuid.uuid4())}
    missing = await client.patch(_site(unknown), headers=master, json={"status": "active"})
    assert (missing.status_code, missing.json()["detail"]) == (404, "club_site_not_found")
    missing = await client.delete(_site(unknown), headers=master)
    assert (missing.status_code, missing.json()["detail"]) == (404, "club_site_not_found")
    missing = await client.post(_sites(unknown), headers=master, json={"host": "x.example"})
    assert missing.status_code == 404
    assert [entry["action"] for entry in await _audit(club)] == ["CLUB_SITE_CREATE"]


@requires_db
async def test_validation(client, factory, world):
    club, _ = await _club(factory, world, "valid")
    master = world["master"]["headers"]
    host = _host(factory, "valid")

    for body, detail in (
        ({"host": "localhost"}, "club_site_host_invalid"),
        ({"host": "dash.adventist.club"}, "club_site_host_reserved"),
        ({"host": host, "kind": "platform"}, "club_site_host_invalid"),
        ({"host": "admin.adventist.club", "kind": "platform"}, "club_site_host_reserved"),
    ):
        refused = await client.post(_sites(club), headers=master, json=body)
        assert (refused.status_code, refused.json()["detail"]) == (422, detail), body
    for body in ({}, {"host": host, "kind": "other"}, {"host": host, "status": "active"}):
        refused = await client.post(_sites(club), headers=master, json=body)
        assert refused.status_code == 422, body

    site = await _add(client, world, club, f" https://{host.upper()}/ ")
    assert set(site) == SITE_FIELDS
    assert (site["host"], site["kind"], site["status"], site["is_primary"]) == (
        host, "custom", "pending", False)
    assert site["club_id"] == club["id"]
    assert (site["activated_at"], site["disabled_at"]) == (None, None)

    for body in ({"status": "pending"}, {"is_primary": False}, {"host": "x.example"}):
        refused = await client.patch(_site(site), headers=master, json=body)
        assert refused.status_code == 422, body
    assert await _patch(client, world, site) == site


@requires_db
async def test_lifecycle(client, factory, world):
    club, _ = await _club(factory, world, "life")
    master = world["master"]
    one, two = _host(factory, "life-1"), _host(factory, "life-2")

    async def listed() -> dict:
        response = await client.get(_sites(club), headers=master["headers"])
        assert response.status_code == 200, response.text
        return {row["host"]: row for row in response.json()}

    first = await _add(client, world, club, one)
    assert (first["status"], first["is_primary"]) == ("pending", False)

    first = await _patch(client, world, first, status="active")
    assert (first["status"], first["is_primary"]) == ("active", True)
    assert first["activated_at"] is not None
    row = await fetch_one("SELECT activated_by, created_by FROM club_sites WHERE host = :h", h=one)
    assert (str(row["activated_by"]), str(row["created_by"])) == (master["id"], master["id"])
    # Activating it again changes nothing.
    assert await _patch(client, world, first, status="active") == first

    second = await _add(client, world, club, two)
    refused = await client.patch(_site(second), headers=master["headers"],
                                 json={"is_primary": True})
    assert (refused.status_code, refused.json()["detail"]) == (409, "club_site_not_active")

    second = await _patch(client, world, second, status="active")
    assert (second["status"], second["is_primary"]) == ("active", False)

    second = await _patch(client, world, second, is_primary=True)
    assert second["is_primary"] is True
    assert (await listed())[one]["is_primary"] is False
    assert await _patch(client, world, second, is_primary=True) == second

    second = await _patch(client, world, second, status="disabled")
    assert (second["status"], second["is_primary"]) == ("disabled", False)
    assert second["disabled_at"] is not None
    assert (await listed())[one]["is_primary"] is True
    assert await _patch(client, world, second, status="disabled") == second

    # Disabling and marking it primary at once is refused as a whole.
    refused = await client.patch(_site(first), headers=master["headers"],
                                 json={"status": "disabled", "is_primary": True})
    assert refused.status_code == 409, refused.text
    assert (await listed())[one]["status"] == "active"

    deleted = await client.delete(_site(first), headers=master["headers"])
    assert deleted.status_code == 204, deleted.text
    assert set(await listed()) == {two}
    deleted = await client.delete(_site(second), headers=master["headers"])
    assert deleted.status_code == 204, deleted.text
    assert await listed() == {}

    audit = await _audit(club)
    assert [(e["action"], e["metadata_json"]) for e in audit] == [
        (f"CLUB_SITE_{action}", {"host": host}) for action, host in (
            ("CREATE", one), ("ACTIVATE", one), ("CREATE", two), ("ACTIVATE", two),
            ("PRIMARY", two), ("DISABLE", two), ("PRIMARY", one), ("DELETE", one),
            ("DELETE", two))
    ]
    assert {(e["entity_type"], e["user_email"]) for e in audit} == {
        ("ORGANIZATION", master["email"])}


@requires_db
async def test_one_host_one_club(client, factory, world):
    club, _ = await _club(factory, world, "one")
    other, _ = await _club(factory, world, "one-other")
    master = world["master"]["headers"]
    await _add(client, world, club, _host(factory, "one-1"))

    for target in (other, club):
        refused = await client.post(_sites(target), headers=master,
                                    json={"host": _host(factory, "one-1").upper()})
        assert (refused.status_code, refused.json()["detail"]) == (409, "club_site_host_taken")

    for number in range(2, 6):
        await _add(client, world, club, _host(factory, f"one-{number}"))
    refused = await client.post(_sites(club), headers=master,
                                json={"host": _host(factory, "one-6")})
    assert (refused.status_code, refused.json()["detail"]) == (409, "club_site_limit")
    assert [e["action"] for e in await _audit(club)] == ["CLUB_SITE_CREATE"] * 5
    assert await _audit(other) == []


@requires_db
async def test_exactly_one_primary(client, factory, world):
    club, _ = await _club(factory, world, "prim")
    master = world["master"]["headers"]
    hosts = [_host(factory, f"prim-{n}") for n in range(3)]

    async def check(primary: str | None) -> None:
        marked, active = await _primaries(club)
        assert len(marked) == (1 if active else 0), (marked, active)
        assert marked == ([primary] if primary else [])

    a, b, c = [await _add(client, world, club, host) for host in hosts]
    await check(None)
    await _patch(client, world, b, status="active")
    await check(hosts[1])
    await _patch(client, world, a, status="active")
    await check(hosts[1])
    await _patch(client, world, c, status="active")
    await check(hosts[1])
    await _patch(client, world, c, is_primary=True)
    await check(hosts[2])
    # The oldest of the active ones takes over.
    await _patch(client, world, c, status="disabled")
    await check(hosts[0])
    await _patch(client, world, c, status="active")
    await check(hosts[0])
    assert (await client.delete(_site(a), headers=master)).status_code == 204
    await check(hosts[1])
    assert (await client.delete(_site(c), headers=master)).status_code == 204
    await check(hosts[1])
    await _patch(client, world, b, status="disabled")
    await check(None)
    await _patch(client, world, b, status="active")
    await check(hosts[1])

    async with SessionLocal() as db:
        primary = await club_sites.primary_site(db, uuid.UUID(club["id"]))
        assert primary.host == hosts[1]
        assert await club_sites.primary_site(db, uuid.uuid4()) is None
        assert [s.host for s in await club_sites.list_for_club(db, uuid.UUID(club["id"]))] == [
            hosts[1]]


@requires_db
async def test_concurrent_writes_keep_the_rules(client, factory, world):
    club, _ = await _club(factory, world, "race")
    master = world["master"]["headers"]
    sites = [await _add(client, world, club, _host(factory, f"race-{n}")) for n in range(4)]

    activated = await asyncio.gather(*(
        client.patch(_site(site), headers=master, json={"status": "active"}) for site in sites))
    assert [r.status_code for r in activated] == [200] * 4, [r.text for r in activated]
    assert [r.json()["is_primary"] for r in activated].count(True) == 1

    marked = await asyncio.gather(*(
        client.patch(_site(site), headers=master, json={"is_primary": True}) for site in sites))
    assert [r.status_code for r in marked] == [200] * 4, [r.text for r in marked]
    assert len((await _primaries(club))[0]) == 1

    added = await asyncio.gather(*(
        client.post(_sites(club), headers=master, json={"host": _host(factory, f"race-x{n}")})
        for n in range(3)))
    assert sorted(r.status_code for r in added) == [201, 409, 409], [r.text for r in added]


@requires_db
async def test_the_primary_index_is_a_409(client, factory, world, monkeypatch):
    club, _ = await _club(factory, world, "index")
    first = await _add(client, world, club, _host(factory, "index-1"))
    second = await _add(client, world, club, _host(factory, "index-2"))
    await _patch(client, world, first, status="active")

    async def unseen(db, club_id):
        return None

    monkeypatch.setattr(club_sites, "primary_site", unseen)
    refused = await client.patch(_site(second), headers=world["master"]["headers"],
                                 json={"status": "active"})

    assert (refused.status_code, refused.json()["detail"]) == (409, "club_site_primary_conflict")
    assert await _primaries(club) == ([first["host"]], 1)


@requires_db
async def test_active_hosts_cache(client, factory, world, monkeypatch):
    club, _ = await _club(factory, world, "cache")
    host = _host(factory, "cache")

    async def hosts() -> frozenset[str]:
        async with SessionLocal() as db:
            return await club_sites.active_hosts(db)

    async def set_status(status: str) -> None:
        async with SessionLocal() as db:
            await db.execute(text("UPDATE club_sites SET status = :s, is_primary = false"
                                  " WHERE host = :h"), {"s": status, "h": host})
            await db.commit()

    site = await _add(client, world, club, host)
    assert host not in await hosts()

    # Every write route empties the cache.
    await _patch(client, world, site, status="active")
    assert host in await hosts()
    await _patch(client, world, site, status="disabled")
    assert host not in await hosts()
    await _patch(client, world, site, status="active")
    assert host in await hosts()

    # A change made behind its back is only seen once it is emptied or 60 s old.
    await set_status("disabled")
    assert host in await hosts()
    club_sites.forget_hosts()
    assert host not in await hosts()

    await set_status("active")
    assert host not in await hosts()
    now = time.monotonic()
    monkeypatch.setattr(club_sites, "monotonic", lambda: now + 61)
    assert host in await hosts()
    monkeypatch.undo()

    deleted = await client.delete(_site(site), headers=world["master"]["headers"])
    assert deleted.status_code == 204, deleted.text
    assert host not in await hosts()
